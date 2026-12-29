from core.models import UserProfile, WorkspaceSettings
from core.permissions import get_profile, is_admin

from . import services
from .forms import TimerStartForm
from .models import WeeklySubmission


def timer(request):
    """Running-timer bar + approvals nav data for every page."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}
    profile = get_profile(user)
    employee = profile.employee if profile else None
    # Approvals nav: manager/admin (or anyone with direct reports),
    # while approval is on or submissions are still pending.
    pending = services.decidable_submissions(employee, user).count()
    is_managerish = bool(
        is_admin(user)
        or (profile and profile.role in (
            UserProfile.Role.ADMIN, UserProfile.Role.MANAGER))
        or (employee and employee.direct_reports.exists())
    )
    workspace = WorkspaceSettings.get_solo()
    any_pending = WeeklySubmission.objects.filter(
        status=WeeklySubmission.Status.SUBMITTED
    ).exists()
    # Leave nav badge: pending requests this user can decide.
    from team.models import LeaveRequest

    if employee is None:
        leave_pending = 0
    elif is_admin(user):
        leave_qs = LeaveRequest.objects.filter(
            status=LeaveRequest.Status.PENDING)
        if employee.manager_id is not None:
            leave_qs = leave_qs.exclude(employee=employee)
        leave_pending = leave_qs.count()
    else:
        leave_pending = LeaveRequest.objects.filter(
            status=LeaveRequest.Status.PENDING,
            employee__manager=employee).count()
    approvals_nav = {
        "leave_pending": leave_pending,
        "show_approvals": is_managerish and (
            workspace.approval_enabled or any_pending
        ),
        "approvals_pending": pending,
        "show_team": is_managerish,
    }
    if employee is None:
        # e.g. superuser without a linked employee: base.html shows a
        # hint instead of the timer form, no crash.
        return {"timer_employee": None, "running_entry": None,
                **approvals_nav}
    running = services.running_entry(employee)
    return {
        "timer_employee": employee,
        "running_entry": running,
        # Quick-resume row on the start card; pointless while a
        # timer is already running.
        "latest_entry": (
            None if running
            else services.latest_continuable_entry(employee)
        ),
        "timer_form": TimerStartForm(employee=employee),
        **approvals_nav,
    }
