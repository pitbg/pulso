from decimal import Decimal

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import Http404, HttpResponseNotAllowed
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.formats import number_format
from django.utils.html import format_html

from .commerce import CommerceError, refund_order, send_tickets_email
from .models import Event, Order, OrderItem, Performance, Ticket, TicketType


admin.site.site_header = "Pulso. · Administración"
admin.site.site_title = "Administración de Pulso"
admin.site.index_title = "Gestiona tus conciertos"


def euros(cents):
    return f"{number_format(Decimal(cents) / 100, decimal_pos=2)} €"


class TicketTypeForm(forms.ModelForm):
    price_cents = forms.DecimalField(
        label="Precio (€)",
        min_value=Decimal("0"),
        max_value=Decimal("21474836.47"),
        max_digits=10,
        decimal_places=2,
        localize=True,
        help_text="Introduce 0,00 para una entrada gratuita.",
    )

    class Meta:
        model = TicketType
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cents = self.initial.get("price_cents")
        if cents is not None:
            self.initial["price_cents"] = Decimal(cents) / 100

    def clean_price_cents(self):
        return int(self.cleaned_data["price_cents"] * 100)


class PerformanceInline(admin.StackedInline):
    model = Performance
    extra = 0
    show_change_link = True
    fields = (("starts_at", "is_published"), ("venue", "city"), "capacity")


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("title", "artist", "date_count", "is_published")
    list_filter = ("is_published",)
    search_fields = ("title", "artist", "slug")
    ordering = ("title",)
    prepopulated_fields = {"slug": ("title",)}
    fieldsets = (
        (
            None,
            {"fields": (("title", "artist"), "slug", "description", "image_url")},
        ),
        ("Publicación", {"fields": ("is_published",)}),
    )
    inlines = (PerformanceInline,)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(dates=Count("performances"))

    @admin.display(description="Fechas", ordering="dates")
    def date_count(self, obj):
        return obj.dates


class TicketTypeInline(admin.StackedInline):
    model = TicketType
    form = TicketTypeForm
    extra = 0
    show_change_link = True
    fields = (
        ("name", "kind", "is_active"),
        ("price_cents", "quota"),
        ("sales_start", "sales_end"),
    )


@admin.register(Performance)
class PerformanceAdmin(admin.ModelAdmin):
    list_display = ("event", "starts_at", "venue", "city", "capacity", "is_published")
    list_filter = ("is_published", "city", "starts_at")
    list_select_related = ("event",)
    search_fields = ("event__title", "event__artist", "venue", "city")
    autocomplete_fields = ("event",)
    date_hierarchy = "starts_at"
    ordering = ("-starts_at",)
    inlines = (TicketTypeInline,)


@admin.register(TicketType)
class TicketTypeAdmin(admin.ModelAdmin):
    form = TicketTypeForm
    list_display = ("name", "performance", "kind", "price", "quota", "is_active")
    list_filter = ("kind", "is_active")
    list_select_related = ("performance__event",)
    search_fields = ("name", "performance__event__title", "performance__venue")
    autocomplete_fields = ("performance",)
    fieldsets = (
        (None, {"fields": ("performance", "name", "kind", "price_cents", "quota")}),
        ("Venta", {"fields": ("is_active", "sales_start", "sales_end")}),
    )

    @admin.display(description="Precio", ordering="price_cents")
    def price(self, obj):
        return euros(obj.price_cents)


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    fields = ("label", "quantity", "unit_price")
    readonly_fields = fields
    extra = 0
    can_delete = False
    verbose_name = "Línea de pedido"
    verbose_name_plural = "Entradas del pedido"

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="Precio unitario")
    def unit_price(self, obj):
        return euros(obj.unit_price_cents)


@admin.register(Order)
class OrderAdmin(ReadOnlyAdmin):
    change_form_template = "admin/tickets/order/change_form.html"
    list_display = ("public_code", "performance", "email", "status", "total", "created_at")
    list_filter = ("status", "created_at")
    list_select_related = ("performance__event",)
    search_fields = ("email", "public_code", "performance__event__title")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    inlines = (OrderItemInline,)
    fieldsets = (
        (None, {"fields": ("public_code", "performance", "email", "status", "issued_tickets")}),
        ("Pago", {"fields": ("total", "refunded", "paid_at", "stripe_payment_intent_id", "stripe_refund_id")}),
        ("Registro", {"fields": ("created_at", "updated_at", "emailed_at", "stripe_checkout_id")}),
    )
    readonly_fields = (
        "public_code", "performance", "email", "status", "issued_tickets", "total", "refunded",
        "paid_at", "stripe_payment_intent_id", "stripe_refund_id", "created_at", "updated_at",
        "emailed_at", "stripe_checkout_id",
    )

    @admin.display(description="Total", ordering="total_cents")
    def total(self, obj):
        return euros(obj.total_cents)

    @admin.display(description="Reembolsado", ordering="refunded_cents")
    def refunded(self, obj):
        return euros(obj.refunded_cents)

    @admin.display(description="Entradas emitidas")
    def issued_tickets(self, obj):
        return obj.tickets.count()

    def get_urls(self):
        custom = [
            path(
                "<int:object_id>/reembolsar/",
                self.admin_site.admin_view(self.refund_view),
                name="tickets_order_refund",
            ),
            path(
                "<int:object_id>/reenviar/",
                self.admin_site.admin_view(self.resend_view),
                name="tickets_order_resend",
            ),
        ]
        return custom + super().get_urls()

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        if obj and obj.status == Order.Status.PAID:
            context["can_refund"] = request.user.has_perm("tickets.refund_order")
            context["can_resend"] = request.user.has_perm("tickets.change_order")
        if obj and request.user.has_perm("tickets.view_ticket"):
            context["tickets_url"] = f"{reverse('admin:tickets_ticket_changelist')}?order__id__exact={obj.pk}"
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_order_for_action(self, request, object_id, permission):
        obj = self.get_object(request, str(object_id))
        if obj is None:
            raise Http404
        if not self.has_view_permission(request, obj) or not request.user.has_perm(permission):
            raise PermissionDenied
        return obj

    def refund_view(self, request, object_id):
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])

        order = self.get_order_for_action(request, object_id, "tickets.refund_order")
        detail = reverse("admin:tickets_order_change", args=(order.pk,))
        if request.method == "POST":
            try:
                updated = refund_order(order.pk)
            except CommerceError as error:
                self.message_user(request, str(error), level=messages.ERROR)
            else:
                if updated.status == Order.Status.REFUND_PENDING:
                    result = "El reembolso está pendiente de confirmación por Stripe."
                elif updated.total_cents:
                    result = "Se ha reembolsado el pedido y se han anulado sus entradas."
                else:
                    result = "Se ha cancelado el pedido y se han anulado sus entradas."
                self.log_change(request, order, result)
                self.message_user(request, result)
            return redirect(detail)

        if order.status != Order.Status.PAID:
            self.message_user(request, "Este pedido no se puede reembolsar.", level=messages.ERROR)
            return redirect(detail)

        context = {
            **self.admin_site.each_context(request),
            "title": "Confirmar reembolso" if order.total_cents else "Confirmar cancelación",
            "opts": self.model._meta,
            "object": order,
            "remaining": euros(order.total_cents - order.refunded_cents),
            "checked_in": order.tickets.filter(checked_in_at__isnull=False).count(),
            "detail": detail,
        }
        return TemplateResponse(request, "admin/tickets/order/refund.html", context)

    def resend_view(self, request, object_id):
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])

        order = self.get_order_for_action(request, object_id, "tickets.change_order")
        if send_tickets_email(order.pk, force=True):
            result = "Se han reenviado las entradas al correo del pedido."
            self.log_change(request, order, result)
            self.message_user(request, result)
        else:
            self.message_user(request, "No se han podido reenviar las entradas.", level=messages.ERROR)
        return redirect("admin:tickets_order_change", order.pk)


@admin.register(Ticket)
class TicketAdmin(ReadOnlyAdmin):
    list_display = ("code", "buyer", "performance", "tier", "checked_in_at")
    list_filter = ("order__status", ("checked_in_at", admin.EmptyFieldListFilter))
    list_select_related = ("order__performance__event", "order_item")
    search_fields = ("code", "order__email", "order__performance__event__title")
    ordering = ("-pk",)
    fields = ("code", "order_link", "tier", "performance", "state", "checked_in_at", "checked_in_by")
    readonly_fields = fields

    @admin.display(description="Pedido")
    def order_link(self, obj):
        return format_html(
            '<a href="{}">{}</a>',
            reverse("admin:tickets_order_change", args=(obj.order_id,)),
            obj.order.public_code,
        )

    @admin.display(description="Correo", ordering="order__email")
    def buyer(self, obj):
        return obj.order.email

    @admin.display(description="Fecha", ordering="order__performance__starts_at")
    def performance(self, obj):
        return obj.order.performance

    @admin.display(description="Tipo", ordering="order_item__label")
    def tier(self, obj):
        return obj.order_item.label

    @admin.display(description="Estado del pedido")
    def state(self, obj):
        return obj.order.get_status_display()
