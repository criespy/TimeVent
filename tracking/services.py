"""Tracking business logic. Views stay thin; everything that can
break a rule (overlap, assigned-only, one running timer) lives here
inside transactions.

Rules (proposal §3.3, Slice 2 decisions documented in README):
- One running timer per employee (DB constraint + switch-on-start).
- Entries of one employee never overlap; the error names the conflict.
- Only assigned, active projects/tasks can be tracked (admins: any
  active project, per Project.objects.visible_to).
- Description, project, and task are all required to start a timer
  (switch and continue included) and for manual create/edit.
- Manual entries may not end in the future (5-minute clock-skew
  tolerance) and may not exceed 24 hours.
"""

from datetime import datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from core import audit
from core.models import UserProfile, WorkspaceSettings
from core.permissions import is_admin as user_is_admin
from projects.models import Project, Task

from .models import TimeEntry, WeeklySubmission, interval_is_locked

FUTURE_TOLERANCE = timedelta(minutes=5)
MAX_MANUAL_DURATION = timedelta(hours=24)


# ---------------------------------------------------------------- helpers

def week_start(day):
    """Monday of the week containing ``day`` (a date)."""
    return day - timedelta(days=day.weekday())


def day_range(day):
    """(start, end) aware datetimes covering local date ``day``."""
    tz = timezone.get_current_timezone()
    start = datetime.combine(day, time.min, tzinfo=tz)
    return start, start + timedelta(days=1)


def week_range(monday):
    start, _ = day_range(monday)
    return start, start + timedelta(days=7)


def overlap_seconds(entry, range_start, range_end, now=None):
    """Seconds of ``entry`` inside [range_start, range_end).

    This is what splits midnight/week-crossing entries across days.
    Running entries count up to ``now``.
    """
    end = entry.ended_at or now or timezone.now()
    start = max(entry.started_at, range_start)
    stop = min(end, range_end)
    return max((stop - start).total_seconds(), 0)


def own_entries_overlapping(employee, range_start, range_end):
    """Entries overlapping a range, with related objects for display."""
    from django.db.models import Q

    return (
        TimeEntry.objects.filter(employee=employee, started_at__lt=range_end)
        .filter(Q(ended_at__isnull=True) | Q(ended_at__gt=range_start))
        .select_related("project", "task")
        .prefetch_related("tags")
        .order_by("started_at")
    )


def daily_totals(employee, monday, now=None):
    """List of 7 total-seconds values, Monday..Sunday of that week."""
    now = now or timezone.now()
    range_start, range_end = week_range(monday)
    entries = own_entries_overlapping(employee, range_start, range_end)
    totals = []
    for offset in range(7):
        day_start, day_end = day_range(monday + timedelta(days=offset))
        totals.append(
            sum(overlap_seconds(e, day_start, day_end, now) for e in entries)
        )
    return totals


def total_seconds(employee, range_start, range_end, now=None):
    now = now or timezone.now()
    entries = own_entries_overlapping(employee, range_start, range_end)
    return sum(
        overlap_seconds(e, range_start, range_end, now) for e in entries
    )


def running_entry(employee):
    if employee is None:
        return None
    return (
        TimeEntry.objects.filter(employee=employee, ended_at__isnull=True)
        .select_related("project", "task")
        .prefetch_related("tags")
        .first()
    )


def format_duration(seconds):
    """Seconds -> 'HH:MM' (zero-padded, e.g. 00:03; no rounding)."""
    total_minutes = int(seconds) // 60
    return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"


# -------------------------------------------------------------- validation

def _require_task_description(project, task, description):
    """Every entry needs a task and a description (Aries, 2026-12-28:
    no timer start without description, project, and task; manual
    entries follow the same rule). Old rows may lack them and stay
    viewable, but creating/editing/continuing requires both."""
    if project is None:
        raise ValidationError(_("Choose a project."))
    if task is None:
        raise ValidationError(_("Choose a task."))
    if not (description or "").strip():
        raise ValidationError(_("Description is required."))


def _validate_project_task(employee, project, task):
    if project is None:
        raise ValidationError(_("Choose a project."))
    if project.status != Project.Status.ACTIVE:
        raise ValidationError(
            _('Project "%(project)s" is archived and cannot be tracked.')
            % {"project": project.name}
        )
    if not Project.objects.visible_to(employee).filter(pk=project.pk).exists():
        raise ValidationError(
            _('You are not assigned to project "%(project)s".')
            % {"project": project.name}
        )
    if task is not None:
        if task.project_id != project.pk:
            raise ValidationError(
                _("That task does not belong to the chosen project.")
            )
        if task.archived or task.is_complete:
            raise ValidationError(
                _('Task "%(task)s" is not active.') % {"task": task.name}
            )
        if not Task.objects.visible_to(employee).filter(pk=task.pk).exists():
            raise ValidationError(
                _('You are not assigned to task "%(task)s".')
                % {"task": task.name}
            )


def _conflict_message(entry):
    start = date_format(timezone.localtime(entry.started_at), "Y-m-d H:i")
    if entry.ended_at:
        end = date_format(timezone.localtime(entry.ended_at), "H:i")
    else:
        end = _("running")
    return _(
        'Overlaps with "%(project)s" (%(start)s – %(end)s).'
    ) % {"project": entry.project.name, "start": start, "end": end}


def _check_overlap(employee, started_at, ended_at, exclude_pk=None):
    """Raise ValidationError naming the first conflicting entry.

    ``ended_at=None`` means an open-ended (running) interval.
    """
    from django.db.models import Q

    qs = TimeEntry.objects.filter(employee=employee).select_related("project")
    if ended_at is not None:
        qs = qs.filter(started_at__lt=ended_at)
    qs = qs.filter(Q(ended_at__isnull=True) | Q(ended_at__gt=started_at))
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    conflict = qs.order_by("started_at").first()
    if conflict is not None:
        raise ValidationError(_conflict_message(conflict))


def _validate_manual_times(started_at, ended_at, now=None):
    now = now or timezone.now()
    if ended_at <= started_at:
        raise ValidationError(_("End must be after start."))
    if ended_at - started_at > MAX_MANUAL_DURATION:
        raise ValidationError(
            _("A manual entry cannot be longer than 24 hours.")
        )
    if ended_at > now + FUTURE_TOLERANCE:
        raise ValidationError(_("Entries cannot end in the future."))


def _actor_is_admin(employee, actor_user):
    if actor_user is not None:
        return user_is_admin(actor_user)
    profile = getattr(employee, "profile", None) if employee else None
    return bool(profile and profile.role == UserProfile.Role.ADMIN)


def _require_editable(entry, employee, actor_user=None):
    """Owner unless locked; admin may edit any entry incl. locked.
    Returns True when this is an admin touching a locked/other entry
    (caller audits it)."""
    admin = _actor_is_admin(employee, actor_user)
    if entry.employee_id != employee.pk and not admin:
        raise ValidationError(_("You can only change your own entries."))
    if entry.is_locked() and not admin:
        raise ValidationError(
            _("This entry is locked because its week was submitted "
              "or approved.")
        )
    return admin and (
        entry.is_locked() or entry.employee_id != employee.pk
    )


def _require_interval_open(employee, started_at, ended_at,
                           actor_user=None, actor_employee=None):
    if interval_is_locked(employee.pk, started_at, ended_at):
        if not _actor_is_admin(actor_employee or employee, actor_user):
            raise ValidationError(
                _("That time falls in a locked week (submitted, "
                  "approved, or before approval took effect).")
            )
        return True
    return False


# ------------------------------------------------------------------- timer

@transaction.atomic
def start_timer(employee, project, task=None, description="",
                tags=(), billable=None, now=None):
    """Start a timer, atomically stopping any running one (switch)."""
    now = now or timezone.now()
    _require_task_description(project, task, description)
    _validate_project_task(employee, project, task)
    # Refuse before touching any running timer: starting (or
    # switching) inside a locked week is not allowed, and a timer
    # that started before the lock keeps running until stopped.
    _require_interval_open(employee, now, now + timedelta(seconds=1))
    current = (
        TimeEntry.objects.select_for_update()
        .filter(employee=employee, ended_at__isnull=True)
        .first()
    )
    if current is not None:
        # Switching within the same second: the old entry must end
        # after it started and no later than the new one starts.
        now = max(now, current.started_at + timedelta(seconds=1))
    # A future manual entry would collide with the new running timer.
    _check_overlap(employee, now, None,
                   exclude_pk=current.pk if current else None)
    if current is not None:
        current.ended_at = now
        current.save(update_fields=["ended_at", "updated_at"])
    entry = TimeEntry.objects.create(
        employee=employee,
        project=project,
        task=task,
        description=description.strip(),
        started_at=now,
        ended_at=None,
        billable=project.billable_default if billable is None else billable,
        rate_snapshot=project.hourly_rate,
        source=TimeEntry.Source.TIMER,
    )
    if tags:
        entry.tags.set(tags)
    return entry


@transaction.atomic
def stop_timer(employee, now=None):
    now = now or timezone.now()
    current = (
        TimeEntry.objects.select_for_update()
        .filter(employee=employee, ended_at__isnull=True)
        .first()
    )
    if current is None:
        raise ValidationError(_("No timer is running."))
    current.ended_at = max(now, current.started_at + timedelta(seconds=1))
    current.save(update_fields=["ended_at", "updated_at"])
    return current


def latest_continuable_entry(employee):
    """Most recently ended own entry that Continue can restart:
    has a description and a task, task not complete/archived,
    project not archived. None when there is nothing to resume."""
    candidates = (
        TimeEntry.objects.filter(
            employee=employee,
            ended_at__isnull=False,
            task__isnull=False,
            task__archived=False,
            task__completed_at__isnull=True,
        )
        .exclude(project__status=Project.Status.ARCHIVED)
        .select_related("project", "task")
        .order_by("-ended_at", "-started_at")[:5]
    )
    for entry in candidates:
        if (entry.description or "").strip():
            return entry
    return None


@transaction.atomic
def continue_entry(employee, entry, now=None):
    """Restart a past own entry as a new running entry."""
    if entry.employee_id != employee.pk:
        raise ValidationError(_("You can only continue your own entries."))
    if not (entry.description or "").strip() and entry.task_id is None:
        raise ValidationError(
            _("Cannot continue: this entry has no description and no "
              "task. Edit the entry first, then continue it.")
        )
    if not (entry.description or "").strip():
        raise ValidationError(
            _("Cannot continue: this entry has no description. "
              "Edit the entry first, then continue it.")
        )
    if entry.task_id is None:
        raise ValidationError(
            _("Cannot continue: this entry has no task. "
              "Edit the entry first, then continue it.")
        )
    return start_timer(
        employee,
        entry.project,
        task=entry.task,
        description=entry.description,
        tags=list(entry.tags.all()),
        billable=entry.billable,
        now=now,
    )


# ------------------------------------------------------------------ manual

@transaction.atomic
def create_manual_entry(employee, project, started_at, ended_at,
                        task=None, description="", tags=(),
                        billable=None, now=None, actor_user=None):
    _require_task_description(project, task, description)
    _validate_project_task(employee, project, task)
    _validate_manual_times(started_at, ended_at, now=now)
    admin_locked = _require_interval_open(
        employee, started_at, ended_at, actor_user
    )
    _check_overlap(employee, started_at, ended_at)
    entry = TimeEntry.objects.create(
        employee=employee,
        project=project,
        task=task,
        description=description.strip(),
        started_at=started_at,
        ended_at=ended_at,
        billable=project.billable_default if billable is None else billable,
        rate_snapshot=project.hourly_rate,
        source=TimeEntry.Source.MANUAL,
    )
    if tags:
        entry.tags.set(tags)
    if admin_locked:
        audit.record(actor_user, "entry.create_locked", entry,
                     actor_employee=employee)
    return entry


@transaction.atomic
def update_entry(employee, entry, project, started_at, ended_at,
                 task=None, description="", tags=(), billable=None,
                 now=None, actor_user=None):
    """Edit an entry (own, or any entry for an admin — including
    locked ones, audited). ``employee`` is the actor; the entry's
    owner governs overlap/assignment checks. Running entries keep
    ended_at=None when the caller passes ended_at=None."""
    admin_touch = _require_editable(entry, employee, actor_user)
    _require_task_description(project, task, description)
    owner = entry.employee
    # Admins see every active project; owners only assigned ones.
    _validate_project_task(
        employee if _actor_is_admin(employee, actor_user) else owner,
        project, task,
    )
    # Moving an entry into a locked week is refused for non-admins
    # even if the entry itself was open.
    if _require_interval_open(
        owner, started_at, ended_at or (now or timezone.now()),
        actor_user, actor_employee=employee,
    ):
        admin_touch = True
    if ended_at is not None:
        if entry.source == TimeEntry.Source.MANUAL:
            _validate_manual_times(started_at, ended_at, now=now)
        else:
            if ended_at <= started_at:
                raise ValidationError(_("End must be after start."))
            if ended_at > (now or timezone.now()) + FUTURE_TOLERANCE:
                raise ValidationError(_("Entries cannot end in the future."))
    _check_overlap(owner, started_at, ended_at, exclude_pk=entry.pk)
    if entry.project_id != project.pk:
        # Moving an entry to another project re-snapshots the rate;
        # plain edits keep the original snapshot.
        entry.rate_snapshot = project.hourly_rate
    entry.project = project
    entry.task = task
    entry.description = description.strip()
    entry.started_at = started_at
    entry.ended_at = ended_at
    entry.billable = (
        project.billable_default if billable is None else billable
    )
    entry.save()
    entry.tags.set(tags or [])
    if admin_touch:
        audit.record(actor_user, "entry.update_locked", entry,
                     actor_employee=employee)
    return entry


@transaction.atomic
def delete_entry(employee, entry, actor_user=None):
    admin_touch = _require_editable(entry, employee, actor_user)
    if admin_touch:
        audit.record(actor_user, "entry.delete_locked", entry,
                     actor_employee=employee)
    entry.delete()


# ---------------------------------------------------------------- approval

def submission_for(employee, monday):
    if employee is None:
        return None
    return WeeklySubmission.objects.filter(
        employee=employee, week_start=monday
    ).first()


def week_status(employee, monday):
    """Submission status; no row means DRAFT."""
    row = submission_for(employee, monday)
    return row.status if row else WeeklySubmission.Status.DRAFT


def approval_applies(monday, workspace=None):
    """Approval is on and ``monday`` is not grandfathered history."""
    workspace = workspace or WorkspaceSettings.get_solo()
    if not workspace.approval_enabled:
        return False
    if workspace.approval_effective_from:
        return monday >= workspace.approval_effective_from
    return True


def week_is_grandfathered(monday, workspace=None):
    """Read-only history week (see interval_is_locked cutoff rule)."""
    workspace = workspace or WorkspaceSettings.get_solo()
    if not (workspace.approval_enabled
            and workspace.approval_effective_from):
        return False
    cutoff = min(
        workspace.approval_effective_from,
        week_start(timezone.localdate()),
    )
    return monday < cutoff


def timesheet_rows(employee, monday, include_previous=False, now=None):
    """Grid rows for a week; optionally union last week's
    project/task rows (structure only, zero cells) — copy-last-week."""
    now = now or timezone.now()
    rows = {}

    def ensure(entry):
        key = (entry.project_id, entry.task_id)
        return rows.setdefault(key, {
            "project": entry.project,
            "task": entry.task,
            "cells": [0] * 7,
            "total_seconds": 0,
        })

    range_start, range_end = week_range(monday)
    for entry in own_entries_overlapping(employee, range_start, range_end):
        row = ensure(entry)
        for offset in range(7):
            day_start, day_end = day_range(monday + timedelta(days=offset))
            seconds = overlap_seconds(entry, day_start, day_end, now)
            row["cells"][offset] += seconds
            row["total_seconds"] += seconds
    if include_previous:
        prev_start, prev_end = week_range(monday - timedelta(days=7))
        for entry in own_entries_overlapping(employee, prev_start, prev_end):
            ensure(entry)
    return sorted(
        rows.values(),
        key=lambda r: (r["project"].name,
                       r["task"].name if r["task"] else ""),
    )


def empty_days(employee, monday, now=None):
    totals = daily_totals(employee, monday, now=now)
    return [
        monday + timedelta(days=i)
        for i, total in enumerate(totals) if not total
    ]


@transaction.atomic
def submit_week(employee, monday, actor_user=None, now=None):
    """Submit (or resubmit after rejection) a week for approval.

    Decisions: current week may be submitted (entries lock at once);
    future and empty weeks are blocked; empty *days* only warn.
    """
    now = now or timezone.now()
    monday = week_start(monday)
    workspace = WorkspaceSettings.get_solo()
    if not workspace.approval_enabled:
        raise ValidationError(_("Weekly approval is disabled."))
    if not approval_applies(monday, workspace):
        raise ValidationError(
            _("This week is before approval took effect and cannot "
              "be submitted.")
        )
    if monday > week_start(timezone.localdate()):
        raise ValidationError(_("A future week cannot be submitted."))
    row, _created = WeeklySubmission.objects.select_for_update(
    ).get_or_create(employee=employee, week_start=monday)
    if row.status in (WeeklySubmission.Status.SUBMITTED,
                      WeeklySubmission.Status.APPROVED):
        raise ValidationError(
            _("This week has already been submitted.")
        )
    range_start, range_end = week_range(monday)
    if total_seconds(employee, range_start, range_end, now=now) <= 0:
        raise ValidationError(
            _("This week has no entries, so there is nothing to submit.")
        )
    row.status = WeeklySubmission.Status.SUBMITTED
    row.submitted_at = now
    row.decided_by = None
    row.decided_at = None
    row.note = ""
    row.save()
    audit.record(actor_user, "submission.submit", row,
                 actor_employee=employee)
    return row


@transaction.atomic
def withdraw_week(employee, monday, actor_user=None):
    """Member pulls a SUBMITTED week back to DRAFT before a decision."""
    monday = week_start(monday)
    row = WeeklySubmission.objects.select_for_update().filter(
        employee=employee, week_start=monday
    ).first()
    if row is None or row.status != WeeklySubmission.Status.SUBMITTED:
        raise ValidationError(
            _("Only a submitted week can be withdrawn.")
        )
    row.status = WeeklySubmission.Status.DRAFT
    row.submitted_at = None
    row.save()
    audit.record(actor_user, "submission.withdraw", row,
                 actor_employee=employee)
    return row


def can_decide(actor_employee, actor_user, submission):
    """Direct manager decides; no manager (or self) -> admin pool.
    Nobody approves their own week, except an admin with no manager
    (audited like every decision)."""
    admin = _actor_is_admin(actor_employee, actor_user)
    if actor_employee is not None and \
            submission.employee_id == actor_employee.pk:
        return bool(admin and submission.employee.manager_id is None)
    if admin:
        return True
    return bool(
        actor_employee is not None
        and submission.employee.manager_id == actor_employee.pk
    )


def decidable_submissions(actor_employee, actor_user=None):
    """SUBMITTED weeks this actor may decide (queue contents)."""
    from django.db.models import Q

    qs = WeeklySubmission.objects.filter(
        status=WeeklySubmission.Status.SUBMITTED
    ).select_related("employee", "employee__manager")
    if _actor_is_admin(actor_employee, actor_user):
        if actor_employee is not None:
            # Own week only when there is no manager above them.
            qs = qs.filter(
                Q(employee__manager__isnull=True)
                | ~Q(employee=actor_employee)
            )
        return qs
    if actor_employee is None:
        return qs.none()
    return qs.filter(employee__manager=actor_employee).exclude(
        employee=actor_employee
    )


def visible_submissions(actor_employee, actor_user=None):
    """Submissions in the actor's scope (queue + recently decided)."""
    from django.db.models import Q

    qs = WeeklySubmission.objects.select_related(
        "employee", "employee__manager", "decided_by"
    )
    if _actor_is_admin(actor_employee, actor_user):
        return qs
    if actor_employee is None:
        return qs.none()
    return qs.filter(employee__manager=actor_employee).exclude(
        employee=actor_employee
    )


@transaction.atomic
def decide_submission(actor_employee, submission, approve, note="",
                      actor_user=None, now=None):
    now = now or timezone.now()
    row = WeeklySubmission.objects.select_for_update().select_related(
        "employee"
    ).get(pk=submission.pk)
    if row.status != WeeklySubmission.Status.SUBMITTED:
        raise ValidationError(
            _("This week has already been decided.")
        )
    if not can_decide(actor_employee, actor_user, row):
        raise ValidationError(
            _("You cannot decide this submission.")
        )
    note = (note or "").strip()
    if not approve and not note:
        raise ValidationError(
            _("A note is required when rejecting a week.")
        )
    row.status = (
        WeeklySubmission.Status.APPROVED if approve
        else WeeklySubmission.Status.REJECTED
    )
    row.decided_by = actor_employee
    row.decided_at = now
    row.note = note
    row.save()
    audit.record(
        actor_user,
        "submission.approve" if approve else "submission.reject",
        row, summary=note, actor_employee=actor_employee,
    )
    return row


@transaction.atomic
def unlock_submission(actor_employee, submission, note="",
                      actor_user=None):
    """Admin returns an APPROVED week to DRAFT (note required)."""
    if not _actor_is_admin(actor_employee, actor_user):
        raise ValidationError(
            _("Only an admin can unlock an approved week.")
        )
    note = (note or "").strip()
    if not note:
        raise ValidationError(
            _("A note is required when unlocking a week.")
        )
    row = WeeklySubmission.objects.select_for_update().get(
        pk=submission.pk
    )
    if row.status != WeeklySubmission.Status.APPROVED:
        raise ValidationError(_("Only an approved week can be unlocked."))
    row.status = WeeklySubmission.Status.DRAFT
    row.submitted_at = None
    row.decided_by = None
    row.decided_at = None
    row.note = note
    row.save()
    audit.record(actor_user, "submission.unlock", row, summary=note,
                 actor_employee=actor_employee)
    return row


@transaction.atomic
def bulk_close_submissions(actor_employee, actor_user=None, now=None):
    """Admin closes every pending submission as APPROVED — the
    approval-turned-off cleanup path (proposal §3.4)."""
    if not _actor_is_admin(actor_employee, actor_user):
        raise ValidationError(
            _("Only an admin can bulk-close submissions.")
        )
    now = now or timezone.now()
    rows = list(
        WeeklySubmission.objects.select_for_update().filter(
            status=WeeklySubmission.Status.SUBMITTED
        )
    )
    for row in rows:
        row.status = WeeklySubmission.Status.APPROVED
        row.decided_by = actor_employee
        row.decided_at = now
        row.note = "Closed by admin (approval disabled)"
        row.save()
        audit.record(actor_user, "submission.bulk_close", row,
                     summary=row.note, actor_employee=actor_employee)
    return len(rows)
