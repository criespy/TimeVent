from core.permissions import get_profile

from . import services
from .forms import TimerStartForm


def timer(request):
    """Running-timer bar data for every authenticated page."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    profile = get_profile(user)
    employee = profile.employee if profile else None
    if employee is None:
        # e.g. superuser without a linked employee: base.html shows a
        # hint instead of the timer form, no crash.
        return {"timer_employee": None, "running_entry": None}
    running = services.running_entry(employee)
    return {
        "timer_employee": employee,
        "running_entry": running,
        "timer_form": TimerStartForm(employee=employee),
    }
