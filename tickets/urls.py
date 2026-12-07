from django.urls import include, path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("fecha/<int:pk>/", views.performance_detail, name="performance"),
    path("", include("tickets.commerce_urls")),
    path("", include("tickets.scanner_urls")),
]
