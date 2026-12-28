from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core import signing
from django.db import connection, transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone, translation
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from projects.models import Client, Project, Task

from . import audit, mailer
from .forms import (
    ChangePasswordForm,
    SkillCategoryForm,
    SkillForm,
    CreateAccountForm,
    EmailSettingsForm,
    EmployeeForm,
    ForgotPasswordForm,
    LinkAccountForm,
    UserProfileForm,
    WorkspaceSettingsForm,
)
from .models import (
    AuditLog,
    EmailSettings,
    Employee,
    EmployeeSkill,
    Skill,
    SkillCategory,
    UserProfile,
    WorkspaceSettings,
)
from .permissions import admin_required, get_profile, is_admin

User = get_user_model()


def healthz(request):
    """Readiness probe for Docker/update.sh: no auth, plain text.

    200 "ok" only when the database answers SELECT 1, else 503 —
    so an update that breaks DB access counts as unhealthy and
    update.sh rolls back instead of declaring success.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return HttpResponse("db unavailable", status=503,
                            content_type="text/plain")
    return HttpResponse("ok", content_type="text/plain")


@login_required
def dashboard(request):
    from django.utils import timezone

    from tracking import reports as tracking_reports
    from tracking import services as tracking_services
    from tracking.models import TimeEntry

    profile = get_profile(request.user)
    employee = profile.employee if profile else None
    today = timezone.localdate()
    monday = tracking_services.week_start(today)
    day_start, day_end = tracking_services.day_range(today)
    week_start, week_end = tracking_services.week_range(monday)
    running = tracking_services.running_entry(employee)
    # In-app approval reminders (proposal §3.4).
    from datetime import timedelta

    from tracking.models import WeeklySubmission

    workspace = WorkspaceSettings.get_solo()
    last_monday = monday - timedelta(days=7)
    reminder_unsubmitted = None
    reminder_rejected = []
    pending_approvals = 0
    if employee:
        if tracking_services.approval_applies(last_monday, workspace):
            status = tracking_services.week_status(employee, last_monday)
            if status in (WeeklySubmission.Status.DRAFT,
                          WeeklySubmission.Status.REJECTED):
                start, end = tracking_services.week_range(last_monday)
                # Only nag when there is something to submit.
                if tracking_services.total_seconds(
                    employee, start, end
                ) > 0:
                    reminder_unsubmitted = last_monday
        reminder_rejected = list(
            WeeklySubmission.objects.filter(
                employee=employee,
                status=WeeklySubmission.Status.REJECTED,
            ).order_by("-week_start")[:3]
        )
        pending_approvals = tracking_services.decidable_submissions(
            employee, request.user
        ).count()
    context = {
        "reminder_unsubmitted": reminder_unsubmitted,
        "reminder_rejected": reminder_rejected,
        "pending_approvals": pending_approvals,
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
        "manager_cards": tracking_reports.dashboard_cards(
            request.user, employee
        ),
        "own_skills": (
            EmployeeSkill.objects.filter(
                employee=employee, skill__active=True
            ).select_related("skill", "skill__category")
            if employee else []
        ),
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


@login_required
def change_password(request):
    if request.method == "POST":
        form = ChangePasswordForm(request.user, request.POST)
        if form.is_valid():
            form.save()
            # Keep this session signed in; other sessions drop.
            update_session_auth_hash(request, request.user)
            audit.record(
                request.user, "password_change", request.user,
                _("Changed own password."),
            )
            messages.success(request, _("Password changed."))
            return redirect("dashboard")
    else:
        form = ChangePasswordForm(request.user)
    return render(request, "core/form_page.html", {
        "form": form, "title": _("Change password"),
    })


def _verification_note(request, profile):
    """Send verification mail; return a user-facing note or ''."""
    ok, error = mailer.send_verification_email(request, profile)
    if ok:
        return _("Verification email sent to %(email)s.") % {
            "email": profile.employee.email
        }
    if error == "not-configured":
        return _(
            "Email is not configured yet, so no verification email "
            "was sent. Configure Console → Email settings, then resend."
        )
    return _("Verification email failed: %(error)s") % {"error": error}


def verify_email(request, token):
    try:
        data = signing.loads(
            token, salt=mailer.VERIFY_SALT,
            max_age=mailer.VERIFY_MAX_AGE,
        )
    except signing.BadSignature:
        data = None
    profile = None
    if data:
        profile = (
            UserProfile.objects.select_related("user", "employee")
            .filter(pk=data.get("profile_id"))
            .first()
        )
    if (
        profile is None
        or profile.employee.email.lower()
        != str(data.get("email", "")).lower()
    ):
        messages.error(
            request,
            _("This verification link is invalid or has expired. "
              "Request a new one from your user menu."),
        )
        return redirect("login")
    profile.email_verified_at = timezone.now()
    profile.email_verified_for = profile.employee.email
    profile.save(update_fields=[
        "email_verified_at", "email_verified_for", "updated_at",
    ])
    audit.record(request.user if request.user.is_authenticated else None,
                 "email.verify", profile)
    messages.success(request, _("Email verified. Thank you."))
    return redirect("dashboard" if request.user.is_authenticated
                    else "login")


@require_POST
@login_required
def resend_verification(request):
    profile = get_profile(request.user)
    if profile is None:
        messages.error(request, _("No employee profile linked."))
    elif profile.email_verified:
        messages.info(request, _("Your email is already verified."))
    else:
        note = _verification_note(request, profile)
        if note:
            messages.info(request, note)
    return redirect(request.POST.get("next") or "dashboard")


def forgot_password(request):
    form = ForgotPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        ident = form.cleaned_data["username_or_email"].strip()
        profile = (
            UserProfile.objects.select_related("user", "employee")
            .filter(
                Q(user__username__iexact=ident)
                | Q(employee__email__iexact=ident),
                user__is_active=True,
            )
            .first()
        )
        # Only a verified email may receive a reset link; the reply
        # is identical either way (no account probing).
        if profile is not None and profile.email_verified:
            mailer.send_password_reset_email(request, profile)
            audit.record(None, "password.reset_request", profile)
        messages.info(
            request,
            _("If the account exists and its email is verified, a "
              "password reset link has been sent."),
        )
        return redirect("login")
    return render(request, "registration/forgot_password.html",
                  {"form": form})


def reset_password(request, uidb64, token):
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None
    if user is None or not PasswordResetTokenGenerator().check_token(
        user, token
    ):
        messages.error(
            request,
            _("This password reset link is invalid or has expired. "
              "Request a new one."),
        )
        return redirect("forgot_password")
    form = ChangePasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(None, "password.reset", user)
        messages.success(
            request, _("Password changed. Please log in.")
        )
        return redirect("login")
    return render(request, "registration/reset_password.html",
                  {"form": form})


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
    form = EmployeeForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        employee = form.save()
        audit.record(request.user, "employee.create", employee)
        messages.success(request, _("Employee created."))
        return redirect("console_employee_list")
    return render(request, "core/form_page.html",
                  {"form": form, "title": _("Add employee"),
                   "multipart": True})


@admin_required
def employee_edit(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    old_email = employee.email
    form = EmployeeForm(
        request.POST or None, request.FILES or None, instance=employee
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "employee.update", employee)
        messages.success(request, _("Employee updated."))
        if employee.email.lower() != old_email.lower():
            # Verified-for no longer matches: status drops to
            # not-verified; send a fresh verification link.
            profile = getattr(employee, "profile", None)
            if profile is not None:
                profile.user.email = employee.email
                profile.user.save(update_fields=["email"])
                note = _verification_note(request, profile)
                if note:
                    messages.info(request, note)
        return redirect("console_employee_list")
    return render(request, "core/form_page.html",
                  {"form": form, "title": _("Edit employee"),
                   "multipart": True})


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
            note = _verification_note(request, profile)
            if note:
                messages.info(request, note)
            return redirect("console_user_list")
        if request.POST.get("form_kind") == "link" and link_form.is_valid():
            data = link_form.cleaned_data
            profile = UserProfile.objects.create(
                user=data["user"], employee=data["employee"],
                role=data["role"],
            )
            audit.record(request.user, "user.link", profile)
            messages.success(request, _("Account linked."))
            if not profile.email_verified:
                note = _verification_note(request, profile)
                if note:
                    messages.info(request, note)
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
    from datetime import timedelta

    from django.utils import timezone

    workspace = WorkspaceSettings.get_solo()
    before = (workspace.approval_enabled, workspace.rates_enabled)
    form = WorkspaceSettingsForm(
        request.POST or None, request.FILES or None, instance=workspace
    )
    if request.method == "POST" and form.is_valid():
        workspace = form.save(commit=False)
        # Toggling approval ON takes effect next Monday; earlier
        # weeks become read-only history (proposal §3.4). Toggling
        # off keeps the date stored but inactive; toggling on again
        # recomputes it. Saving with approval already on changes
        # nothing.
        if workspace.approval_enabled and not before[0]:
            today = timezone.localdate()
            monday = today - timedelta(days=today.weekday())
            workspace.approval_effective_from = monday + timedelta(days=7)
        workspace.save()
        form.save_m2m()
        after = (workspace.approval_enabled, workspace.rates_enabled)
        summary = ""
        if before != after:
            summary = (
                f"approval {before[0]}->{after[0]}, "
                f"rates {before[1]}->{after[1]}"
            )
            if workspace.approval_enabled and \
                    workspace.approval_effective_from:
                summary += (
                    f", approval effective from "
                    f"{workspace.approval_effective_from:%Y-%m-%d}"
                )
        audit.record(request.user, "settings.update", workspace, summary)
        messages.success(request, _("Settings saved."))
        return redirect("console_settings")
    form_note = ""
    if workspace.approval_enabled and workspace.approval_effective_from:
        form_note = _(
            "Weekly approval applies from %(date)s. Earlier weeks are "
            "read-only history for members."
        ) % {"date": workspace.approval_effective_from}
    elif workspace.approval_enabled:
        form_note = _("Weekly approval applies to all weeks.")
    return render(request, "core/form_page.html",
                  {"form": form, "title": _("Workspace settings"),
                   "multipart": True, "form_note": form_note})


@admin_required
@require_POST
def user_resend_verification(request, pk):
    profile = get_object_or_404(
        UserProfile.objects.select_related("user", "employee"), pk=pk
    )
    if profile.email_verified:
        messages.info(request, _("Email is already verified."))
    else:
        note = _verification_note(request, profile)
        if note:
            messages.info(request, note)
        audit.record(request.user, "email.verify_resend", profile)
    return redirect("console_user_list")


@admin_required
def email_settings_edit(request):
    cfg = EmailSettings.get_solo()
    form = EmailSettingsForm(request.POST or None, instance=cfg)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "email_settings.update", cfg)
        if request.POST.get("action") == "test":
            to_email = (
                request.POST.get("test_to", "").strip()
                or cfg.from_email
            )
            ok, error = mailer.send_app_email(
                _("%(app)s test email") % {
                    "app": WorkspaceSettings.get_solo().app_name
                },
                _("This is a test email from %(app)s. "
                  "Email settings work.") % {
                    "app": WorkspaceSettings.get_solo().app_name
                },
                to_email,
            )
            if ok:
                messages.success(
                    request,
                    _("Test email sent to %(email)s.")
                    % {"email": to_email},
                )
            elif error == "not-configured":
                messages.error(
                    request,
                    _("Email is not enabled/configured yet."),
                )
            else:
                messages.error(
                    request,
                    _("Test email failed: %(error)s")
                    % {"error": error},
                )
        else:
            messages.success(request, _("Email settings saved."))
        return redirect("console_email_settings")
    return render(request, "core/email_settings.html", {"form": form})


@admin_required
def audit_list(request):
    entries = AuditLog.objects.select_related("actor_employee")[:200]
    return render(request, "core/audit_list.html", {"entries": entries})


# ------------------------------------------------------------------ skills

@admin_required
def skill_list(request):
    categories = SkillCategory.objects.prefetch_related("skills").all()
    return render(request, "core/skill_list.html", {
        "categories": categories,
    })


def _skill_form_page(request, form, title):
    return render(request, "core/form_page.html",
                  {"form": form, "title": title})


@admin_required
def skill_category_create(request):
    form = SkillCategoryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        category = form.save()
        audit.record(request.user, "skill_category.create", category)
        messages.success(request, _("Skill category created."))
        return redirect("console_skill_list")
    return _skill_form_page(request, form, _("Add skill category"))


@admin_required
def skill_category_edit(request, pk):
    category = get_object_or_404(SkillCategory, pk=pk)
    form = SkillCategoryForm(request.POST or None, instance=category)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "skill_category.update", category)
        messages.success(request, _("Skill category updated."))
        return redirect("console_skill_list")
    return _skill_form_page(request, form, _("Edit skill category"))


@admin_required
@require_POST
def skill_category_toggle(request, pk):
    category = get_object_or_404(SkillCategory, pk=pk)
    category.active = not category.active
    category.save(update_fields=["active", "updated_at"])
    audit.record(request.user, "skill_category.toggle", category)
    return redirect("console_skill_list")


@admin_required
def skill_create(request):
    initial = {}
    raw = request.GET.get("category") or ""
    if raw.isdigit():
        initial["category"] = int(raw)
    form = SkillForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        skill = form.save()
        audit.record(request.user, "skill.create", skill)
        messages.success(request, _("Skill created."))
        return redirect("console_skill_list")
    return _skill_form_page(request, form, _("Add skill"))


@admin_required
def skill_edit(request, pk):
    skill = get_object_or_404(Skill, pk=pk)
    form = SkillForm(request.POST or None, instance=skill)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit.record(request.user, "skill.update", skill)
        messages.success(request, _("Skill updated."))
        return redirect("console_skill_list")
    return _skill_form_page(request, form, _("Edit skill"))


@admin_required
@require_POST
def skill_toggle(request, pk):
    skill = get_object_or_404(Skill, pk=pk)
    skill.active = not skill.active
    skill.save(update_fields=["active", "updated_at"])
    audit.record(request.user, "skill.toggle", skill)
    return redirect("console_skill_list")


def _can_assess(request, employee):
    """Admin, or the employee's direct manager."""
    if is_admin(request.user):
        return True
    profile = get_profile(request.user)
    actor = profile.employee if profile else None
    return bool(actor and employee.manager_id == actor.pk)


@login_required
def employee_skills(request, pk):
    """Skill scores for one employee.

    Admin/manager assess (POST sets/removes a score); the employee
    themself sees read-only. Anyone else 403.
    """
    from django.core.exceptions import PermissionDenied

    employee = get_object_or_404(Employee, pk=pk)
    profile = get_profile(request.user)
    actor = profile.employee if profile else None
    can_assess = _can_assess(request, employee)
    is_self = bool(actor and actor.pk == employee.pk)
    if not can_assess and not is_self:
        raise PermissionDenied

    if request.method == "POST":
        if not can_assess:
            raise PermissionDenied
        skill = get_object_or_404(
            Skill, pk=request.POST.get("skill"), active=True
        )
        raw_score = request.POST.get("score") or ""
        ajax = request.headers.get("X-Requested-With") == "fetch"
        if raw_score == "0":  # remove
            EmployeeSkill.objects.filter(
                employee=employee, skill=skill
            ).delete()
            audit.record(
                request.user, "employee_skill.remove", employee,
                f"{skill.name} removed",
            )
            if ajax:
                from django.http import JsonResponse

                return JsonResponse({"ok": True, "score": 0})
            messages.success(request, _("Skill removed."))
        elif raw_score.isdigit() and 1 <= int(raw_score) <= 5:
            obj, _created = EmployeeSkill.objects.update_or_create(
                employee=employee, skill=skill,
                defaults={
                    "score": int(raw_score),
                    "note": (request.POST.get("note") or "")[:300],
                    "assessed_by": actor,
                },
            )
            audit.record(
                request.user, "employee_skill.score", employee,
                f"{skill.name} = {obj.score}",
            )
            if ajax:
                from django.http import JsonResponse

                return JsonResponse({"ok": True, "score": obj.score})
            messages.success(request, _("Skill score saved."))
        else:
            if ajax:
                from django.http import JsonResponse

                return JsonResponse(
                    {"ok": False, "error": _("Score must be 1-5.")},
                    status=400,
                )
            messages.error(request, _("Score must be 1-5."))
        return redirect("employee_skills", pk=employee.pk)

    scores = {
        es.skill_id: es
        for es in EmployeeSkill.objects.filter(employee=employee)
        .select_related("skill", "assessed_by")
    }
    categories = []
    for category in SkillCategory.objects.filter(
        active=True
    ).prefetch_related("skills"):
        rows = [
            {"skill": skill, "score": scores.get(skill.pk)}
            for skill in category.skills.all() if skill.active
        ]
        if rows:
            categories.append({"category": category, "rows": rows})
    return render(request, "core/employee_skills.html", {
        "employee": employee,
        "categories": categories,
        "can_assess": can_assess,
        "score_choices": EmployeeSkill.Score.choices,
    })
