"""Tiny audit helper: record(actor_user, action, obj, summary)."""

from .models import AuditLog


def record(user, action, obj=None, summary="", actor_employee=None):
    employee = actor_employee
    username = ""
    if user is not None and getattr(user, "is_authenticated", False):
        username = user.get_username()
        profile = getattr(user, "profile", None)
        if profile is not None and employee is None:
            employee = profile.employee
    return AuditLog.objects.create(
        actor_employee=employee,
        actor_username=username,
        action=action,
        object_repr=str(obj)[:300] if obj is not None else "",
        summary=summary,
    )
