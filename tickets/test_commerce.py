import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

import stripe
from django.core import mail
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .commerce import (
    CommerceError,
    apply_checkout_session,
    get_availability,
    open_checkout,
    refund_order,
    reserve_order,
    sync_checkout,
)
from .models import Event, Order, Performance, TicketType


@override_settings(
    ROOT_URLCONF="tickets.commerce_urls",
    SITE_URL="https://testserver",
    STRIPE_SECRET_KEY="sk_test_placeholder",
    STRIPE_WEBHOOK_SECRET="whsec_test_placeholder",
)
class CommerceTests(TestCase):
    def setUp(self):
        event = Event.objects.create(title="Festival", slug="festival", is_published=True)
        self.performance = Performance.objects.create(
            event=event,
            starts_at=timezone.now() + timedelta(days=1),
            venue="Sala",
            city="Madrid",
            capacity=3,
            is_published=True,
        )
        self.free = TicketType.objects.create(
            performance=self.performance, kind=TicketType.Kind.FREE, name="Gratuita", price_cents=0,
        )
        self.paid = TicketType.objects.create(
            performance=self.performance, name="General", price_cents=2_000, quota=2,
        )

    def session(self, order, *, paid=True):
        return {
            "id": "cs_test_checkout",
            "client_reference_id": str(order.public_code),
            "metadata": {"order": str(order.public_code)},
            "mode": "payment",
            "currency": "eur",
            "amount_total": order.total_cents,
            "status": "complete" if paid else "open",
            "payment_status": "paid" if paid else "unpaid",
            "payment_intent": "pi_test_payment" if paid else None,
            "url": None if paid else "https://checkout.stripe.com/c/pay/cs_test_checkout",
        }

    def test_free_order_issues_one_qr_per_ticket_and_reserves_shared_capacity(self):
        with self.captureOnCommitCallbacks(execute=True):
            order = reserve_order(self.performance.pk, "buyer@example.com", {self.free.pk: 2})

        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.tickets.values("code").distinct().count(), 2)
        self.assertEqual(get_availability(self.performance), (1, {self.free.pk: 1, self.paid.pk: 1}))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(len(mail.outbox[0].attachments), 2)
        with self.assertRaises(CommerceError):
            reserve_order(self.performance.pk, "other@example.com", {self.free.pk: 1, self.paid.pk: 1})

        qr = self.client.get(reverse("ticket_qr", args=[order.tickets.first().code]))
        self.assertEqual(qr.status_code, 200)
        self.assertEqual(qr["Content-Type"], "image/png")
        self.assertTrue(qr.content.startswith(b"\x89PNG"))

    def test_pending_orders_reserve_tier_quota_until_stripe_confirms_expiration(self):
        order = reserve_order(self.performance.pk, "buyer@example.com", {self.paid.pk: 2})
        self.assertEqual(get_availability(self.performance), (1, {self.free.pk: 1, self.paid.pk: 0}))
        with self.assertRaises(CommerceError):
            reserve_order(self.performance.pk, "other@example.com", {self.paid.pk: 1})

        expired = {**self.session(order, paid=False), "status": "expired"}
        apply_checkout_session(expired)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.EXPIRED)
        self.assertEqual(get_availability(self.performance), (3, {self.free.pk: 3, self.paid.pk: 2}))

    def test_webhook_checks_signature_and_does_not_duplicate_paid_tickets(self):
        order = reserve_order(self.performance.pk, "buyer@example.com", {self.paid.pk: 1, self.free.pk: 1})
        payload = json.dumps({
            "object": "event",
            "id": "evt_test",
            "type": "checkout.session.completed",
            "data": {"object": self.session(order)},
        })
        timestamp = int(time.time())
        digest = hmac.new(
            b"whsec_test_placeholder", f"{timestamp}.{payload}".encode(), hashlib.sha256,
        ).hexdigest()
        path = reverse("stripe_webhook")
        bad = self.client.post(path, payload, content_type="application/json", headers={"Stripe-Signature": "invalid"})
        self.assertEqual(bad.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertFalse(order.tickets.exists())

        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(2):
                response = self.client.post(
                    path, payload, content_type="application/json",
                    headers={"Stripe-Signature": f"t={timestamp},v1={digest}"},
                )
                self.assertEqual(response.status_code, 200)

        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.stripe_payment_intent_id, "pi_test_payment")
        self.assertEqual(order.tickets.count(), 2)
        self.assertEqual(len(mail.outbox), 1)

    @patch("tickets.commerce.stripe.checkout.Session.create", side_effect=stripe.APIConnectionError("test timeout"))
    @patch("tickets.commerce.stripe.checkout.Session.list")
    def test_reconciles_paid_session_when_checkout_response_was_lost(self, list_sessions, create_session):
        order = reserve_order(self.performance.pk, "buyer@example.com", {self.paid.pk: 2})
        order = open_checkout(order.pk)
        create_session.assert_called_once()
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertEqual(get_availability(self.performance)[0], 1)

        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=51))
        list_sessions.return_value = SimpleNamespace(auto_paging_iter=lambda: iter([self.session(order)]))
        sync_checkout(order.pk)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.tickets.count(), 2)

    @patch("tickets.commerce.stripe.checkout.Session.create")
    def test_definitive_error_after_a_timeout_keeps_reservation_until_reconciled(self, create_session):
        create_session.side_effect = [
            stripe.APIConnectionError("test timeout"),
            stripe.InvalidRequestError("test rejection", "expires_at"),
        ]
        order = reserve_order(self.performance.pk, "buyer@example.com", {self.paid.pk: 2})
        open_checkout(order.pk)
        Order.objects.filter(pk=order.pk).update(checkout_attempted_at=timezone.now() - timedelta(minutes=1))

        order = open_checkout(order.pk)

        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertEqual(get_availability(self.performance)[0], 1)
        keys = [call.kwargs["idempotency_key"] for call in create_session.call_args_list]
        self.assertEqual(keys, [f"checkout-{order.public_code}"] * 2)

    @patch("tickets.commerce.stripe.Refund.create")
    @patch("tickets.commerce.stripe.Refund.list")
    def test_refunds_remaining_amount_and_does_not_reopen_scanned_seats(self, list_refunds, create_refund):
        order = reserve_order(self.performance.pk, "buyer@example.com", {self.paid.pk: 2})
        apply_checkout_session(self.session(order))
        used = order.tickets.first()
        used.checked_in_at = timezone.now()
        used.save(update_fields=["checked_in_at"])
        partial = {"id": "re_partial", "status": "succeeded", "amount": 500}
        list_refunds.return_value = SimpleNamespace(auto_paging_iter=lambda: iter([partial]))
        create_refund.return_value = {"id": "re_remaining", "status": "succeeded", "amount": 3_500}

        refunded = refund_order(order.pk)

        self.assertEqual(create_refund.call_args.kwargs["amount"], 3_500)
        self.assertEqual(refunded.refunded_cents, 4_000)
        self.assertEqual(refunded.status, Order.Status.REFUNDED)
        self.assertEqual(get_availability(self.performance), (2, {self.free.pk: 2, self.paid.pk: 1}))
        self.assertEqual(self.client.get(reverse("ticket_qr", args=[used.code])).status_code, 404)


@skipUnless(connection.vendor == "postgresql", "La concurrencia de filas requiere PostgreSQL.")
@override_settings(STRIPE_SECRET_KEY="sk_test_placeholder")
class InventoryConcurrencyTests(TransactionTestCase):
    def test_only_one_concurrent_order_can_reserve_the_last_seat(self):
        event = Event.objects.create(title="Festival", slug="festival", is_published=True)
        performance = Performance.objects.create(
            event=event,
            starts_at=timezone.now() + timedelta(days=1),
            venue="Sala",
            city="Madrid",
            capacity=1,
            is_published=True,
        )
        tier = TicketType.objects.create(performance=performance, name="General", price_cents=2_000)
        start = Barrier(2, timeout=5)

        def reserve(email):
            try:
                start.wait()
                reserve_order(performance.pk, email, {tier.pk: 1})
                return True
            except CommerceError:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(reserve, ("one@example.com", "two@example.com")))

        self.assertCountEqual(outcomes, [True, False])
        self.assertEqual(performance.orders.count(), 1)
        self.assertEqual(get_availability(performance)[0], 0)
