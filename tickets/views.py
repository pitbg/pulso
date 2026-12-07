from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from .commerce import MAX_TICKETS_PER_ORDER, get_availability
from .models import Performance, TicketType


def _published_performances():
    return Performance.objects.filter(
        is_published=True,
        event__is_published=True,
    ).select_related("event").order_by("starts_at", "pk")


def home(request):
    upcoming = list(
        _published_performances()
        .filter(starts_at__gte=timezone.now())
        .prefetch_related(Prefetch("ticket_types", queryset=TicketType.objects.filter(is_active=True)))
    )
    cities = sorted({performance.city for performance in upcoming if performance.city}, key=str.casefold)
    city = request.GET.get("ciudad", "")
    if city not in cities:
        city = ""

    featured = upcoming[0] if upcoming else None
    agenda = upcoming[1:] if not city and len(upcoming) > 1 else upcoming
    performances = []
    for performance in agenda:
        if city and performance.city != city:
            continue
        remaining, by_type = get_availability(performance)
        prices = [
            ticket_type.price_cents
            for ticket_type in performance.ticket_types.all()
            if by_type.get(ticket_type.pk, 0)
        ]
        performances.append({
            "performance": performance,
            "price_cents": min(prices) if prices else None,
            "mixed_prices": 0 in prices and max(prices) > 0,
            "sold_out": remaining < 1,
        })

    return render(request, "tickets/home.html", {
        "featured": featured,
        "performances": performances,
        "cities": cities,
        "city": city,
    })


def performance_detail(request, pk):
    performance = get_object_or_404(_published_performances(), pk=pk)
    now = timezone.now()
    remaining, by_type = get_availability(performance)
    ticket_options = [
        {
            "ticket_type": ticket_type,
            "maximum": min(by_type.get(ticket_type.pk, 0), MAX_TICKETS_PER_ORDER),
            "sales_start": ticket_type.sales_start if ticket_type.sales_start and ticket_type.sales_start > now else None,
        }
        for ticket_type in performance.ticket_types.filter(is_active=True).order_by("pk")
    ]
    other_dates = (
        _published_performances()
        .filter(event=performance.event, starts_at__gte=now)
        .exclude(pk=performance.pk)
    )
    return render(request, "tickets/performance.html", {
        "performance": performance,
        "ticket_options": ticket_options,
        "has_tickets": any(option["maximum"] for option in ticket_options),
        "sold_out": remaining < 1 and performance.starts_at > now,
        "past": performance.starts_at <= now,
        "other_dates": other_dates,
        "max_tickets": MAX_TICKETS_PER_ORDER,
    })
