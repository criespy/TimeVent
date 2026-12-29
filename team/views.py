"""Team management views: skills console + employee assessment."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core import audit
from core.models import Employee
from core.permissions import admin_required, get_profile, is_admin

from .forms import SkillCategoryForm, SkillForm
from .models import EmployeeSkill, Skill, SkillCategory


@admin_required
def skill_list(request):
    categories = SkillCategory.objects.prefetch_related("skills").all()
    return render(request, "team/skill_list.html", {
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
                return JsonResponse({"ok": True, "score": obj.score})
            messages.success(request, _("Skill score saved."))
        else:
            if ajax:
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
    return render(request, "team/employee_skills.html", {
        "employee": employee,
        "categories": categories,
        "can_assess": can_assess,
        "score_choices": EmployeeSkill.Score.choices,
    })

# ------------------------------------------------------- team monitoring
# Moved from tracking (Slice B). Report aggregation stays in
# tracking.reports, shared with the reports page.

from tracking import reports as report_lib  # noqa: E402
from tracking.views import employee_required  # noqa: E402

@employee_required
def team(request):
    if not report_lib.is_managerish(request.user, request.employee):
        raise PermissionDenied
    employees = report_lib.team_employees(request.user, request.employee)
    filters = report_lib.parse_filters(request, employees)
    context = report_lib.team_context(request, request.employee, filters)
    # Skill finder: who in scope has skill X at score >= N.
    from .models import EmployeeSkill, Skill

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
    return render(request, "team/team.html", context)



# ------------------------------------------------------------ leave (C)

from datetime import timedelta as _td  # noqa: E402

from django.shortcuts import get_object_or_404 as _g404  # noqa: E402
from django.utils import timezone as _tz  # noqa: E402
from django.views.decorators.http import require_POST as _rp  # noqa: E402

from .forms import LeaveRequestForm  # noqa: E402
from .models import LeaveRequest  # noqa: E402


def _can_decide(user, actor, leave):
    if leave.employee_id == actor.id:
        return is_admin(user) and actor.manager_id is None
    return is_admin(user) or leave.employee.manager_id == actor.id


@employee_required
def leave_list(request):
    me = request.employee
    today = _tz.localdate()
    mine = LeaveRequest.objects.filter(employee=me)
    # Queue: pending from direct reports (admin: everyone).
    if is_admin(request.user):
        queue = LeaveRequest.objects.filter(
            status=LeaveRequest.Status.PENDING)
        if me.manager_id is not None:
            # Admin with a manager: own request is manager's call.
            queue = queue.exclude(employee=me)
        scope = Employee.objects.filter(active=True)
    else:
        queue = LeaveRequest.objects.filter(
            status=LeaveRequest.Status.PENDING,
            employee__manager=me)
        scope = Employee.objects.filter(active=True).filter(
            models_q_manager_or_self(me))
    queue = queue.select_related("employee").order_by("start_date")
    # Availability: approved leave overlapping next 14 days, in scope.
    upcoming = LeaveRequest.objects.filter(
        status=LeaveRequest.Status.APPROVED,
        employee__in=scope,
        end_date__gte=today,
        start_date__lte=today + _td(days=14),
    ).select_related("employee").order_by("start_date")
    form = LeaveRequestForm()
    return render(request, "team/leave.html", {
        "mine": mine, "queue": queue, "upcoming": upcoming,
        "form": form, "today": today,
        "can_decide_any": is_admin(request.user) or me.direct_reports.exists(),
    })


def models_q_manager_or_self(me):
    from django.db.models import Q

    return Q(manager=me) | Q(pk=me.pk)


@employee_required
@_rp
def leave_create(request):
    form = LeaveRequestForm(request.POST)
    if form.is_valid():
        leave = form.save(commit=False)
        leave.employee = request.employee
        overlap = LeaveRequest.objects.filter(
            employee=request.employee,
            status__in=[LeaveRequest.Status.PENDING,
                        LeaveRequest.Status.APPROVED],
            start_date__lte=leave.end_date,
            end_date__gte=leave.start_date,
        ).exists()
        if overlap:
            messages.error(request, _(
                "You already have a pending or approved request "
                "overlapping those dates."))
        else:
            leave.save()
            audit.record(request.user, "leave.request", leave,
                         actor_employee=request.employee)
            messages.success(request, _("Leave request submitted."))
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
    return redirect("leave_list")


@employee_required
@_rp
def leave_decide(request, pk):
    leave = _g404(LeaveRequest, pk=pk)
    if not _can_decide(request.user, request.employee, leave):
        raise PermissionDenied
    if leave.status != LeaveRequest.Status.PENDING:
        messages.error(request, _("This request was already decided."))
        return redirect("leave_list")
    decision = request.POST.get("decision")
    if decision not in ("approve", "reject"):
        messages.error(request, _("Unknown decision."))
        return redirect("leave_list")
    leave.status = (LeaveRequest.Status.APPROVED
                    if decision == "approve"
                    else LeaveRequest.Status.REJECTED)
    leave.decided_by = request.employee
    leave.decided_at = _tz.now()
    leave.decision_note = request.POST.get("note", "")[:255]
    leave.save()
    audit.record(request.user, f"leave.{decision}", leave,
                 actor_employee=request.employee)
    messages.success(request, _("Leave request %(decision)s.")
                     % {"decision": leave.get_status_display().lower()})
    return redirect("leave_list")


@employee_required
@_rp
def leave_cancel(request, pk):
    leave = _g404(LeaveRequest, pk=pk, employee=request.employee)
    if leave.status in (LeaveRequest.Status.PENDING,
                        LeaveRequest.Status.APPROVED) \
            and leave.end_date >= _tz.localdate():
        leave.status = LeaveRequest.Status.CANCELLED
        leave.save(update_fields=["status", "updated_at"])
        audit.record(request.user, "leave.cancel", leave,
                     actor_employee=request.employee)
        messages.success(request, _("Leave request cancelled."))
    else:
        messages.error(request, _("This request cannot be cancelled."))
    return redirect("leave_list")
