import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.formats import date_format


class Event(models.Model):
    title = models.CharField("título", max_length=160)
    slug = models.SlugField("identificador web", max_length=160, unique=True)
    artist = models.CharField("artista", max_length=160, blank=True)
    description = models.TextField("descripción", blank=True)
    image_url = models.CharField(
        "imagen", max_length=500, blank=True, help_text="URL HTTPS o ruta local que empiece por /static/.",
    )
    is_published = models.BooleanField("publicado", default=False)

    class Meta:
        ordering = ["title"]
        verbose_name = "concierto"
        verbose_name_plural = "conciertos"

    def __str__(self):
        return self.title

    def clean(self):
        super().clean()
        if self.image_url and not self.image_url.startswith(("https://", "/static/")):
            raise ValidationError({"image_url": "Usa una URL HTTPS o una ruta local /static/."})


class Performance(models.Model):
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="performances", verbose_name="concierto")
    starts_at = models.DateTimeField("inicio")
    venue = models.CharField("sala", max_length=160)
    city = models.CharField("ciudad", max_length=100)
    capacity = models.PositiveIntegerField("aforo")
    is_published = models.BooleanField("publicada", default=False)

    class Meta:
        ordering = ["starts_at"]
        indexes = [models.Index(fields=["is_published", "starts_at"], name="performance_public_start")]
        constraints = [models.CheckConstraint(condition=Q(capacity__gt=0), name="performance_capacity_positive")]
        verbose_name = "fecha"
        verbose_name_plural = "fechas"

    def __str__(self):
        location = f"{self.event} · {self.venue}, {self.city}"
        if self.starts_at is None:
            return location
        start = timezone.localtime(self.starts_at) if timezone.is_aware(self.starts_at) else self.starts_at
        return f"{location} · {date_format(start, 'SHORT_DATETIME_FORMAT')}"


class TicketType(models.Model):
    class Kind(models.TextChoices):
        GENERAL = "general", "General"
        EARLY = "early", "Anticipada"
        REDUCED = "reduced", "Reducida"
        FREE = "free", "Gratuita"

    performance = models.ForeignKey(
        Performance, on_delete=models.PROTECT, related_name="ticket_types", verbose_name="fecha",
    )
    name = models.CharField("nombre", max_length=80)
    kind = models.CharField("tipo", max_length=12, choices=Kind.choices, default=Kind.GENERAL)
    price_cents = models.PositiveIntegerField("precio en céntimos")
    quota = models.PositiveIntegerField("cupo", null=True, blank=True)
    sales_start = models.DateTimeField("inicio de venta", null=True, blank=True)
    sales_end = models.DateTimeField("fin de venta", null=True, blank=True)
    is_active = models.BooleanField("activo", default=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["performance", "name"], name="unique_ticket_type_name_performance"),
            models.CheckConstraint(
                condition=Q(kind="free", price_cents=0) | (~Q(kind="free") & Q(price_cents__gte=50)),
                name="ticket_type_price_matches_kind",
            ),
            models.CheckConstraint(condition=Q(quota__isnull=True) | Q(quota__gt=0), name="ticket_type_quota_positive"),
            models.CheckConstraint(
                condition=Q(sales_start__isnull=True) | Q(sales_end__isnull=True) | Q(sales_start__lt=F("sales_end")),
                name="ticket_type_sales_window",
            ),
        ]
        verbose_name = "tipo de entrada"
        verbose_name_plural = "tipos de entrada"

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        errors = {}
        if self.kind == self.Kind.FREE and self.price_cents != 0:
            errors["price_cents"] = "Una entrada gratuita debe tener precio cero."
        elif self.kind != self.Kind.FREE and self.price_cents is not None and self.price_cents < 50:
            errors["price_cents"] = "El precio mínimo de una entrada de pago es 0,50 €."
        if self.quota == 0:
            errors["quota"] = "Introduce un cupo mayor que cero o deja el campo vacío."
        if self.sales_start and self.sales_end and self.sales_start >= self.sales_end:
            errors["sales_end"] = "La venta debe terminar después de que empiece."
        if errors:
            raise ValidationError(errors)

    def is_on_sale(self, at):
        return (
            self.is_active
            and self.performance.starts_at > at
            and (self.sales_start is None or self.sales_start <= at)
            and (self.sales_end is None or self.sales_end > at)
        )


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendiente de pago"
        PAID = "paid", "Confirmado"
        EXPIRED = "expired", "Caducado"
        REFUND_PENDING = "refund_pending", "Reembolso pendiente"
        REFUNDED = "refunded", "Reembolsado o cancelado"
        CHECKOUT_FAILED = "checkout_failed", "Pago no iniciado"

    performance = models.ForeignKey(Performance, on_delete=models.PROTECT, related_name="orders", verbose_name="fecha")
    email = models.EmailField("correo electrónico")
    public_code = models.UUIDField("referencia", default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField("estado", max_length=20, choices=Status.choices, default=Status.PENDING)
    total_cents = models.PositiveIntegerField("importe en céntimos")
    refunded_cents = models.PositiveIntegerField("importe reembolsado en céntimos", default=0)
    created_at = models.DateTimeField("creado", auto_now_add=True)
    updated_at = models.DateTimeField("actualizado", auto_now=True)
    paid_at = models.DateTimeField("confirmado", null=True, blank=True)
    emailed_at = models.DateTimeField("entradas enviadas", null=True, blank=True)
    checkout_attempted_at = models.DateTimeField("inicio de pago", null=True, blank=True)
    stripe_checkout_id = models.CharField("sesión de Stripe", max_length=255, blank=True)
    checkout_url = models.URLField("enlace de pago", max_length=2048, blank=True)
    stripe_payment_intent_id = models.CharField("pago de Stripe", max_length=255, blank=True)
    stripe_refund_id = models.CharField("reembolso de Stripe", max_length=255, blank=True)
    refund_amount_cents = models.PositiveIntegerField("importe solicitado en céntimos", default=0)
    refund_attempt = models.PositiveIntegerField("intento de reembolso", default=0)
    refund_requested_at = models.DateTimeField("reembolso solicitado", null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(refunded_cents__lte=F("total_cents")), name="refund_lte_order_total"),
            models.UniqueConstraint(
                fields=["stripe_checkout_id"], condition=~Q(stripe_checkout_id=""), name="unique_stripe_checkout",
            ),
            models.UniqueConstraint(
                fields=["stripe_payment_intent_id"], condition=~Q(stripe_payment_intent_id=""), name="unique_stripe_payment",
            ),
        ]
        indexes = [models.Index(fields=["performance", "status"], name="order_performance_status")]
        permissions = [("refund_order", "Puede reembolsar pedidos")]
        verbose_name = "pedido"
        verbose_name_plural = "pedidos"

    def __str__(self):
        return str(self.public_code)


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items", verbose_name="pedido")
    ticket_type = models.ForeignKey(
        TicketType, on_delete=models.PROTECT, related_name="order_items", verbose_name="tipo de entrada",
    )
    label = models.CharField("nombre de la entrada", max_length=80)
    quantity = models.PositiveSmallIntegerField("cantidad")
    unit_price_cents = models.PositiveIntegerField("precio unitario en céntimos")

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="order_item_quantity_positive"),
            models.UniqueConstraint(fields=["order", "ticket_type"], name="unique_order_item_type"),
        ]
        verbose_name = "línea de pedido"
        verbose_name_plural = "líneas de pedido"

    def __str__(self):
        return self.label


class Ticket(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="tickets", verbose_name="pedido")
    order_item = models.ForeignKey(
        OrderItem, on_delete=models.CASCADE, related_name="tickets", verbose_name="línea de pedido",
    )
    code = models.UUIDField("código QR", default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField("emitida", auto_now_add=True)
    checked_in_at = models.DateTimeField("validada", null=True, blank=True)
    checked_in_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="validated_tickets",
        verbose_name="validada por",
    )

    class Meta:
        ordering = ["id"]
        permissions = [("scan_ticket", "Puede validar entradas")]
        verbose_name = "entrada"
        verbose_name_plural = "entradas"

    def __str__(self):
        return str(self.code)
