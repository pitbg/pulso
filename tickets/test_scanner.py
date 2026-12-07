from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Event, Order, OrderItem, Performance, Ticket, TicketType


class ScannerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        event = Event.objects.create(title="Prueba de sala", slug="prueba-sala")
        cls.performance = Performance.objects.create(
            event=event, starts_at=timezone.now(), venue="Sala", city="Madrid", capacity=5,
        )
        cls.other_date = Performance.objects.create(
            event=event, starts_at=timezone.now() + timedelta(days=1), venue="Sala", city="Madrid", capacity=5,
        )
        category = TicketType.objects.create(
            performance=cls.performance, name="Gratuita", kind=TicketType.Kind.FREE, price_cents=0,
        )
        cls.order = Order.objects.create(
            performance=cls.performance, email="asistente@example.test", status=Order.Status.PAID, total_cents=0,
        )
        line = OrderItem.objects.create(
            order=cls.order, ticket_type=category, label=category.name, quantity=1, unit_price_cents=0,
        )
        cls.ticket = Ticket.objects.create(order=cls.order, order_item=line)
        cls.staff = get_user_model().objects.create_user(username="puerta")
        cls.staff.user_permissions.add(Permission.objects.get(content_type__app_label="tickets", codename="scan_ticket"))

    def post_scan(self, performance=None):
        return self.client.post(reverse("validate_ticket"), {
            "performance": (performance or self.performance).pk,
            "code": str(self.ticket.code),
        })

    def test_scanner_permission_and_csrf(self):
        self.assertRedirects(self.client.get(reverse("scanner")), f"{reverse('scanner_login')}?next={reverse('scanner')}")
        self.assertEqual(self.post_scan().status_code, 401)
        self.client.force_login(get_user_model().objects.create_user(username="invitado"))
        self.assertEqual(self.post_scan().status_code, 403)

        strict_client = Client(enforce_csrf_checks=True)
        strict_client.force_login(self.staff)
        self.assertEqual(strict_client.get(reverse("scanner")).status_code, 200)
        self.assertEqual(strict_client.post(reverse("validate_ticket"), {
            "performance": self.performance.pk,
            "code": str(self.ticket.code),
        }).status_code, 403)

    def test_check_in_records_the_first_scan_only(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.post_scan().json()["status"], "accepted")
        self.ticket.refresh_from_db()
        first_scan_at = self.ticket.checked_in_at
        self.assertIsNotNone(first_scan_at)
        self.assertEqual(self.ticket.checked_in_by, self.staff)

        repeated = self.post_scan()
        self.assertEqual(repeated.status_code, 409)
        self.assertEqual(repeated.json()["status"], "already_used")
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.checked_in_at, first_scan_at)

    def test_other_date_and_refunded_orders_leave_ticket_unchecked(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.post_scan(self.other_date).json()["status"], "wrong_date")

        for status in (Order.Status.REFUND_PENDING, Order.Status.REFUNDED):
            with self.subTest(status=status):
                self.order.status = status
                self.order.save(update_fields=["status"])
                self.assertEqual(self.post_scan().json()["status"], "unavailable")
                self.ticket.refresh_from_db()
                self.assertIsNone(self.ticket.checked_in_at)
