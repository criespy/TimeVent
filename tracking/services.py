"""Tracking business logic. Views stay thin; everything that can
break a rule (overlap, assigned-only, one running timer) lives here
inside transactions.

Rules (proposal §3.3, Slice 2 decisions documented in README):
- One running timer per employee (DB constraint + switch-on-start).
- Entries of one employee never overlap; the error names the conflict.
- Only assigned, active projects/tasks can be tracked (admins: any
  active project, per Project.objects.visible_to).
- Manual entries may not end in the future (5-minute clock-skew
  tolerance) and may not exceed 24 hours.
"""

from datetime import datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from projects.models import Project, Task

from .models import TimeEntry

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
    """Seconds -> 'H:MM' (proposal: display hh:mm, no rounding of data)."""
    total_minutes = int(seconds) // 60
    return f"{total_minutes // 60}:{total_minutes % 60:02d}"


# -------------------------------------------------------------- validation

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
        if task.status != Task.Status.ACTIVE:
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


def _require_editable(entry, employee):
    if entry.employee_id != employee.pk:
        raise ValidationError(_("You can only change your own entries."))
    if entry.is_locked():
        raise ValidationError(_("This entry is locked."))


# ------------------------------------------------------------------- timer

@transaction.atomic
def start_timer(employee, project, task=None, description="",
                tags=(), billable=None, now=None):
    """Start a timer, atomically stopping any running one (switch)."""
    now = now or timezone.now()
    _validate_project_task(employee, project, task)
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


@transaction.atomic
def continue_entry(employee, entry, now=None):
    """Restart a past own entry as a new running entry."""
    if entry.employee_id != employee.pk:
        raise ValidationError(_("You can only continue your own entries."))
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
                        billable=None, now=None):
    _validate_project_task(employee, project, task)
    _validate_manual_times(started_at, ended_at, now=now)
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
    return entry


@transaction.atomic
def update_entry(employee, entry, project, started_at, ended_at,
                 task=None, description="", tags=(), billable=None,
                 now=None):
    """Edit an own entry. Running entries keep ended_at=None when the
    caller passes ended_at=None (editing description/project of the
    live timer); overlap is then checked open-ended."""
    _require_editable(entry, employee)
    _validate_project_task(employee, project, task)
    if ended_at is not None:
        if entry.source == TimeEntry.Source.MANUAL:
            _validate_manual_times(started_at, ended_at, now=now)
        else:
            if ended_at <= started_at:
                raise ValidationError(_("End must be after start."))
            if ended_at > (now or timezone.now()) + FUTURE_TOLERANCE:
                raise ValidationError(_("Entries cannot end in the future."))
    _check_overlap(employee, started_at, ended_at, exclude_pk=entry.pk)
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
    return entry


@transaction.atomic
def delete_entry(employee, entry):
    _require_editable(entry, employee)
    entry.delete()
