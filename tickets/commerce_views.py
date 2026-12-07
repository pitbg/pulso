import logging

import stripe
from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .commerce import (
    CommerceError,
    apply_checkout_session,
    open_checkout,
    qr_png,
    reserve_order,
    sync_checkout,
    sync_refunds_for_payment,
)
from .models import Order, Performance, Ticket


logger = logging.getLogger(__name__)


def _quantities(post):
    selected = {}
    for key in post:
        if not key.startswith("quantity_"):
            continue
        try:
            type_id = int(key.removeprefix("quantity_"))
            quantity = int(post[key] or 0)
        except ValueError as exc:
            raise CommerceError("Introduce una cantidad válida para cada entrada.") from exc
        if quantity < 0:
            raise CommerceError("Introduce una cantidad válida para cada entrada.")
        if quantity:
            selected[type_id] = quantity
    return selected


@require_POST
def checkout(request, pk):
    performance = get_object_or_404(Performance, pk=pk, is_published=True, event__is_published=True)
    try:
        email = forms.EmailField(max_length=254).clean(request.POST.get("email"))
        order = reserve_order(performance.pk, email, _quantities(request.POST))
    except ValidationError:
        messages.error(request, "Introduce un correo electrónico válido para recibir tus entradas.")
        return redirect("performance", pk=pk)
    except CommerceError as exc:
        messages.error(request, str(exc))
        return redirect("performance", pk=pk)

    if order.status == Order.Status.PENDING:
        order = open_checkout(order.pk)
        if order.checkout_url:
            return redirect(order.checkout_url)
    return redirect("order", code=order.public_code)


@never_cache
@require_GET
def order_detail(request, code):
    order = get_object_or_404(Order.objects.select_related("performance__event"), public_code=code)
    if order.status == Order.Status.PENDING and request.GET.get("stripe") == "success" and order.stripe_checkout_id:
        try:
            sync_checkout(order.pk)
        except stripe.StripeError as exc:
            logger.warning("Stripe return could not be reconciled for order %s: %s", order.pk, type(exc).__name__)
        order.refresh_from_db()

    tickets_ready = order.status == Order.Status.PAID
    tickets = order.tickets.select_related("order_item") if tickets_ready else Ticket.objects.none()
    response = render(
        request,
        "tickets/order.html",
        {"order": order, "tickets": tickets, "tickets_ready": tickets_ready},
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@require_GET
def ticket_qr(request, code):
    ticket = get_object_or_404(Ticket, code=code, order__status=Order.Status.PAID)
    response = HttpResponse(qr_png(ticket.code), content_type="image/png")
    response["X-Robots-Tag"] = "noindex, nofollow"
    if request.GET.get("descargar") == "1":
        response["Content-Disposition"] = f'attachment; filename="entrada-{ticket.code}.png"'
    return response


@csrf_exempt
@require_POST
def stripe_webhook(request):
    if not settings.STRIPE_WEBHOOK_SECRET or not settings.STRIPE_SECRET_KEY:
        return HttpResponse(status=503)
    try:
        event = stripe.Webhook.construct_event(
            request.body, request.headers.get("Stripe-Signature", ""), settings.STRIPE_WEBHOOK_SECRET,
        )
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponse(status=400)

    event_type = event["type"]
    data = event["data"]["object"]
    try:
        if event_type in {
            "checkout.session.completed",
            "checkout.session.expired",
            "checkout.session.async_payment_succeeded",
            "checkout.session.async_payment_failed",
        }:
            apply_checkout_session(data, payment_failed=event_type == "checkout.session.async_payment_failed")
        elif event_type in {"charge.refunded", "refund.created", "refund.updated", "refund.failed", "charge.refund.updated"}:
            payment_intent_id = data.get("payment_intent")
            if isinstance(payment_intent_id, dict):
                payment_intent_id = payment_intent_id["id"]
            sync_refunds_for_payment(payment_intent_id)
    except stripe.StripeError as exc:
        logger.warning("Stripe event %s could not be reconciled: %s", event["id"], type(exc).__name__)
        return HttpResponse(status=503)
    return HttpResponse(status=200)
