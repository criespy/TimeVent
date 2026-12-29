from django.conf import settings
from django.urls import include, path, re_path
from django.views.static import serve


def media_serve(request, path):
    """Serve uploaded files (workspace logo) in every mode.

    WhiteNoise only covers staticfiles, and gating media on DEBUG
    left the production logo a 404. Internal app, tiny files.
    """
    return serve(request, path, document_root=settings.MEDIA_ROOT)


urlpatterns = [
    path("", include("core.urls")),
    path("", include("team.urls")),
    path("", include("tracking.urls")),
    path("", include("work.urls")),
    path("projects/", include("projects.browse_urls")),
    path("console/projects/", include("projects.urls")),
    re_path(r"^media/(?P<path>.*)$", media_serve),
]
