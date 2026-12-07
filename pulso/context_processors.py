from django.conf import settings


def public_settings(request):
    return {"site_name": settings.SITE_NAME, "source_url": settings.SOURCE_URL}
