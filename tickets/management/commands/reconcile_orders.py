import logging

import stripe
from django.core.management.base import BaseCommand

from tickets.commerce import reconcile_refund, send_tickets_email, sync_checkout
from tickets.models import Order


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Reconcilia pagos y reembolsos pendientes y reintenta enviar entradas por correo."

    def handle(self, *args, **options):
        for status, action in (
            (Order.Status.PENDING, sync_checkout),
            (Order.Status.REFUND_PENDING, reconcile_refund),
        ):
            orders = Order.objects.filter(status=status).order_by("created_at")
            for order_id in orders.values_list("pk", flat=True).iterator():
                try:
                    action(order_id)
                except stripe.StripeError as exc:
                    logger.warning("Could not reconcile order %s: %s", order_id, type(exc).__name__)
        unsent = Order.objects.filter(status=Order.Status.PAID, emailed_at__isnull=True)
        for order_id in unsent.values_list("pk", flat=True).iterator():
            send_tickets_email(order_id)
