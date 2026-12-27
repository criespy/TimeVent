"""Project browse visibility + aggregates (project view).

Visibility for the non-console /projects/ pages: admin = all,
manager = own + direct reports' projects, member = own assigned
projects only (decision D3, widened for managers so they can monitor
their team's projects without being members themselves).
"""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from core.models import UserProfile
from core.permissions import get_profile, is_admin

from . import task_progress
from .models import Project, Task


def actor_flags(user):
    """(profile, employee, is_admin_actor, is_managerish).

    Managerish mirrors tracking.reports.is_managerish: admin role,
    manager role, or anyone with direct reports."""
    profile = get_profile(user)
    employee = profile.employee if profile else None
    admin = is_admin(user)
    managerish = bool(
        admin
        or (profile and profile.role in (
            UserProfile.Role.ADMIN, UserProfile.Role.MANAGER))
        or (employee and employee.direct_reports.exists())
    )
    return profile, employee, admin, managerish


def visible_projects(user):
    """Projects the viewer may open on /projects/ (any status;
    callers chain .active() for the list)."""
    _profile, employee, admin, managerish = actor_flags(user)
    qs = Project.objects.select_related("client").prefetch_related(
        "members"
    )
    if admin:
        return qs
    if employee is None:
        return qs.none()
    if managerish:
        return qs.filter(
            Q(members=employee) | Q(members__manager=employee)
        ).distinct()
    return qs.filter(members=employee).distinct()


def project_seconds(project_ids, now=None):
    """All-time logged seconds per project id (running counts to now)."""
    from tracking.models import TimeEntry

    now = now or timezone.now()
    seconds = defaultdict(float)
    for project_id, started, ended in TimeEntry.objects.filter(
        project_id__in=project_ids
    ).values_list("project_id", "started_at", "ended_at"):
        seconds[project_id] += max(
            ((ended or now) - started).total_seconds(), 0
        )
    return seconds


def _percent(project, seconds):
    if not project.estimated_hours:
        return None
    return round(
        float(Decimal(str(seconds)) / Decimal(3600)
              / project.estimated_hours * 100), 1
    )


def tasks_percent(counts):
    """Completed share of tasks, 1 decimal like the hours percent.
    0.0 when there are no tasks (never None: the line always shows)."""
    total = sum(counts.values())
    if not total:
        return 0.0
    return round(
        counts.get(Task.DerivedStatus.COMPLETE, 0) / total * 100, 1
    )


def summarize_tasks(tasks):
    """Status/schedule counts over already-enriched tasks."""
    counts = {status: 0 for status in Task.DerivedStatus.values}
    overdue = overrun = 0
    for task in tasks:
        counts[task.derived_status] += 1
        if Task.ScheduleStatus.OVERDUE in task.schedule_statuses:
            overdue += 1
        if Task.ScheduleStatus.OVERRUN in task.schedule_statuses:
            overrun += 1
    return counts, overdue, overrun


def summarize_projects(projects):
    """One summary dict per project (dashboard-card shape): member
    count, task counts by derived status, overdue/overrun counts,
    logged seconds vs estimate. Archived tasks are excluded,
    matching the manager dashboard cards."""
    projects = list(projects)
    if not projects:
        return []
    project_ids = [p.pk for p in projects]
    tasks = task_progress.enrich_tasks(
        Task.objects.filter(project_id__in=project_ids, archived=False)
        .prefetch_related("assignees")
    )
    tasks_by_project = defaultdict(list)
    for task in tasks:
        tasks_by_project[task.project_id].append(task)
    seconds = project_seconds(project_ids)
    summaries = []
    for project in projects:
        counts, overdue, overrun = summarize_tasks(
            tasks_by_project.get(project.pk, [])
        )
        logged = seconds.get(project.pk, 0)
        percent = _percent(project, logged)
        summaries.append({
            "project": project,
            "member_count": len(list(project.members.all())),
            "task_count": sum(counts.values()),
            "tasks_complete": counts[Task.DerivedStatus.COMPLETE],
            "tasks_percent": tasks_percent(counts),
            "counts": counts,
            "overdue": overdue,
            "overrun": overrun,
            "seconds": logged,
            "percent": percent,
            "bar_percent": min(percent, 100)
            if percent is not None else None,
        })
    return summaries
