from django.contrib import messages
from django.http import HttpResponseBadRequest
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core import audit
from core.models import Employee, WorkspaceSettings
from core.permissions import admin_required, get_profile

from . import project_summary, task_progress

from .forms import (
    BulkAssignForm, ClientForm, InlineTaskForm, ProjectForm, TagForm,
    TaskForm,
)
from .models import Client, Project, Tag, Task, TaskAssignee


def _form_page(request, form, title, next_url=""):
    return render(request, "core/form_page.html",
                  {"form": form, "title": title, "next_url": next_url})


# ------------------------------------------------------------------ clients

@admin_required
def client_list(request):
    return render(request, "projects/client_list.html",
                  {"clients": Client.objects.all()})


@admin_required
def client_create(request):
    form = ClientForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        client = form.save()
        audit.record(request.user, "client.create", client)
        messages.success(request, _("Client created."))
        return redirect("console_client_list")
    return _form_page(request, form, _("Add client"))


@admin_required
def client_edit(request, pk):
    client = get_object_or_404(Client, pk=pk)
    form = ClientForm(request.POST or None, instance=client)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "client.update", client)
        messages.success(request, _("Client updated."))
        return redirect("console_client_list")
    return _form_page(request, form, _("Edit client"))


@admin_required
@require_POST
def client_toggle_active(request, pk):
    client = get_object_or_404(Client, pk=pk)
    client.active = not client.active
    client.save(update_fields=["active", "updated_at"])
    audit.record(request.user,
                 "client.reactivate" if client.active else "client.archive",
                 client)
    messages.success(request, _("Client reactivated.") if client.active
                     else _("Client archived."))
    return redirect("console_client_list")


# ----------------------------------------------------------------- projects

@admin_required
def project_list(request):
    projects = Project.objects.select_related("client").prefetch_related(
        "members", "tasks"
    )
    return render(request, "projects/project_list.html",
                  {"projects": projects,
                   "rates_enabled": WorkspaceSettings.get_solo().rates_enabled})


@admin_required
def project_create(request):
    rates = WorkspaceSettings.get_solo().rates_enabled
    form = ProjectForm(request.POST or None, rates_enabled=rates)
    if request.method == "POST" and form.is_valid():
        project = form.save()
        audit.record(request.user, "project.create", project)
        messages.success(request, _("Project created."))
        return redirect("console_project_list")
    return _form_page(request, form, _("Add project"))


@admin_required
def project_edit(request, pk):
    project = get_object_or_404(Project, pk=pk)
    rates = WorkspaceSettings.get_solo().rates_enabled
    form = ProjectForm(request.POST or None, instance=project,
                       rates_enabled=rates)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "project.update", project)
        messages.success(request, _("Project updated."))
        return redirect("console_project_list")
    return _form_page(request, form, _("Edit project"))


@admin_required
def project_members(request, pk):
    """Bulk assign: one checkbox list, saved as the full member set."""
    project = get_object_or_404(Project, pk=pk)
    if request.method == "POST":
        form = BulkAssignForm(request.POST)
        if form.is_valid():
            project.members.set(form.cleaned_data["members"])
            audit.record(request.user, "project.members", project,
                         f"{project.members.count()} member(s)")
            messages.success(request, _("Project members updated."))
            return redirect("console_project_list")
    else:
        form = BulkAssignForm(initial={
            "members": list(project.members.values_list("pk", flat=True))
        })
    return render(request, "projects/project_members.html",
                  {"form": form, "project": project})


@admin_required
@require_POST
def project_toggle_archive(request, pk):
    project = get_object_or_404(Project, pk=pk)
    project.status = (
        Project.Status.ACTIVE if project.is_archived
        else Project.Status.ARCHIVED
    )
    project.save(update_fields=["status", "updated_at"])
    audit.record(request.user,
                 "project.reactivate" if not project.is_archived
                 else "project.archive", project)
    messages.success(request, _("Project reactivated.")
                     if not project.is_archived else _("Project archived."))
    return redirect("console_project_list")


# ------------------------------------------------------- project view
# Non-console /projects/ pages for everyone (assigned-only; managers
# also see their direct reports' projects). The console above stays
# admin-only master data.

def _inline_assignees(employee, admin, project):
    """Who a manager/admin may assign inline: admin = any active
    employee; manager = self + direct reports + this project's
    members (same scoping as console task-create, narrowed to the
    one project)."""
    from django.db.models import Q

    if admin:
        return Employee.objects.filter(active=True)
    return Employee.objects.filter(
        Q(pk=employee.pk) | Q(manager=employee)
        | Q(projects=project),
        active=True,
    ).distinct()


def _inline_task_form(employee, admin, project, data=None):
    # Unique prefix per project: many forms share the accordion page.
    form = InlineTaskForm(data, prefix=f"p{project.pk}",
                          project=project)
    form.fields["assignees"].queryset = _inline_assignees(
        employee, admin, project
    )
    return form


COMPLETED_HIDE_DAYS = 30


def _hide_old_completed(tasks, show_completed):
    """Split tasks into (visible, hidden_count): completed more
    than COMPLETED_HIDE_DAYS ago hide from working lists unless
    show_completed. Counts/percentages use the full set."""
    if show_completed:
        return list(tasks), 0
    from datetime import timedelta

    cutoff = timezone.now() - timedelta(days=COMPLETED_HIDE_DAYS)
    visible, hidden = [], 0
    for task in tasks:
        if task.completed_at and task.completed_at < cutoff:
            hidden += 1
        else:
            visible.append(task)
    return visible, hidden


def _project_browse_list_response(request, open_pk=None,
                                  bound_forms=None):
    """Accordion list: one item per visible active project, tasks
    rendered inline. All projects' tasks come from one scoped query
    + one enrich pass (no per-project queries); rendering every
    task in the page is fine at internal scale."""
    from collections import defaultdict

    _profile, employee, admin, managerish = \
        project_summary.actor_flags(request.user)
    show_archived = request.GET.get("archived") == "1"
    show_completed = request.GET.get("completed") == "1"
    # Active projects by default; ?archived=1 lists archived ones
    # (with unarchive) instead of needing the console.
    projects_qs = project_summary.visible_projects(request.user)
    if show_archived:
        projects_qs = projects_qs.filter(
            status=Project.Status.ARCHIVED
        )
    else:
        projects_qs = projects_qs.active()
    projects = list(projects_qs)
    summaries = project_summary.summarize_projects(projects)

    # Task scoping matches the detail page: manager/admin every
    # non-archived task, member assigned-only visible tasks.
    project_ids = [p.pk for p in projects]
    if managerish:
        tasks_qs = Task.objects.filter(
            project_id__in=project_ids, archived=False
        )
    else:
        tasks_qs = Task.objects.visible_to(employee).filter(
            project_id__in=project_ids, archived=False
        )
    tasks = task_progress.enrich_tasks(
        tasks_qs.select_related("project").prefetch_related("assignees")
    )
    tasks_by_project = defaultdict(list)
    for task in tasks:
        task.can_complete = task_progress.can_complete(
            task, request.user, employee
        )
        task.can_reopen = task_progress.can_reopen(
            task, request.user, employee
        )
        tasks_by_project[task.project_id].append(task)

    if open_pk not in project_ids:
        # Default: first project expanded.
        open_pk = project_ids[0] if project_ids else None
    bound_forms = bound_forms or {}
    for row in summaries:
        project = row["project"]
        row_tasks = tasks_by_project.get(project.pk, [])
        visible_tasks, hidden = _hide_old_completed(
            row_tasks, show_completed
        )
        row["tasks"] = visible_tasks
        row["hidden_completed"] = hidden
        # Header counts follow the displayed (scoped) task set,
        # like the detail page; logged hours stay whole-project.
        counts, overdue, overrun = project_summary.summarize_tasks(
            row_tasks
        )
        row["counts"] = counts
        row["overdue"] = overdue
        row["overrun"] = overrun
        row["task_count"] = sum(counts.values())
        row["tasks_complete"] = counts[Task.DerivedStatus.COMPLETE]
        row["tasks_percent"] = project_summary.tasks_percent(counts)
        row["assignees"] = sorted(
            {a.pk: a for t in row_tasks
             for a in t.assignees.all()}.values(),
            key=lambda e: e.name,
        )
        row["is_open"] = project.pk == open_pk
        row["table_id"] = f"project-tasks-{project.pk}"
        row["next_url"] = (
            f"{reverse('project_list')}?open={project.pk}"
            f"#project-{project.pk}"
        )
        row["inline_form"] = (
            None if show_archived else (
                bound_forms.get(project.pk)
                or (_inline_task_form(employee, admin, project)
                    if managerish else None)
            )
        )
        row["all_complete"] = (
            not project.is_operational
            and row["task_count"] > 0
            and row["tasks_complete"] == row["task_count"]
        )
        row["can_archive"] = managerish
    return render(request, "projects/project_browse_list.html", {
        "summaries": summaries,
        "can_add_task": managerish,
        "open_pk": open_pk,
        "show_archived": show_archived,
        "show_completed": show_completed,
    })


@login_required
def project_browse_list(request):
    raw_open = request.GET.get("open") or ""
    open_pk = int(raw_open) if raw_open.isdigit() else None
    return _project_browse_list_response(request, open_pk=open_pk)


@login_required
def kanban(request):
    """Drag-and-drop board by derived task status.

    Columns are New / Assigned / On Progress / Complete. Status is
    derived, so the only meaningful drags are into Complete (mark
    complete) and out of Complete (reopen, manager/admin); the
    template JS rejects the rest with an explanation. Operational
    categories are excluded (they never complete). Complete shows
    the last 30 days. Scope: assigned-only visibility, managers
    also see direct reports' tasks, admin sees all.
    """
    from datetime import timedelta

    from django.db.models import Q

    _profile, employee, admin, managerish = \
        project_summary.actor_flags(request.user)
    projects = list(
        project_summary.visible_projects(request.user).active()
        .exclude(kind=Project.Kind.OPERATIONAL)
    )
    if admin:
        tasks_qs = Task.objects.all()
    elif employee is None:
        tasks_qs = Task.objects.none()
    elif managerish:
        tasks_qs = Task.objects.filter(
            Q(project__members=employee)
            & (Q(assignees__isnull=True) | Q(assignees=employee))
            | Q(assignees__manager=employee)
        ).distinct()
    else:
        tasks_qs = Task.objects.visible_to(employee)

    raw_project = request.GET.get("project") or ""
    project_id = int(raw_project) if raw_project.isdigit() else None
    mine = request.GET.get("mine") == "1"

    cutoff = timezone.now() - timedelta(days=30)
    tasks_qs = (
        tasks_qs.filter(archived=False)
        .exclude(project__kind=Project.Kind.OPERATIONAL)
        .exclude(project__status=Project.Status.ARCHIVED)
        .filter(
            Q(completed_at__isnull=True) | Q(completed_at__gte=cutoff)
        )
        .select_related("project")
        .prefetch_related("assignees")
        .distinct()
    )
    if project_id:
        tasks_qs = tasks_qs.filter(project_id=project_id)
    if mine and employee is not None:
        tasks_qs = tasks_qs.filter(assignees=employee)

    tasks = task_progress.enrich_tasks(list(tasks_qs))
    for task in tasks:
        task.can_complete = task_progress.can_complete(
            task, request.user, employee
        )
        task.can_reopen = task_progress.can_reopen(
            task, request.user, employee
        )

    def sort_key(task):
        problem = any(
            s in (Task.ScheduleStatus.OVERRUN,
                  Task.ScheduleStatus.OVERDUE)
            for s in task.schedule_statuses
        )
        from datetime import date as _date

        return (
            0 if problem else 1,
            task.due_date is None,
            task.due_date or _date.max,
            task.name,
        )

    columns = []
    for status, label, colour in (
        (Task.DerivedStatus.NEW, _("New"), "#868e96"),
        (Task.DerivedStatus.ASSIGNED, _("Assigned"), "#f2b705"),
        (Task.DerivedStatus.ON_PROGRESS, _("On Progress"), "#206bc4"),
        (Task.DerivedStatus.COMPLETE, _("Complete"), "#2fb344"),
    ):
        col_tasks = sorted(
            (t for t in tasks if t.derived_status == status),
            key=sort_key,
        )
        if status == Task.DerivedStatus.COMPLETE:
            col_tasks = sorted(
                col_tasks,
                key=lambda t: t.completed_at or cutoff,
                reverse=True,
            )[:30]
        columns.append({
            "status": status,
            "label": label,
            "colour": colour,
            "tasks": col_tasks,
        })
    return render(request, "projects/kanban.html", {
        "columns": columns,
        "projects": projects,
        "project_id": project_id,
        "mine": mine,
    })


@login_required
@require_POST
def project_archive_toggle(request, pk):
    """Archive/unarchive a project from working surfaces.
    Manager/admin, scoped to visible projects. Archived projects
    leave dashboard/kanban/Projects/pickers; history stays in
    reports and the project can be unarchived any time."""
    _profile, _employee, _admin, managerish = \
        project_summary.actor_flags(request.user)
    if not managerish:
        raise PermissionDenied
    project = get_object_or_404(
        project_summary.visible_projects(request.user), pk=pk
    )
    if project.status == Project.Status.ARCHIVED:
        project.status = Project.Status.ACTIVE
        action = "project.unarchive"
        message = _("Project unarchived.")
    else:
        project.status = Project.Status.ARCHIVED
        action = "project.archive"
        message = _(
            "Project archived. It stays in reports and can be "
            "unarchived from Projects → Archived."
        )
    project.save(update_fields=["status", "updated_at"])
    audit.record(request.user, action, project)
    messages.success(request, message)
    return _task_action_redirect(request)


@login_required
@require_POST
def project_task_add(request, pk):
    """Inline add-task from the project accordion. Manager/admin
    only (member 403), manager scoped to visible projects and
    assignees; success returns to the accordion with this project
    expanded, errors re-render the list with input preserved."""
    _profile, employee, admin, managerish = \
        project_summary.actor_flags(request.user)
    if not managerish:
        raise PermissionDenied
    project = get_object_or_404(
        project_summary.visible_projects(request.user).active(), pk=pk
    )
    form = _inline_task_form(employee, admin, project, request.POST)
    if form.is_valid():
        task = form.save_for_project(project)
        audit.record(request.user, "task.create", task)
        messages.success(request, _("Task created."))
        return redirect(
            f"{reverse('project_list')}?open={project.pk}"
            f"#project-{project.pk}"
        )
    return _project_browse_list_response(
        request, open_pk=project.pk, bound_forms={project.pk: form}
    )


def _milestones_with_progress(project):
    from work.models import Milestone

    milestones = list(
        Milestone.objects.filter(project=project)
        .prefetch_related("tasks"))
    for milestone in milestones:
        done, total = milestone.task_progress()
        milestone.tasks_done, milestone.tasks_total = done, total
        milestone.tasks_percent = (
            round(done * 100 / total) if total else None)
    return milestones


@login_required
def project_browse_detail(request, pk):
    from collections import defaultdict

    from django.db.models import Count, Q

    from tracking.models import TimeEntry

    _profile, employee, admin, managerish = \
        project_summary.actor_flags(request.user)
    project = get_object_or_404(
        project_summary.visible_projects(request.user), pk=pk
    )

    # Manager/admin see every (non-archived) task in the project;
    # members only tasks under the assigned-only rule.
    if managerish:
        tasks_qs = Task.objects.filter(project=project, archived=False)
    else:
        tasks_qs = Task.objects.visible_to(employee).filter(
            project=project, archived=False
        )
    tasks = task_progress.enrich_tasks(
        tasks_qs.select_related("project").prefetch_related("assignees")
    )
    for task in tasks:
        task.can_complete = task_progress.can_complete(
            task, request.user, employee
        )
        task.can_reopen = task_progress.can_reopen(
            task, request.user, employee
        )
    # Header counts follow the displayed (scoped) task set; logged
    # hours are the whole project's, against its estimate.
    counts, overdue, overrun = project_summary.summarize_tasks(tasks)
    logged = project_summary.project_seconds([project.pk]).get(
        project.pk, 0
    )
    percent = project_summary._percent(project, logged)

    # Members panel: hours on this project, assigned tasks, running.
    now = timezone.now()
    member_seconds = defaultdict(float)
    for employee_id, started, ended in TimeEntry.objects.filter(
        project=project
    ).values_list("employee_id", "started_at", "ended_at"):
        member_seconds[employee_id] += max(
            ((ended or now) - started).total_seconds(), 0
        )
    assigned_counts = {
        row["employee_id"]: row["n"]
        for row in TaskAssignee.objects.filter(
            task__project=project, task__archived=False
        ).values("employee_id").annotate(n=Count("id"))
    }
    running = {
        entry.employee_id: entry
        for entry in TimeEntry.objects.filter(
            project=project, ended_at__isnull=True
        ).select_related("employee", "task")
    }
    member_rows = [{
        "employee": member,
        "seconds": member_seconds.get(member.pk, 0),
        "assigned_tasks": assigned_counts.get(member.pk, 0),
        "running": running.get(member.pk),
    } for member in project.members.all()]
    member_rows.sort(key=lambda r: -r["seconds"])

    # Recent entries scoped like reports: member own, manager own +
    # direct reports, admin all.
    recent_qs = TimeEntry.objects.filter(project=project) \
        .select_related("employee", "task")
    if not admin:
        if managerish and employee is not None:
            recent_qs = recent_qs.filter(
                Q(employee=employee) | Q(employee__manager=employee)
            )
        elif employee is not None:
            recent_qs = recent_qs.filter(employee=employee)
        else:
            recent_qs = recent_qs.none()
    recent_entries = list(recent_qs.order_by("-started_at")[:10])
    for entry in recent_entries:
        entry.elapsed_seconds = entry.duration(now).total_seconds()

    assignees = sorted(
        {a.pk: a for task in tasks for a in task.assignees.all()}.values(),
        key=lambda e: e.name,
    )
    show_completed = request.GET.get("completed") == "1"
    visible_tasks, hidden_completed = _hide_old_completed(
        tasks, show_completed
    )
    task_count = sum(counts.values())
    return render(request, "projects/project_browse_detail.html", {
        "project": project,
        "tasks": visible_tasks,
        "hidden_completed": hidden_completed,
        "show_completed": show_completed,
        "all_complete": (
            not project.is_operational
            and task_count > 0
            and counts[Task.DerivedStatus.COMPLETE] == task_count
        ),
        "can_archive": managerish,
        "counts": counts,
        "task_count": sum(counts.values()),
        "tasks_complete": counts[Task.DerivedStatus.COMPLETE],
        "tasks_percent": project_summary.tasks_percent(counts),
        "overdue": overdue,
        "overrun": overrun,
        "logged_seconds": logged,
        "percent": percent,
        "bar_percent": min(percent, 100) if percent is not None else None,
        "member_rows": member_rows,
        "recent_entries": recent_entries,
        "assignees": assignees,
        "can_add_task": managerish,
        "show_team_link": managerish,
        "milestones": _milestones_with_progress(project),
        "can_manage_milestones": managerish,
    })


# -------------------------------------------------------------------- tasks

@admin_required
def task_list(request):
    tasks = task_progress.enrich_tasks(
        Task.objects.select_related("project").prefetch_related(
            "assignees"
        )
    )
    profile = get_profile(request.user)
    employee = profile.employee if profile else None
    for task in tasks:
        task.can_complete = task_progress.can_complete(
            task, request.user, employee
        )
        task.can_reopen = task_progress.can_reopen(
            task, request.user, employee
        )
    assignees = sorted(
        {a.pk: a for task in tasks for a in task.assignees.all()}.values(),
        key=lambda e: e.name,
    )
    return render(request, "projects/task_list.html",
                  {"tasks": tasks, "assignees": assignees})


@login_required
def task_create(request):
    """Admin (console, any project) or manager (scoped to projects
    visible on /projects/: own + direct reports'). Supports
    ?project=<pk> prefill and ?next=<path> return, used by the
    project view's Add-task button."""
    from django.db.models import Q

    _profile, employee, admin, managerish = \
        project_summary.actor_flags(request.user)
    if not managerish:
        raise PermissionDenied
    allowed_projects = (
        Project.objects.all() if admin
        else project_summary.visible_projects(request.user).active()
    )
    initial = {}
    raw_project = request.GET.get("project") or ""
    if raw_project.isdigit() and allowed_projects.filter(
        pk=int(raw_project)
    ).exists():
        initial["project"] = int(raw_project)
    form = TaskForm(request.POST or None, initial=initial)
    if not admin:
        form.fields["project"].queryset = allowed_projects
        form.fields["assignees"].queryset = Employee.objects.filter(
            Q(pk=employee.pk) | Q(manager=employee)
            | Q(projects__in=allowed_projects),
            active=True,
        ).distinct()
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if request.method == "POST" and form.is_valid():
        task = form.save()
        audit.record(request.user, "task.create", task)
        messages.success(request, _("Task created."))
        if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()}
        ):
            return redirect(next_url)
        if admin:
            return redirect("console_task_list")
        return redirect("project_detail", pk=task.project_id)
    return _form_page(request, form, _("Add task"), next_url=next_url)


@admin_required
def task_edit(request, pk):
    task = get_object_or_404(Task, pk=pk)
    form = TaskForm(request.POST or None, instance=task)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "task.update", task)
        messages.success(request, _("Task updated."))
        return redirect("console_task_list")
    return _form_page(request, form, _("Edit task"))


@admin_required
@require_POST
def task_toggle_archive(request, pk):
    task = get_object_or_404(Task, pk=pk)
    task.archived = not task.archived
    task.save(update_fields=["archived", "updated_at"])
    audit.record(request.user,
                 "task.reactivate" if not task.archived
                 else "task.archive", task)
    messages.success(request,
                     _("Task reactivated.") if not task.archived
                     else _("Task archived."))
    return redirect("console_task_list")


def _task_action_redirect(request):
    nxt = request.POST.get("next") or ""
    if nxt and url_has_allowed_host_and_scheme(
        nxt, allowed_hosts={request.get_host()}
    ):
        return redirect(nxt)
    return redirect("dashboard")


@login_required
@require_POST
def task_complete(request, pk):
    """Assignee / their manager / admin marks a task complete.
    A running timer on it keeps running; the task just leaves the
    pickers."""
    task = get_object_or_404(
        Task.objects.select_related("project")
        .prefetch_related("assignees"), pk=pk
    )
    profile = get_profile(request.user)
    employee = profile.employee if profile else None
    if task.is_operational:
        return HttpResponseBadRequest(_(
            "Operational tasks are reusable categories and cannot "
            "be marked complete."
        ))
    if task.is_complete:
        messages.info(request, _("Task is already complete."))
        return _task_action_redirect(request)
    if not task_progress.can_complete(task, request.user, employee):
        raise PermissionDenied
    task.completed_at = timezone.now()
    task.completed_by = employee
    task.save(update_fields=["completed_at", "completed_by", "updated_at"])
    audit.record(request.user, "task.complete", task)
    messages.success(request, _("Task marked complete."))
    return _task_action_redirect(request)


@login_required
@require_POST
def task_reopen(request, pk):
    """Manager of an assignee / admin reopens a completed task."""
    task = get_object_or_404(
        Task.objects.select_related("project")
        .prefetch_related("assignees"), pk=pk
    )
    profile = get_profile(request.user)
    employee = profile.employee if profile else None
    if task.is_operational:
        return HttpResponseBadRequest(_(
            "Operational tasks are reusable categories and cannot "
            "be reopened."
        ))
    if not task.is_complete:
        messages.info(request, _("Task is not complete."))
        return _task_action_redirect(request)
    if not task_progress.can_reopen(task, request.user, employee):
        raise PermissionDenied
    task.completed_at = None
    task.completed_by = None
    task.save(update_fields=["completed_at", "completed_by", "updated_at"])
    audit.record(request.user, "task.reopen", task)
    messages.success(request, _("Task reopened."))
    return _task_action_redirect(request)


# --------------------------------------------------------------------- tags

@admin_required
def tag_list(request):
    return render(request, "projects/tag_list.html",
                  {"tags": Tag.objects.all()})


@admin_required
def tag_create(request):
    form = TagForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        tag = form.save()
        audit.record(request.user, "tag.create", tag)
        messages.success(request, _("Tag created."))
        return redirect("console_tag_list")
    return _form_page(request, form, _("Add tag"))


@admin_required
def tag_edit(request, pk):
    tag = get_object_or_404(Tag, pk=pk)
    form = TagForm(request.POST or None, instance=tag)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "tag.update", tag)
        messages.success(request, _("Tag updated."))
        return redirect("console_tag_list")
    return _form_page(request, form, _("Edit tag"))


@admin_required
@require_POST
def tag_toggle_active(request, pk):
    tag = get_object_or_404(Tag, pk=pk)
    tag.active = not tag.active
    tag.save(update_fields=["active", "updated_at"])
    audit.record(request.user,
                 "tag.reactivate" if tag.active else "tag.archive", tag)
    messages.success(request, _("Tag reactivated.") if tag.active
                     else _("Tag archived."))
    return redirect("console_tag_list")
