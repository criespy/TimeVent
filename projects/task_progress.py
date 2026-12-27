"""Bulk actual-hours enrichment + complete/reopen permissions.

List pages (console tasks, team, reports, dashboard cards) call
``enrich_tasks`` once so derived status / schedule badges render
without per-task queries.
"""

from collections import defaultdict

from django.utils import timezone

from core.permissions import is_admin


def enrich_tasks(tasks, now=None):
    """Attach _actual_seconds/_has_entries/_has_assignees to each task
    in ``tasks`` (any iterable of Task). Returns the list."""
    tasks = list(tasks)
    if not tasks:
        return tasks
    now = now or timezone.now()
    ids = [t.pk for t in tasks]

    # Deferred import: tracking imports projects.models.
    from tracking.models import TimeEntry

    seconds = defaultdict(float)
    has_entries = set()
    last_activity = {}
    for task_id, started, ended in TimeEntry.objects.filter(
        task_id__in=ids
    ).values_list("task_id", "started_at", "ended_at"):
        has_entries.add(task_id)
        seconds[task_id] += max(
            ((ended or now) - started).total_seconds(), 0
        )
        activity = ended or now
        if task_id not in last_activity or activity > last_activity[task_id]:
            last_activity[task_id] = activity

    from .models import Project, TaskAssignee

    kinds = dict(
        Project.objects.filter(
            pk__in={t.project_id for t in tasks}
        ).values_list("pk", "kind")
    )

    has_assignees = set(
        TaskAssignee.objects.filter(task_id__in=ids)
        .values_list("task_id", flat=True)
        .distinct()
    )
    for task in tasks:
        task._actual_seconds = seconds.get(task.pk, 0.0)
        task._has_entries = task.pk in has_entries
        task._has_assignees = task.pk in has_assignees
        task._last_activity = last_activity.get(task.pk)
        task._project_kind = kinds.get(task.project_id)
    return tasks


def _assignee_ids(task):
    # Use the prefetch cache when present.
    if "assignees" in getattr(task, "_prefetched_objects_cache", {}):
        return [e.pk for e in task.assignees.all()]
    return list(task.assignees.values_list("pk", flat=True))


def _is_manager_of_assignee(task, employee):
    if employee is None:
        return False
    # Use the prefetch cache when present (accordion renders every
    # project's tasks; a query per task would be an N+1 blowup).
    if "assignees" in getattr(task, "_prefetched_objects_cache", {}):
        return any(
            e.manager_id == employee.pk for e in task.assignees.all()
        )
    return task.assignees.filter(manager=employee).exists()


def can_complete(task, user, employee):
    """Assignees, their direct manager, or an admin may mark complete.
    Operational categories never complete."""
    if task.is_operational or task.is_complete:
        return False
    if is_admin(user):
        return True
    if employee is None:
        return False
    if employee.pk in _assignee_ids(task):
        return True
    return _is_manager_of_assignee(task, employee)


def can_reopen(task, user, employee):
    """Only the assignees' direct manager or an admin may reopen.
    Operational categories never complete, so never reopen."""
    if task.is_operational or not task.is_complete:
        return False
    if is_admin(user):
        return True
    return _is_manager_of_assignee(task, employee)
