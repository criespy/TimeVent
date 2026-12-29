from .models import WorkspaceSettings
from .permissions import get_profile, is_admin

# url_name prefix -> sidebar item key, for active highlighting.
NAV_PREFIXES = (
    ("console_employee", "console_employees"),
    ("console_user", "console_users"),
    ("console_client", "console_clients"),
    ("console_project", "console_projects"),
    ("console_task", "console_tasks"),
    ("console_tag", "console_tags"),
    ("console_email_settings", "console_email_settings"),
    ("console_skill", "console_skills"),
    ("console_settings", "console_settings"),
    ("console_audit", "console_audit"),
    ("console_home", "console_home"),
    ("entry_", "entries"),
    ("entries", "entries"),
    ("timesheet", "timesheet"),
    ("kanban", "kanban"),
    ("project_", "projects"),
    ("approval", "approvals"),
    ("reports", "reports"),
    ("leave", "leave"),
    ("team", "team"),
    ("dashboard", "dashboard"),
)


def workspace(request):
    match = getattr(request, "resolver_match", None)
    url_name = match.url_name if match else ""
    active_nav = ""
    for prefix, key in NAV_PREFIXES:
        if url_name.startswith(prefix):
            active_nav = key
            break
    return {
        "workspace": WorkspaceSettings.get_solo(),
        "profile": get_profile(getattr(request, "user", None)),
        "user_is_admin": is_admin(getattr(request, "user", None)),
        "current_url_name": url_name,
        "active_nav": active_nav,
        "console_open": url_name.startswith("console_"),
    }
