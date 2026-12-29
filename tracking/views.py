from datetime import date, timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.models import UserProfile, WorkspaceSettings
from core.permissions import get_profile, is_admin

from . import services
from .forms import ManualEntryForm, TimerStartForm
from .models import TimeEntry, WeeklySubmission


def employee_required(view):
    """Login + linked employee. A superuser without an employee
    profile gets a hint page instead of a crash."""

    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        profile = get_profile(request.user)
        if profile is None:
            return render(request, "tracking/no_employee.html", status=200)
        request.employee = profile.employee
        return view(request, *args, **kwargs)

    return wrapper


def _safe_next(request, fallback):
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if nxt and url_has_allowed_host_and_scheme(
        nxt, allowed_hosts={request.get_host()}
    ):
        return nxt
    return fallback


def _parse_week(request):
    raw = request.GET.get("week") or request.POST.get("week") or ""
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        day = timezone.localdate()
    return services.week_start(day)


def _week_context(monday):
    today = timezone.localdate()
    return {
        "monday": monday,
        "sunday": monday + timedelta(days=6),
        "prev_week": (monday - timedelta(days=7)).isoformat(),
        "next_week": (monday + timedelta(days=7)).isoformat(),
        "this_week": services.week_start(today).isoformat(),
        "is_current_week": monday == services.week_start(today),
        "days": [monday + timedelta(days=i) for i in range(7)],
    }


# ------------------------------------------------------------------- timer

@employee_required
@require_POST
def timer_start(request):
    form = TimerStartForm(request.POST, employee=request.employee)
    if form.is_valid():
        data = form.cleaned_data
        try:
            services.start_timer(
                request.employee,
                data["project"],
                task=data["task"],
                description=data["description"],
                tags=list(data["tags"]),
                billable=data["billable"],
            )
            messages.success(request, _("Timer started."))
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    else:
        # Name the missing/invalid fields (description, project, and
        # task are all required) instead of a generic failure.
        parts = []
        for field, errors in form.errors.items():
            if field == "__all__":
                parts.extend(errors)
            else:
                label = form.fields[field].label or field
                parts.extend(f"{label}: {error}" for error in errors)
        messages.error(
            request,
            " ".join(parts) or _("Could not start the timer."),
        )
    return redirect(_safe_next(request, reverse("entries")))


@employee_required
@require_POST
def timer_stop(request):
    try:
        services.stop_timer(request.employee)
        messages.success(request, _("Timer stopped."))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(_safe_next(request, reverse("entries")))


@employee_required
@require_POST
def entry_continue(request, pk):
    entry = get_object_or_404(
        TimeEntry, pk=pk, employee=request.employee
    )
    try:
        services.continue_entry(request.employee, entry)
        messages.success(request, _("Timer started."))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(_safe_next(request, reverse("entries")))


# ----------------------------------------------------------------- entries

def _entries_context(request, monday, form=None):
    employee = request.employee
    range_start, range_end = services.week_range(monday)
    entries = list(
        services.own_entries_overlapping(employee, range_start, range_end)
    )
    totals = services.daily_totals(employee, monday)
    for entry in entries:
        entry.locked = entry.is_locked()
    today = timezone.localdate()
    grouped = []
    for offset in range(7):
        day = monday + timedelta(days=offset)
        # An entry is listed on its local start day (entries that
        # started before this week but overlap it land on Monday);
        # daily totals still split by overlap. Newest entry first.
        day_entries = [
            e for e in reversed(entries)
            if max(timezone.localtime(e.started_at).date(), monday) == day
        ]
        grouped.append({
            "day": day,
            "entries": day_entries,
            "entry_count": len(day_entries),
            "total_seconds": totals[offset],
            "is_today": day == today,
            "is_yesterday": day == today - timedelta(days=1),
            "has_locked": any(e.locked for e in day_entries),
            "has_running": any(e.is_running for e in day_entries),
            "is_open": False,
        })
    # Today first, then past days descending, then future days
    # ascending (so a Monday today is not buried at the bottom;
    # a past week is simply descending, a future week ascending).
    # One card expanded: ?open=YYYY-MM-DD wins, else today when it
    # has entries, else the most recent day with entries, else
    # today (or the newest day of a past/future week).
    def day_order(group):
        day = group["day"]
        if day == today:
            return (0, 0)
        if day < today:
            return (1, -day.toordinal())
        return (2, day.toordinal())

    grouped.sort(key=day_order)
    open_day = None
    raw_open = request.GET.get("open") or request.POST.get("open")
    if raw_open:
        try:
            candidate = date.fromisoformat(raw_open)
        except ValueError:
            candidate = None
        if candidate is not None and monday <= candidate <= monday + timedelta(days=6):
            open_day = candidate
    if open_day is None:
        with_entries = [g["day"] for g in grouped if g["entries"]]
        if today in with_entries:
            open_day = today
        elif with_entries:
            open_day = max(with_entries)
        elif monday <= today <= monday + timedelta(days=6):
            open_day = today
        else:
            open_day = monday + timedelta(days=6)
    for group in grouped:
        group["is_open"] = group["day"] == open_day
    running = services.running_entry(employee)
    workspace = WorkspaceSettings.get_solo()
    context = _week_context(monday)
    context.update({
        "grouped_days": grouped,
        "week_total_seconds": sum(totals),
        "form": form or ManualEntryForm(employee=employee),
        "running_entry": running,
        "long_timer": bool(running and running.is_long_running),
        "approval_enabled": workspace.approval_enabled,
        "week_status": services.week_status(employee, monday),
        "week_grandfathered": services.week_is_grandfathered(
            monday, workspace
        ),
    })
    return context


@employee_required
def entry_list(request):
    monday = _parse_week(request)
    return render(
        request, "tracking/entries.html",
        _entries_context(request, monday),
    )


@employee_required
@require_POST
def entry_create(request):
    monday = _parse_week(request)
    form = ManualEntryForm(request.POST, employee=request.employee)
    if form.is_valid():
        data = form.cleaned_data
        if data["ended_at"] is None:
            form.add_error(
                "ended_at",
                _("Give an end time or a duration for a manual entry."),
            )
        else:
            try:
                created = services.create_manual_entry(
                    request.employee,
                    data["project"],
                    data["started_at"],
                    data["ended_at"],
                    task=data["task"],
                    description=data["description"],
                    tags=list(data["tags"]),
                    billable=data["billable"],
                    actor_user=request.user,
                )
                messages.success(request, _("Entry added."))
                entry_day = timezone.localtime(created.started_at).date()
                return redirect(
                    f"{reverse('entries')}?week={monday}&open={entry_day}"
                )
            except ValidationError as exc:
                form.add_error(None, exc)
    return render(
        request, "tracking/entries.html",
        _entries_context(request, monday, form=form),
    )


@employee_required
def entry_edit(request, pk):
    # Own entries, or any entry for an admin (incl. locked, audited).
    qs = TimeEntry.objects.select_related("project", "task", "employee") \
        .prefetch_related("tags")
    if not is_admin(request.user):
        qs = qs.filter(employee=request.employee)
    entry = get_object_or_404(qs, pk=pk)
    form = ManualEntryForm(
        request.POST or None,
        employee=entry.employee if is_admin(request.user)
        else request.employee,
        entry=entry,
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        ended_at = data["ended_at"]
        if ended_at is None and not entry.is_running:
            form.add_error(
                "ended_at",
                _("Give an end time or a duration for a manual entry."),
            )
        else:
            try:
                services.update_entry(
                    request.employee,
                    entry,
                    data["project"],
                    data["started_at"],
                    ended_at,
                    task=data["task"],
                    description=data["description"],
                    tags=list(data["tags"]),
                    billable=data["billable"],
                    actor_user=request.user,
                )
                messages.success(request, _("Entry updated."))
                entry_day = timezone.localtime(entry.started_at).date()
                monday = services.week_start(entry_day)
                return redirect(
                    f"{reverse('entries')}?week={monday}&open={entry_day}"
                )
            except ValidationError as exc:
                form.add_error(None, exc)
    return render(
        request, "tracking/entry_form.html",
        {"form": form, "entry": entry, "title": _("Edit entry")},
    )


@employee_required
@require_POST
def entry_delete(request, pk):
    qs = TimeEntry.objects.all()
    if not is_admin(request.user):
        qs = qs.filter(employee=request.employee)
    entry = get_object_or_404(qs, pk=pk)
    entry_day = timezone.localtime(entry.started_at).date()
    monday = services.week_start(entry_day)
    try:
        services.delete_entry(request.employee, entry,
                              actor_user=request.user)
        messages.success(request, _("Entry deleted."))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(f"{reverse('entries')}?week={monday}&open={entry_day}")


# --------------------------------------------------------------- timesheet

def _timesheet_context(request, monday):
    employee = request.employee
    workspace = WorkspaceSettings.get_solo()
    submission = services.submission_for(employee, monday)
    status = submission.status if submission else WeeklySubmission.Status.DRAFT
    totals = services.daily_totals(employee, monday)
    copy_previous = request.GET.get("copy") == "1"
    context = _week_context(monday)
    context.update({
        "rows": services.timesheet_rows(
            employee, monday, include_previous=copy_previous
        ),
        "daily_totals": totals,
        "week_total_seconds": sum(totals),
        "copy_previous": copy_previous,
        "approval_enabled": workspace.approval_enabled,
        "approval_applies": services.approval_applies(monday, workspace),
        "approval_effective_from": workspace.approval_effective_from,
        "week_grandfathered": services.week_is_grandfathered(
            monday, workspace
        ),
        "submission": submission,
        "week_status": status,
        "status_label": dict(WeeklySubmission.Status.choices)[status],
        "can_submit": (
            services.approval_applies(monday, workspace)
            and status in (WeeklySubmission.Status.DRAFT,
                           WeeklySubmission.Status.REJECTED)
            and monday <= services.week_start(timezone.localdate())
        ),
        "can_withdraw": status == WeeklySubmission.Status.SUBMITTED,
    })
    return context


@employee_required
def timesheet(request):
    monday = _parse_week(request)
    return render(
        request, "tracking/timesheet.html",
        _timesheet_context(request, monday),
    )


@employee_required
def timesheet_submit(request):
    """GET = confirm step (week total + empty-day warning);
    POST = submit. Empty days warn, never block."""
    monday = _parse_week(request)
    if request.method == "POST":
        try:
            services.submit_week(
                request.employee, monday, actor_user=request.user
            )
            messages.success(
                request, _("Week submitted for approval.")
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        return redirect(f"{reverse('timesheet')}?week={monday}")
    context = _timesheet_context(request, monday)
    context["empty_days"] = services.empty_days(request.employee, monday)
    return render(request, "tracking/submit_confirm.html", context)


@employee_required
@require_POST
def timesheet_withdraw(request):
    monday = _parse_week(request)
    try:
        services.withdraw_week(
            request.employee, monday, actor_user=request.user
        )
        messages.success(request, _("Submission withdrawn."))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(f"{reverse('timesheet')}?week={monday}")


# ---------------------------------------------------------------- approvals

def _approvals_actor(request):
    """(employee, is_managerish) — superuser w/o profile is admin."""
    profile = get_profile(request.user)
    employee = profile.employee if profile else None
    managerish = bool(
        is_admin(request.user)
        or (profile and profile.role in (
            UserProfile.Role.ADMIN, UserProfile.Role.MANAGER))
        or (employee and employee.direct_reports.exists())
    )
    return employee, managerish


@login_required
def approvals(request):
    employee, managerish = _approvals_actor(request)
    if not managerish:
        raise PermissionDenied
    workspace = WorkspaceSettings.get_solo()
    pending = list(
        services.decidable_submissions(employee, request.user)
        .order_by("week_start", "employee__name")
    )
    if not workspace.approval_enabled and not pending:
        # Approval off and nothing left to decide: no queue.
        messages.info(request, _("Weekly approval is disabled."))
        return redirect("dashboard")
    for row in pending:
        start, end = services.week_range(row.week_start)
        row.week_total_seconds = services.total_seconds(
            row.employee, start, end
        )
    decided = list(
        services.visible_submissions(employee, request.user)
        .filter(status__in=[
            WeeklySubmission.Status.APPROVED,
            WeeklySubmission.Status.REJECTED,
        ])
        .order_by("-decided_at")[:20]
    )
    return render(request, "tracking/approvals.html", {
        "pending": pending,
        "decided": decided,
        "approval_enabled": workspace.approval_enabled,
        "user_is_admin_actor": is_admin(request.user),
    })


@login_required
def approval_detail(request, pk):
    employee, managerish = _approvals_actor(request)
    if not managerish:
        raise PermissionDenied
    submission = get_object_or_404(
        WeeklySubmission.objects.select_related(
            "employee", "employee__manager", "decided_by"
        ),
        pk=pk,
    )
    in_scope = services.visible_submissions(
        employee, request.user
    ).filter(pk=pk).exists()
    if not in_scope and not services.can_decide(
        employee, request.user, submission
    ):
        raise PermissionDenied
    monday = submission.week_start
    start, end = services.week_range(monday)
    entries = list(
        services.own_entries_overlapping(submission.employee, start, end)
    )
    for entry in entries:
        entry.locked = entry.is_locked()
    context = _week_context(monday)
    context.update({
        "submission": submission,
        "rows": services.timesheet_rows(submission.employee, monday),
        "daily_totals": services.daily_totals(
            submission.employee, monday
        ),
        "week_total_seconds": services.total_seconds(
            submission.employee, start, end
        ),
        "entries": entries,
        "can_decide": (
            submission.status == WeeklySubmission.Status.SUBMITTED
            and services.can_decide(employee, request.user, submission)
        ),
        "user_is_admin_actor": is_admin(request.user),
    })
    return render(request, "tracking/approval_detail.html", context)


@login_required
@require_POST
def approval_decide(request, pk):
    employee, managerish = _approvals_actor(request)
    if not managerish:
        raise PermissionDenied
    submission = get_object_or_404(WeeklySubmission, pk=pk)
    approve = request.POST.get("decision") == "approve"
    try:
        services.decide_submission(
            employee, submission, approve,
            note=request.POST.get("note", ""),
            actor_user=request.user,
        )
        messages.success(
            request,
            _("Week approved.") if approve else _("Week rejected."),
        )
        return redirect("approvals")
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("approval_detail", pk=pk)


@login_required
@require_POST
def approval_unlock(request, pk):
    employee, _managerish = _approvals_actor(request)
    submission = get_object_or_404(WeeklySubmission, pk=pk)
    try:
        services.unlock_submission(
            employee, submission,
            note=request.POST.get("note", ""),
            actor_user=request.user,
        )
        messages.success(request, _("Week unlocked."))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("approvals")


@login_required
@require_POST
def approvals_bulk_close(request):
    employee, _managerish = _approvals_actor(request)
    try:
        count = services.bulk_close_submissions(
            employee, actor_user=request.user
        )
        messages.success(
            request,
            _("%(count)s pending submission(s) closed.") % {"count": count},
        )
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect("approvals")


# ------------------------------------------------------- team + reports

from django.core.paginator import Paginator  # noqa: E402

from . import reports as report_lib  # noqa: E402


@employee_required
def team(request):
    if not report_lib.is_managerish(request.user, request.employee):
        raise PermissionDenied
    employees = report_lib.team_employees(request.user, request.employee)
    filters = report_lib.parse_filters(request, employees)
    context = report_lib.team_context(request, request.employee, filters)
    # Skill finder: who in scope has skill X at score >= N.
    from team.models import EmployeeSkill, Skill

    skill_id = request.GET.get("skill") or ""
    min_score = request.GET.get("min_score") or ""
    skill_results = None
    if skill_id.isdigit():
        qs = EmployeeSkill.objects.filter(
            skill_id=int(skill_id),
            employee__in=employees,
            skill__active=True,
        ).select_related("employee", "skill")
        if min_score.isdigit():
            qs = qs.filter(score__gte=int(min_score))
        skill_results = list(qs.order_by("-score", "employee__name"))
    context.update({
        "skills": Skill.objects.filter(active=True)
        .select_related("category"),
        "skill_id": int(skill_id) if skill_id.isdigit() else None,
        "min_score": int(min_score) if min_score.isdigit() else None,
        "skill_results": skill_results,
        "filters": filters,
        "show_amounts": report_lib.show_amounts(
            request.user, request.employee
        ),
    })
    return render(request, "tracking/team.html", context)


def _report_params(request):
    report_type = request.GET.get("type") or "summary"
    if report_type not in ("summary", "detailed", "weekly"):
        report_type = "summary"
    group = request.GET.get("group") or "project"
    if group not in ("project", "task", "member"):
        group = "project"
    return report_type, group


@employee_required
def reports(request):
    employees = report_lib.report_employees(request.user, request.employee)
    filters = report_lib.parse_filters(request, employees)
    report_type, group = _report_params(request)
    entries = report_lib.filtered_entries(filters)
    context = {
        "filters": filters,
        "report_type": report_type,
        "group": group,
        "show_amounts": report_lib.show_amounts(
            request.user, request.employee
        ),
        "total_seconds": sum(e.range_seconds for e in entries),
        "entry_count": len(entries),
    }
    if report_type == "summary":
        rows, _total = report_lib.summary_rows(entries, group)
        context["summary_rows"] = rows
    elif report_type == "weekly":
        context["weekly_rows"] = report_lib.weekly_rows(entries, filters)
    else:
        paginator = Paginator(entries, 50)
        context["page"] = paginator.get_page(request.GET.get("page"))
    return render(request, "tracking/reports.html", context)


@employee_required
def reports_export(request):
    employees = report_lib.report_employees(request.user, request.employee)
    filters = report_lib.parse_filters(request, employees)
    report_type, group = _report_params(request)
    fmt = request.GET.get("format") or "csv"
    if fmt not in ("csv", "xlsx"):
        fmt = "csv"
    entries = report_lib.filtered_entries(filters)
    return report_lib.export_response(
        report_type, group, entries, filters,
        report_lib.show_amounts(request.user, request.employee), fmt,
    )
