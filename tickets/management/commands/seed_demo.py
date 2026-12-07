from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from tickets.models import Event, Performance, TicketType


class Command(BaseCommand):
    help = "Crea una agenda de demostración con conciertos ficticios y entradas de prueba."

    @transaction.atomic
    def handle(self, *args, **options):
        upcoming = timezone.localdate() + timedelta(days=10)
        friday = upcoming + timedelta(days=(4 - upcoming.weekday()) % 7)

        events = [
            {
                "title": "Noche Magnética",
                "slug": "noche-magnetica",
                "artist": "Vera Norte",
                "description": "Vera Norte lleva al directo sus guitarras envolventes y sus letras a media luz. Una noche de indie eléctrico con apertura de puertas treinta minutos antes del concierto.",
                "cover": "hero",
                "dates": [(0, "Sala El Sol", "Madrid", 285), (28, "Sala Loco Club", "València", 280)],
                "tiers": [
                    ("General", TicketType.Kind.GENERAL, 2200, None),
                    ("Anticipada", TicketType.Kind.EARLY, 1800, 60),
                    ("Reducida", TicketType.Kind.REDUCED, 1200, 35),
                    ("Gratuita", TicketType.Kind.FREE, 0, 12),
                ],
            },
            {
                "title": "Las Luces Bajas",
                "slug": "las-luces-bajas",
                "artist": "Las Luces Bajas",
                "description": "Canciones de voz cercana y guitarras cálidas en una sala pequeña. Las Luces Bajas presentan su nuevo directo en Barcelona.",
                "cover": "card-01",
                "dates": [(7, "Sala Laut", "Barcelona", 180)],
                "tiers": [("General", TicketType.Kind.GENERAL, 1600, None)],
            },
            {
                "title": "Niebla Club",
                "slug": "niebla-club",
                "artist": "Niebla Club",
                "description": "Un directo electrónico entre sintetizadores, bajos profundos y pulsos de club. El concierto será de pie y la sala abre treinta minutos antes.",
                "cover": "card-02",
                "dates": [(14, "Sala Moon", "València", 300)],
                "tiers": [("General", TicketType.Kind.GENERAL, 2400, None), ("Anticipada", TicketType.Kind.EARLY, 1900, 80)],
            },
            {
                "title": "Patio Abierto",
                "slug": "patio-abierto",
                "artist": "Patio Abierto",
                "description": "Guitarras de garaje y dos voces al aire libre. La entrada es gratuita con reserva previa hasta completar el aforo.",
                "cover": "card-03",
                "dates": [(21, "Patio Alameda", "Sevilla", 140)],
                "tiers": [("Gratuita", TicketType.Kind.FREE, 0, None)],
            },
        ]

        for data in events:
            event, _ = Event.objects.get_or_create(
                slug=data["slug"],
                defaults={
                    "title": data["title"],
                    "artist": data["artist"],
                    "description": data["description"],
                    "image_url": f"/static/tickets/images/{data['cover']}.webp",
                    "is_published": True,
                },
            )
            for days, venue, city, capacity in data["dates"]:
                starts_at = timezone.make_aware(datetime.combine(friday + timedelta(days=days), time(21)))
                performance, _ = Performance.objects.get_or_create(
                    event=event,
                    venue=venue,
                    city=city,
                    defaults={"capacity": capacity, "starts_at": starts_at, "is_published": True},
                )
                for name, kind, price, quota in data["tiers"]:
                    TicketType.objects.get_or_create(
                        performance=performance,
                        name=name,
                        defaults={"kind": kind, "price_cents": price, "quota": quota},
                    )

        self.stdout.write(self.style.SUCCESS("Agenda de demostración disponible."))
