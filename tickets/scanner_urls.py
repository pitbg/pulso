from django.contrib.auth.views import LogoutView
from django.urls import path, reverse_lazy

from . import scanner


urlpatterns = [
    path("acceso/", scanner.scanner, name="scanner"),
    path("acceso/entrar/", scanner.ScannerLoginView.as_view(), name="scanner_login"),
    path("acceso/salir/", LogoutView.as_view(next_page=reverse_lazy("scanner_login")), name="scanner_logout"),
    path("acceso/validar/", scanner.validate_ticket, name="validate_ticket"),
    path("acceso/manifest.webmanifest", scanner.scanner_manifest, name="scanner_manifest"),
    path("acceso/service-worker.js", scanner.scanner_worker, name="scanner_worker"),
]
