"""Milestone CRUD from the project detail page (manager/admin)."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core import audit
from core.permissions import is_admin
from projects import project_summary
from projects.models import Project
from tracking.views import employee_required

from .forms import MilestoneForm
from .models import Milestone


def _managerish(request):
    _p, _e, _a, managerish = project_summary.actor_flags(request.user)
    return managerish


def _visible_project(request, pk):
    return get_object_or_404(
        project_summary.visible_projects(request.user), pk=pk)


@employee_required
def milestone_create(request, project_pk):
    project = _visible_project(request, project_pk)
    if not _managerish(request):
        raise PermissionDenied
    if request.method == "POST":
        form = MilestoneForm(request.POST, project=project)
        if form.is_valid():
            milestone = form.save(commit=False)
            milestone.project = project
            milestone.save()
            form.save_m2m()
            audit.record(request.user, "milestone.create", milestone,
                         actor_employee=request.employee)
            messages.success(request, _("Milestone added."))
            return redirect("project_detail", pk=project.pk)
    else:
        form = MilestoneForm(project=project)
    return render(request, "work/milestone_form.html", {
        "form": form, "project": project, "milestone": None,
    })


@employee_required
def milestone_edit(request, pk):
    milestone = get_object_or_404(Milestone, pk=pk)
    _visible_project(request, milestone.project_id)
    if not _managerish(request):
        raise PermissionDenied
    if request.method == "POST":
        form = MilestoneForm(
            request.POST, instance=milestone,
            project=milestone.project)
        if form.is_valid():
            form.save()
            audit.record(request.user, "milestone.edit", milestone,
                         actor_employee=request.employee)
            messages.success(request, _("Milestone saved."))
            return redirect("project_detail", pk=milestone.project_id)
    else:
        form = MilestoneForm(
            instance=milestone, project=milestone.project)
    return render(request, "work/milestone_form.html", {
        "form": form, "project": milestone.project,
        "milestone": milestone,
    })


@employee_required
@require_POST
def milestone_toggle_complete(request, pk):
    milestone = get_object_or_404(Milestone, pk=pk)
    _visible_project(request, milestone.project_id)
    if not _managerish(request):
        raise PermissionDenied
    if milestone.is_complete:
        milestone.completed_at = None
        milestone.completed_by = None
        action = "milestone.reopen"
    else:
        milestone.completed_at = timezone.now()
        milestone.completed_by = request.employee
        action = "milestone.complete"
    milestone.save(update_fields=[
        "completed_at", "completed_by", "updated_at"])
    audit.record(request.user, action, milestone,
                 actor_employee=request.employee)
    return redirect("project_detail", pk=milestone.project_id)


@employee_required
@require_POST
def milestone_delete(request, pk):
    milestone = get_object_or_404(Milestone, pk=pk)
    project_id = milestone.project_id
    _visible_project(request, project_id)
    if not _managerish(request):
        raise PermissionDenied
    audit.record(request.user, "milestone.delete", milestone,
                 actor_employee=request.employee)
    milestone.delete()
    messages.success(request, _("Milestone deleted."))
    return redirect("project_detail", pk=project_id)
