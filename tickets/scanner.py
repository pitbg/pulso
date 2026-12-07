from pathlib import Path

from django import forms
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.db import transaction
from django.http import FileResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse, reverse_lazy
from django.utils import formats, timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .models import Order, Performance, Ticket


SCAN_PERMISSION = "tickets.scan_ticket"


class ScannerLoginForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.has_perm(SCAN_PERMISSION):
            raise forms.ValidationError(
                "Esta cuenta no tiene acceso al control de entradas.",
                code="scanner_permission_required",
            )


class ScannerLoginView(LoginView):
    authentication_form = ScannerLoginForm
    template_name = "tickets/scanner_login.html"
    next_page = reverse_lazy("scanner")


class ScanForm(forms.Form):
    performance = forms.ModelChoiceField(queryset=Performance.objects.all())
    code = forms.UUIDField()


@never_cache
@login_required(login_url="scanner_login")
@permission_required(SCAN_PERMISSION, raise_exception=True)
@require_GET
def scanner(request):
    performances = Performance.objects.select_related("event").order_by("-starts_at", "pk")
    return render(request, "tickets/scanner.html", {"performances": performances})


@never_cache
@require_POST
def validate_ticket(request):
    if not request.user.is_authenticated:
        return JsonResponse({"status": "signed_out"}, status=401)
    if not request.user.has_perm(SCAN_PERMISSION):
        return JsonResponse({"status": "forbidden"}, status=403)

    form = ScanForm(request.POST)
    if not form.is_valid():
        issue = "invalid_date" if "performance" in form.errors else "invalid_code"
        return JsonResponse({"status": issue}, status=400)

    code = form.cleaned_data["code"]
    performance = form.cleaned_data["performance"]
    order_id = Ticket.objects.filter(code=code).values_list("order_id", flat=True).first()
    if order_id is None:
        return JsonResponse({"status": "unknown"}, status=404)

    with transaction.atomic():
        # Refunds take this same order lock before changing the status.
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None:
            return JsonResponse({"status": "unknown"}, status=404)
        if order.performance_id != performance.pk:
            return JsonResponse({"status": "wrong_date"}, status=409)
        if order.status != Order.Status.PAID:
            return JsonResponse({"status": "unavailable"}, status=409)

        ticket = Ticket.objects.select_for_update().filter(order=order, code=code).first()
        if ticket is None:
            return JsonResponse({"status": "unknown"}, status=404)
        if ticket.checked_in_at is not None:
            previous_time = formats.time_format(timezone.localtime(ticket.checked_in_at), "H:i")
            return JsonResponse({"status": "already_used", "time": previous_time}, status=409)

        ticket.checked_in_at = timezone.now()
        ticket.checked_in_by = request.user
        ticket.save(update_fields=["checked_in_at", "checked_in_by"])

    return JsonResponse({"status": "accepted"})


@require_GET
def scanner_manifest(request):
    return JsonResponse(
        {
            "id": reverse("scanner"),
            "name": "Pulso · Acceso de sala",
            "short_name": "Pulso Acceso",
            "description": "Validación de entradas para conciertos de Pulso",
            "lang": "es-ES",
            "start_url": reverse("scanner"),
            "scope": reverse("scanner"),
            "display": "standalone",
            "background_color": "#f4f1eb",
            "theme_color": "#151512",
            "icons": [
                {
                    "src": static(f"tickets/scanner/icon-{size}.png"),
                    "sizes": f"{size}x{size}",
                    "type": "image/png",
                    "purpose": "any maskable",
                }
                for size in (192, 512)
            ],
        },
        content_type="application/manifest+json",
    )


@never_cache
@require_GET
def scanner_worker(request):
    worker_file = Path(__file__).with_name("scanner_worker.js")
    return FileResponse(worker_file.open("rb"), content_type="text/javascript")
