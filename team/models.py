"""Team management: skills (moved from core, Slice A).

Tables keep their core_* names (state-only migration move), so
production data is untouched.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _


class SkillCategory(models.Model):
    """Grouping for skills (Programming, Infrastructure, ...)."""

    name = models.CharField(_("Name"), max_length=120, unique=True)
    sort_order = models.PositiveIntegerField(_("Sort order"), default=0)
    active = models.BooleanField(_("Active"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name = _("Skill category")
        verbose_name_plural = _("Skill categories")
        db_table = "core_skillcategory"

    def __str__(self):
        return self.name


class Skill(models.Model):
    category = models.ForeignKey(
        SkillCategory,
        verbose_name=_("Category"),
        on_delete=models.CASCADE,
        related_name="skills",
    )
    name = models.CharField(_("Name"), max_length=160)
    description = models.CharField(
        _("Description"), max_length=300, blank=True
    )
    active = models.BooleanField(_("Active"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category__sort_order", "category__name", "name"]
        verbose_name = _("Skill")
        verbose_name_plural = _("Skills")
        db_table = "core_skill"
        constraints = [
            models.UniqueConstraint(
                fields=["category", "name"],
                name="unique_skill_name_per_category",
            )
        ]

    def __str__(self):
        return f"{self.category.name} / {self.name}"


class EmployeeSkill(models.Model):
    """One employee's assessed score (1-5) for one skill."""

    class Score(models.IntegerChoices):
        BEGINNER = 1, _("1 · Beginner")
        BASIC = 2, _("2 · Basic")
        INTERMEDIATE = 3, _("3 · Intermediate")
        ADVANCED = 4, _("4 · Advanced")
        EXPERT = 5, _("5 · Expert")

    employee = models.ForeignKey(
        "core.Employee",
        verbose_name=_("Employee"),
        on_delete=models.CASCADE,
        related_name="employee_skills",
    )
    skill = models.ForeignKey(
        Skill,
        verbose_name=_("Skill"),
        on_delete=models.CASCADE,
        related_name="employee_skills",
    )
    score = models.PositiveSmallIntegerField(
        _("Score"), choices=Score.choices
    )
    note = models.CharField(_("Note"), max_length=300, blank=True)
    assessed_by = models.ForeignKey(
        "core.Employee",
        verbose_name=_("Assessed by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="skill_assessments",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-score", "skill__name"]
        verbose_name = _("Employee skill")
        verbose_name_plural = _("Employee skills")
        db_table = "core_employeeskill"
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "skill"],
                name="unique_employee_skill",
            ),
            models.CheckConstraint(
                condition=models.Q(score__gte=1, score__lte=5),
                name="employee_skill_score_1_to_5",
            ),
        ]

    def __str__(self):
        return f"{self.employee.name}: {self.skill.name} {self.score}"

    @property
    def score_label(self):
        return self.Score(self.score).label


class LeaveRequest(models.Model):
    """Employee leave / availability (Slice C).

    Types cover absence (annual, sick) and availability notes (WFH).
    Manager approves; admin can decide anyone. No balance/quota in
    v1 - record + approval only.
    """

    class LeaveType(models.TextChoices):
        ANNUAL = "ANNUAL", _("Annual leave")
        SICK = "SICK", _("Sick leave")
        WFH = "WFH", _("Work from home")
        OTHER = "OTHER", _("Other")

    class Status(models.TextChoices):
        PENDING = "PENDING", _("Pending")
        APPROVED = "APPROVED", _("Approved")
        REJECTED = "REJECTED", _("Rejected")
        CANCELLED = "CANCELLED", _("Cancelled")

    employee = models.ForeignKey(
        "core.Employee", on_delete=models.CASCADE,
        related_name="leave_requests", verbose_name=_("employee"),
    )
    leave_type = models.CharField(
        _("type"), max_length=10, choices=LeaveType.choices,
        default=LeaveType.ANNUAL,
    )
    start_date = models.DateField(_("start date"))
    end_date = models.DateField(_("end date"))
    reason = models.CharField(_("reason"), max_length=255, blank=True)
    status = models.CharField(
        _("status"), max_length=10, choices=Status.choices,
        default=Status.PENDING,
    )
    decided_by = models.ForeignKey(
        "core.Employee", on_delete=models.SET_NULL, null=True,
        blank=True, related_name="leave_decisions",
        verbose_name=_("decided by"),
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(
        _("decision note"), max_length=255, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date", "-id"]
        verbose_name = _("Leave request")
        verbose_name_plural = _("Leave requests")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="leave_end_not_before_start",
            ),
        ]

    def __str__(self):
        return f"{self.employee.name} {self.leave_type} {self.start_date}"

    @property
    def working_days(self):
        """Mon-Fri days in range (no holiday calendar in v1)."""
        from datetime import timedelta

        days, day = 0, self.start_date
        while day <= self.end_date:
            if day.weekday() < 5:
                days += 1
            day += timedelta(days=1)
        return days

    @property
    def status_badge(self):
        return {
            "PENDING": "bg-yellow",
            "APPROVED": "bg-green",
            "REJECTED": "bg-red",
            "CANCELLED": "bg-secondary",
        }[self.status]
