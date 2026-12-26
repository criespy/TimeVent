from .models import WorkspaceSettings
from .permissions import get_profile, is_admin


def workspace(request):
    return {
        "workspace": WorkspaceSettings.get_solo(),
        "profile": get_profile(getattr(request, "user", None)),
        "user_is_admin": is_admin(getattr(request, "user", None)),
    }
