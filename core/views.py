from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import translation
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from projects.models import Client, Project, Task

from . import audit
from .forms import (
    CreateAccountForm,
    EmployeeForm,
    LinkAccountForm,
    UserProfileForm,
    WorkspaceSettingsForm,
)
from .models import AuditLog, Employee, UserProfile, WorkspaceSettings
from .permissions import admin_required, get_profile

User = get_user_model()


@login_required
def dashboard(request):
    from django.utils import timezone

    from tracking import services as tracking_services
    from tracking.models import TimeEntry

    profile = get_profile(request.user)
    employee = profile.employee if profile else None
    today = timezone.localdate()
    monday = tracking_services.week_start(today)
    day_start, day_end = tracking_services.day_range(today)
    week_start, week_end = tracking_services.week_range(monday)
    running = tracking_services.running_entry(employee)
    context = {
        "employee": employee,
        "role": profile.get_role_display() if profile else _("Superuser"),
        "my_projects": (
            Project.objects.visible_to(employee).active().count()
            if employee else Project.objects.active().count()
        ),
        "active_employees": Employee.objects.filter(active=True).count(),
        "active_clients": Client.objects.filter(active=True).count(),
        "active_tasks": (
            Task.objects.visible_to(employee).active().count()
            if employee else Task.objects.active().count()
        ),
        "today_seconds": (
            tracking_services.total_seconds(employee, day_start, day_end)
            if employee else 0
        ),
        "week_seconds": (
            tracking_services.total_seconds(employee, week_start, week_end)
            if employee else 0
        ),
        "running_entry": running,
        "long_timer": bool(running and running.is_long_running),
        "recent_entries": (
            TimeEntry.objects.filter(employee=employee)
            .select_related("project", "task")
            .prefetch_related("tags")[:5]
            if employee else []
        ),
    }
    return render(request, "core/dashboard.html", context)


@require_POST
@login_required
def set_language(request):
    language = request.POST.get("language", "en")
    if language not in dict(settings.LANGUAGES):
        language = "en"
    profile = get_profile(request.user)
    if profile is not None:
        profile.language = language
        profile.save(update_fields=["language", "updated_at"])
    translation.activate(language)
    response = redirect(request.POST.get("next") or "dashboard")
    response.set_cookie(settings.LANGUAGE_COOKIE_NAME, language)
    return response


@require_POST
@login_required
def set_theme(request):
    theme = request.POST.get("theme", "light")
    if theme not in UserProfile.Theme.values:
        theme = "light"
    profile = get_profile(request.user)
    if profile is not None:
        profile.theme = theme
        profile.save(update_fields=["theme", "updated_at"])
    return redirect(request.POST.get("next") or "dashboard")


# ---------------------------------------------------------------- console

@admin_required
def console_home(request):
    context = {
        "counts": [
            (_("Employees"), Employee.objects.filter(active=True).count(),
             "console_employee_list"),
            (_("Users"), UserProfile.objects.count(), "console_user_list"),
            (_("Clients"), Client.objects.filter(active=True).count(),
             "console_client_list"),
            (_("Projects"), Project.objects.active().count(),
             "console_project_list"),
            (_("Tasks"), Task.objects.active().count(),
             "console_task_list"),
        ],
        "recent_audit": AuditLog.objects.select_related(
            "actor_employee"
        )[:10],
    }
    return render(request, "core/console_home.html", context)


@admin_required
def employee_list(request):
    employees = Employee.objects.select_related(
        "manager", "profile"
    ).all()
    return render(request, "core/employee_list.html",
                  {"employees": employees})


@admin_required
def employee_create(request):
    form = EmployeeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        employee = form.save()
        audit.record(request.user, "employee.create", employee)
        messages.success(request, _("Employee created."))
        return redirect("console_employee_list")
    return render(request, "core/form_page.html",
                  {"form": form, "title": _("Add employee")})


@admin_required
def employee_edit(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    form = EmployeeForm(request.POST or None, instance=employee)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "employee.update", employee)
        messages.success(request, _("Employee updated."))
        return redirect("console_employee_list")
    return render(request, "core/form_page.html",
                  {"form": form, "title": _("Edit employee")})


@admin_required
@require_POST
def employee_toggle_active(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    employee.active = not employee.active
    employee.save(update_fields=["active", "updated_at"])
    audit.record(
        request.user,
        "employee.reactivate" if employee.active else "employee.archive",
        employee,
    )
    messages.success(
        request,
        _("Employee reactivated.") if employee.active
        else _("Employee archived."),
    )
    return redirect("console_employee_list")


@admin_required
def user_list(request):
    profiles = UserProfile.objects.select_related("user", "employee")
    unlinked = User.objects.filter(profile__isnull=True)
    return render(request, "core/user_list.html",
                  {"profiles": profiles, "unlinked_users": unlinked})


@admin_required
def user_add(request):
    create_form = CreateAccountForm(
        request.POST if request.POST.get("form_kind") == "create" else None
    )
    link_form = LinkAccountForm(
        request.POST if request.POST.get("form_kind") == "link" else None
    )
    if request.method == "POST":
        if request.POST.get("form_kind") == "create" and create_form.is_valid():
            data = create_form.cleaned_data
            with transaction.atomic():
                user = User.objects.create_user(
                    username=data["username"],
                    email=data["employee"].email,
                    password=data["password"],
                )
                profile = UserProfile.objects.create(
                    user=user, employee=data["employee"],
                    role=data["role"], language=data["language"],
                )
            audit.record(request.user, "user.create", profile)
            messages.success(request, _("Account created."))
            return redirect("console_user_list")
        if request.POST.get("form_kind") == "link" and link_form.is_valid():
            data = link_form.cleaned_data
            profile = UserProfile.objects.create(
                user=data["user"], employee=data["employee"],
                role=data["role"],
            )
            audit.record(request.user, "user.link", profile)
            messages.success(request, _("Account linked."))
            return redirect("console_user_list")
    return render(request, "core/user_add.html",
                  {"create_form": create_form, "link_form": link_form})


@admin_required
def user_edit(request, pk):
    profile = get_object_or_404(
        UserProfile.objects.select_related("user", "employee"), pk=pk
    )
    form = UserProfileForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "user.update", profile)
        messages.success(request, _("User updated."))
        return redirect("console_user_list")
    return render(request, "core/form_page.html",
                  {"form": form, "title": _("Edit user")})


@admin_required
def settings_edit(request):
    workspace = WorkspaceSettings.get_solo()
    before = (workspace.approval_enabled, workspace.rates_enabled)
    form = WorkspaceSettingsForm(
        request.POST or None, request.FILES or None, instance=workspace
    )
    if request.method == "POST" and form.is_valid():
        workspace = form.save()
        after = (workspace.approval_enabled, workspace.rates_enabled)
        summary = ""
        if before != after:
            summary = (
                f"approval {before[0]}->{after[0]}, "
                f"rates {before[1]}->{after[1]}"
            )
        audit.record(request.user, "settings.update", workspace, summary)
        messages.success(request, _("Settings saved."))
        return redirect("console_settings")
    return render(request, "core/form_page.html",
                  {"form": form, "title": _("Workspace settings"),
                   "multipart": True})


@admin_required
def audit_list(request):
    entries = AuditLog.objects.select_related("actor_employee")[:200]
    return render(request, "core/audit_list.html", {"entries": entries})
