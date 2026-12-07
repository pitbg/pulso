from django.urls import path

from . import commerce_views


urlpatterns = [
    path("fecha/<int:pk>/comprar/", commerce_views.checkout, name="checkout"),
    path("pedido/<uuid:code>/", commerce_views.order_detail, name="order"),
    path("entrada/<uuid:code>/qr/", commerce_views.ticket_qr, name="ticket_qr"),
    path("stripe/webhook/", commerce_views.stripe_webhook, name="stripe_webhook"),
]
