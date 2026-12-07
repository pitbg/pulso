import logging
from datetime import timedelta
from io import BytesIO

import qrcode
import stripe
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import Count, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from .models import Order, OrderItem, Performance, Ticket


logger = logging.getLogger(__name__)
MAX_TICKETS_PER_ORDER = 10
MAX_ORDER_TOTAL_CENTS = 99_999_999
CHECKOUT_TTL = timedelta(minutes=45)
STRIPE_MINIMUM_TTL = timedelta(minutes=30)
STRIPE_CLOCK_MARGIN = timedelta(minutes=5)
CHECKOUT_RETRY_DELAY = timedelta(seconds=45)
HELD_ORDER_STATUSES = (Order.Status.PENDING, Order.Status.PAID, Order.Status.REFUND_PENDING)
stripe.default_http_client = stripe.RequestsClient(timeout=12)


class CommerceError(Exception):
    """An error that can be shown to a customer or administrator."""


def _inventory_used(performance):
    held_items = OrderItem.objects.filter(
        order__performance=performance, order__status__in=HELD_ORDER_STATUSES,
    ).order_by()
    used = {
        row["ticket_type_id"]: row["quantity_used"]
        for row in held_items.values("ticket_type_id").annotate(quantity_used=Sum("quantity"))
    }
    # Externally refunded customers who have already entered still occupy their seats.
    scanned_and_refunded = Ticket.objects.filter(
        order__performance=performance,
        order__status=Order.Status.REFUNDED,
        checked_in_at__isnull=False,
    ).values("order_item__ticket_type_id").annotate(quantity_used=Count("pk")).order_by()
    for row in scanned_and_refunded:
        type_id = row["order_item__ticket_type_id"]
        used[type_id] = used.get(type_id, 0) + row["quantity_used"]
    return used


def _availability(performance, ticket_types, at):
    used = _inventory_used(performance)
    remaining = max(0, performance.capacity - sum(used.values()))
    by_type = {}
    for ticket_type in ticket_types:
        type_remaining = remaining
        if ticket_type.quota is not None:
            type_remaining = max(0, ticket_type.quota - used.get(ticket_type.pk, 0))
        by_type[ticket_type.pk] = min(remaining, type_remaining) if ticket_type.is_on_sale(at) else 0
    return remaining, by_type


def get_availability(performance):
    return _availability(performance, performance.ticket_types.all(), timezone.now())


@transaction.atomic
def reserve_order(performance_id, email, quantities):
    if not quantities or any(quantity < 1 for quantity in quantities.values()):
        raise CommerceError("Selecciona al menos una entrada.")
    quantity_total = sum(quantities.values())
    if quantity_total > MAX_TICKETS_PER_ORDER:
        raise CommerceError(f"Puedes reservar hasta {MAX_TICKETS_PER_ORDER} entradas por pedido.")

    try:
        # All purchases for a date, across every ticket type, share this lock.
        performance = Performance.objects.select_for_update().get(pk=performance_id)
    except Performance.DoesNotExist as exc:
        raise CommerceError("Esta fecha no está disponible.") from exc

    now = timezone.now()
    if not performance.is_published or not performance.event.is_published or performance.starts_at <= now:
        raise CommerceError("Esta fecha no está a la venta.")
    ticket_types = list(performance.ticket_types.all())
    selected = [ticket_type for ticket_type in ticket_types if ticket_type.pk in quantities]
    if len(selected) != len(quantities):
        raise CommerceError("Alguno de los tipos de entrada ya no está disponible.")
    remaining, by_type = _availability(performance, ticket_types, now)
    if quantity_total > remaining:
        raise CommerceError("El aforo disponible es menor que la cantidad solicitada.")
    if any(quantities[ticket_type.pk] > by_type[ticket_type.pk] for ticket_type in selected):
        raise CommerceError("Ha cambiado la disponibilidad. Revisa las cantidades y vuelve a intentarlo.")

    total = sum(ticket_type.price_cents * quantities[ticket_type.pk] for ticket_type in selected)
    if total > MAX_ORDER_TOTAL_CENTS:
        raise CommerceError("El importe de este pedido supera el límite de Stripe.")
    if total and not settings.STRIPE_SECRET_KEY:
        raise CommerceError("Los pagos con tarjeta todavía no están configurados.")
    order = Order.objects.create(performance=performance, email=email, total_cents=total)
    OrderItem.objects.bulk_create(
        OrderItem(
            order=order,
            ticket_type=ticket_type,
            label=ticket_type.name,
            quantity=quantities[ticket_type.pk],
            unit_price_cents=ticket_type.price_cents,
        )
        for ticket_type in selected
    )
    if total == 0:
        _confirm(order)
    return order


def _order_url(order):
    return settings.SITE_URL.rstrip("/") + reverse("order", kwargs={"code": order.public_code})


def _confirm(order, payment_intent_id=""):
    now = timezone.now()
    Ticket.objects.bulk_create(
        Ticket(order=order, order_item=item)
        for item in order.items.all()
        for _ in range(item.quantity)
    )
    order.status = Order.Status.PAID
    order.paid_at = now
    order.checkout_url = ""
    if payment_intent_id:
        order.stripe_payment_intent_id = payment_intent_id
    order.save(update_fields=["status", "paid_at", "checkout_url", "stripe_payment_intent_id", "updated_at"])
    transaction.on_commit(lambda: send_tickets_email(order.pk))


def qr_png(code):
    image = qrcode.make(str(code), border=4, box_size=8)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@transaction.atomic
def send_tickets_email(order_id, *, force=False):
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.status != Order.Status.PAID or (order.emailed_at is not None and not force):
        return False

    performance = order.performance
    local_start = timezone.localtime(performance.starts_at)
    date = date_format(local_start, "j \\d\\e F, H:i")
    message = EmailMessage(
        subject=f"Tus entradas para {performance.event.title}",
        body=(
            f"{performance.event.title}\n{date} · {performance.venue}, {performance.city}\n\n"
            f"Tu pedido: {_order_url(order)}\n\n"
            "Encontrarás un código QR por entrada en el pedido y en los archivos adjuntos. "
            "Preséntalos en el acceso al recinto.\n"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[order.email],
    )
    for index, ticket in enumerate(order.tickets.all(), start=1):
        message.attach(f"entrada-{index}.png", qr_png(ticket.code), "image/png")
    try:
        if message.send() != 1:
            return False
    except Exception:
        logger.exception("Could not send tickets for order %s", order.pk)
        return False
    order.emailed_at = timezone.now()
    order.save(update_fields=["emailed_at", "updated_at"])
    return True


def _object_id(value):
    return value.get("id", "") if isinstance(value, dict) else value or ""


def _checkout_expiry(order):
    return order.created_at + CHECKOUT_TTL


def _session_matches(order, session):
    return (
        session.get("client_reference_id") == str(order.public_code)
        and session.get("metadata", {}).get("order") == str(order.public_code)
        and session.get("mode") == "payment"
        and session.get("currency") == "eur"
        and session.get("amount_total") == order.total_cents
        and (not order.stripe_checkout_id or order.stripe_checkout_id == session.get("id"))
    )


def _attach_session(order, session):
    if not order.stripe_checkout_id:
        order.stripe_checkout_id = session["id"]
        order.checkout_url = session.get("url") or ""
        order.save(update_fields=["stripe_checkout_id", "checkout_url", "updated_at"])


def open_checkout(order_id):
    # Commit the attempt before contacting Stripe, including when a worker dies mid-request.
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.status != Order.Status.PENDING or order.stripe_checkout_id:
            return order

        attempted_at = timezone.now()
        expiry = _checkout_expiry(order)
        if expiry - attempted_at <= STRIPE_MINIMUM_TTL:
            return order
        first_attempt = order.checkout_attempted_at is None
        if not first_attempt and attempted_at - order.checkout_attempted_at < CHECKOUT_RETRY_DELAY:
            return order
        order.checkout_attempted_at = attempted_at
        order.save(update_fields=["checkout_attempted_at", "updated_at"])

    try:
        session = stripe.checkout.Session.create(
            api_key=settings.STRIPE_SECRET_KEY,
            idempotency_key=f"checkout-{order.public_code}",
            mode="payment",
            payment_method_types=["card"],
            customer_email=order.email,
            client_reference_id=str(order.public_code),
            metadata={"order": str(order.public_code)},
            line_items=[
                {
                    "price_data": {
                        "currency": "eur",
                        "product_data": {"name": item.label},
                        "unit_amount": item.unit_price_cents,
                    },
                    "quantity": item.quantity,
                }
                for item in order.items.all()
            ],
            expires_at=int(expiry.timestamp()),
            success_url=f"{_order_url(order)}?stripe=success",
            cancel_url=_order_url(order),
        )
    except (stripe.AuthenticationError, stripe.PermissionError, stripe.InvalidRequestError) as exc:
        logger.warning("Stripe rejected checkout for order %s: %s", order.pk, type(exc).__name__)
        if first_attempt:
            Order.objects.filter(
                pk=order.pk,
                status=Order.Status.PENDING,
                stripe_checkout_id="",
                checkout_attempted_at=attempted_at,
            ).update(status=Order.Status.CHECKOUT_FAILED, updated_at=timezone.now())
        return Order.objects.get(pk=order_id)
    except stripe.StripeError as exc:
        # A timeout can hide a successfully created session. Keep the seats reserved.
        logger.warning("Stripe checkout outcome unknown for order %s: %s", order.pk, type(exc).__name__)
        return order

    apply_checkout_session(session)
    return Order.objects.get(pk=order_id)


@transaction.atomic
def apply_checkout_session(session, *, payment_failed=False):
    public_code = session.get("client_reference_id")
    if not public_code:
        return
    try:
        order = Order.objects.select_for_update().get(public_code=public_code, total_cents__gt=0)
    except (Order.DoesNotExist, ValueError, ValidationError):
        return

    if not _session_matches(order, session):
        logger.warning("Ignoring mismatched Stripe Checkout Session for order %s", order.pk)
        return
    if order.status != Order.Status.PENDING:
        return

    _attach_session(order, session)
    if session.get("payment_status") == "paid":
        payment_intent_id = _object_id(session.get("payment_intent"))
        if payment_intent_id:
            _confirm(order, payment_intent_id)
    elif session.get("status") == "expired" or payment_failed:
        order.status = Order.Status.EXPIRED
        order.checkout_url = ""
        order.save(update_fields=["status", "checkout_url", "updated_at"])


def sync_checkout(order_id):
    order = Order.objects.get(pk=order_id)
    if order.status != Order.Status.PENDING or not settings.STRIPE_SECRET_KEY:
        return
    if order.stripe_checkout_id:
        apply_checkout_session(stripe.checkout.Session.retrieve(order.stripe_checkout_id, api_key=settings.STRIPE_SECRET_KEY))
        return

    now = timezone.now()
    expiry = _checkout_expiry(order)
    if expiry - now > STRIPE_MINIMUM_TTL:
        open_checkout(order.pk)
        return
    if now < expiry + STRIPE_CLOCK_MARGIN:
        return

    # A session response may have been lost. Only release the order after checking Stripe.
    sessions = stripe.checkout.Session.list(
        api_key=settings.STRIPE_SECRET_KEY,
        created={
            "gte": int((order.created_at - STRIPE_CLOCK_MARGIN).timestamp()),
            "lte": int(expiry.timestamp()),
        },
        limit=100,
    )
    for session in sessions.auto_paging_iter():
        if _session_matches(order, session):
            apply_checkout_session(session)
            return
    Order.objects.filter(pk=order.pk, status=Order.Status.PENDING, stripe_checkout_id="").update(
        status=Order.Status.EXPIRED, updated_at=timezone.now(),
    )


def _refund_attempt_reference(order):
    return f"refund-{order.public_code}-{order.refund_attempt}"


def _latest_refunds(order):
    result = stripe.Refund.list(
        api_key=settings.STRIPE_SECRET_KEY,
        payment_intent=order.stripe_payment_intent_id,
        limit=100,
    )
    return list(result.auto_paging_iter())


def _apply_refunds(order, refunds, *, current=None):
    if current is None and order.refund_attempt:
        reference = _refund_attempt_reference(order)
        current = next(
            (
                refund for refund in refunds
                if refund["id"] == order.stripe_refund_id or refund.get("metadata", {}).get("attempt") == reference
            ),
            None,
        )

    successful = sum(refund["amount"] for refund in refunds if refund.get("status") == "succeeded")
    order.refunded_cents = min(successful, order.total_cents)
    if order.total_cents and order.refunded_cents == order.total_cents:
        order.status = Order.Status.REFUNDED
    elif current and order.status == Order.Status.REFUND_PENDING:
        if current.get("status") in {"failed", "canceled", "succeeded"}:
            order.status = Order.Status.PAID
    if current:
        order.stripe_refund_id = current["id"]

    order.save(update_fields=["refunded_cents", "status", "stripe_refund_id", "updated_at"])


@transaction.atomic
def sync_refunds_for_payment(payment_intent_id):
    if not payment_intent_id:
        return
    try:
        order = Order.objects.select_for_update().get(stripe_payment_intent_id=payment_intent_id)
    except Order.DoesNotExist:
        return
    _apply_refunds(order, _latest_refunds(order))


@transaction.atomic
def _begin_refund(order_id):
    order = Order.objects.select_for_update().get(pk=order_id)
    if order.status != Order.Status.PAID:
        raise CommerceError("Solo se pueden reembolsar pedidos confirmados.")
    if order.total_cents == 0:
        order.status = Order.Status.REFUNDED
        order.save(update_fields=["status", "updated_at"])
        return order
    if not order.stripe_payment_intent_id or not settings.STRIPE_SECRET_KEY:
        raise CommerceError("No se encontró el pago en Stripe o Stripe todavía no está configurado.")

    order.status = Order.Status.REFUND_PENDING
    order.refund_amount_cents = 0
    order.refund_attempt += 1
    order.refund_requested_at = timezone.now()
    order.stripe_refund_id = ""
    order.save(update_fields=["status", "refund_amount_cents", "refund_attempt", "refund_requested_at", "stripe_refund_id", "updated_at"])
    return order


def _submit_refund(order_id):
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.status != Order.Status.REFUND_PENDING:
            return order
        refunds = _latest_refunds(order)
        _apply_refunds(order, refunds)
        if order.status != Order.Status.REFUND_PENDING or order.stripe_refund_id:
            return order

        reference = _refund_attempt_reference(order)
        if not order.refund_amount_cents:
            order.refund_amount_cents = order.total_cents - order.refunded_cents
            order.save(update_fields=["refund_amount_cents", "updated_at"])
        try:
            refund = stripe.Refund.create(
                api_key=settings.STRIPE_SECRET_KEY,
                idempotency_key=reference,
                payment_intent=order.stripe_payment_intent_id,
                amount=order.refund_amount_cents,
                reason="requested_by_customer",
                metadata={"order": str(order.public_code), "attempt": reference},
            )
        except (stripe.AuthenticationError, stripe.PermissionError, stripe.InvalidRequestError) as exc:
            logger.warning("Stripe rejected refund for order %s: %s", order.pk, type(exc).__name__)
            # Reload to pick up a concurrently initiated refund from the Stripe dashboard.
            try:
                refunds = _latest_refunds(order)
            except stripe.StripeError:
                return order
            _apply_refunds(order, refunds)
            if order.status == Order.Status.REFUND_PENDING and not order.stripe_refund_id:
                order.status = Order.Status.PAID
                order.save(update_fields=["status", "updated_at"])
            return order
        except stripe.StripeError as exc:
            logger.warning("Stripe refund outcome unknown for order %s: %s", order.pk, type(exc).__name__)
            return order

        refunds = [item for item in refunds if item["id"] != refund["id"]]
        _apply_refunds(order, [*refunds, refund], current=refund)
        return order


def refund_order(order_id):
    order = _begin_refund(order_id)
    if order.status != Order.Status.REFUND_PENDING:
        return order
    try:
        order = _submit_refund(order.pk)
    except stripe.StripeError as exc:
        logger.warning("Stripe refund outcome unknown for order %s: %s", order.pk, type(exc).__name__)
    if order.status == Order.Status.PAID:
        raise CommerceError("Stripe no ha completado el reembolso. Revisa el pago en Stripe e inténtalo otra vez.")
    return order


def reconcile_refund(order_id):
    if settings.STRIPE_SECRET_KEY:
        _submit_refund(order_id)
