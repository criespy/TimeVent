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
