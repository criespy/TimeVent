from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core import audit
from core.models import WorkspaceSettings
from core.permissions import admin_required

from .forms import BulkAssignForm, ClientForm, ProjectForm, TagForm, TaskForm
from .models import Client, Project, Tag, Task


def _form_page(request, form, title):
    return render(request, "core/form_page.html",
                  {"form": form, "title": title})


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


# -------------------------------------------------------------------- tasks

@admin_required
def task_list(request):
    tasks = Task.objects.select_related("project").prefetch_related(
        "assignees"
    )
    return render(request, "projects/task_list.html", {"tasks": tasks})


@admin_required
def task_create(request):
    form = TaskForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        task = form.save()
        audit.record(request.user, "task.create", task)
        messages.success(request, _("Task created."))
        return redirect("console_task_list")
    return _form_page(request, form, _("Add task"))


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
    task.status = (
        Task.Status.ACTIVE if task.status == Task.Status.ARCHIVED
        else Task.Status.ARCHIVED
    )
    task.save(update_fields=["status", "updated_at"])
    audit.record(request.user,
                 "task.reactivate" if task.status == Task.Status.ACTIVE
                 else "task.archive", task)
    messages.success(request, _("Task reactivated.")
                     if task.status == Task.Status.ACTIVE
                     else _("Task archived."))
    return redirect("console_task_list")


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
