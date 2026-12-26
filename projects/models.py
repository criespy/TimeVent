from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from core.models import Employee


class Client(models.Model):
    name = models.CharField(_("Name"), max_length=200, unique=True)
    active = models.BooleanField(_("Active"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("Client")
        verbose_name_plural = _("Clients")

    def __str__(self):
        return self.name


class ProjectQuerySet(models.QuerySet):
    def visible_to(self, employee):
        """Assigned-only visibility (decision D3).

        Admins see everything; everyone else (incl. managers, for
        tracking) only sees projects they are assigned to. Slice 2
        reuses this for the timer project picker.
        """
        if employee is None:
            return self.none()
        profile = getattr(employee, "profile", None)
        if profile is not None and profile.is_admin:
            return self.all()
        return self.filter(members=employee).distinct()

    def active(self):
        return self.filter(status=Project.Status.ACTIVE)


class Project(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", _("Active")
        ARCHIVED = "ARCHIVED", _("Archived")

    client = models.ForeignKey(
        Client,
        verbose_name=_("Client"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="projects",
        help_text=_("Leave empty for an internal project."),
    )
    name = models.CharField(_("Name"), max_length=200)
    colour = models.CharField(_("Colour"), max_length=7, default="#0b3d5c")
    billable_default = models.BooleanField(_("Billable by default"), default=False)
    estimated_hours = models.DecimalField(
        _("Estimated hours"), max_digits=10, decimal_places=2,
        null=True, blank=True,
    )
    hourly_rate = models.DecimalField(
        _("Hourly rate"), max_digits=14, decimal_places=2,
        null=True, blank=True,
    )
    status = models.CharField(
        _("Status"), max_length=10, choices=Status.choices,
        default=Status.ACTIVE,
    )
    members = models.ManyToManyField(
        Employee, through="ProjectMember", related_name="projects", blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ProjectQuerySet.as_manager()

    class Meta:
        ordering = ["name"]
        verbose_name = _("Project")
        verbose_name_plural = _("Projects")

    def __str__(self):
        return self.name

    @property
    def is_archived(self):
        return self.status == self.Status.ARCHIVED


class ProjectMember(models.Model):
    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="memberships"
    )
    employee = models.ForeignKey(
        Employee, on_delete=models.CASCADE, related_name="project_memberships"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "employee"], name="uniq_project_member"
            )
        ]


class TaskQuerySet(models.QuerySet):
    def visible_to(self, employee):
        """Tasks on assigned projects; if a task has assignees, only
        they (plus admins) see it. No assignees = any project member."""
        if employee is None:
            return self.none()
        profile = getattr(employee, "profile", None)
        if profile is not None and profile.is_admin:
            return self.all()
        return self.filter(project__members=employee).filter(
            Q(assignees__isnull=True) | Q(assignees=employee)
        ).distinct()

    def active(self):
        return self.filter(status=Task.Status.ACTIVE)


class Task(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", _("Active")
        DONE = "DONE", _("Done")
        ARCHIVED = "ARCHIVED", _("Archived")

    project = models.ForeignKey(
        Project, verbose_name=_("Project"),
        on_delete=models.CASCADE, related_name="tasks",
    )
    name = models.CharField(_("Name"), max_length=200)
    status = models.CharField(
        _("Status"), max_length=10, choices=Status.choices,
        default=Status.ACTIVE,
    )
    assignees = models.ManyToManyField(
        Employee, through="TaskAssignee", related_name="tasks", blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TaskQuerySet.as_manager()

    class Meta:
        ordering = ["project__name", "name"]
        verbose_name = _("Task")
        verbose_name_plural = _("Tasks")

    def __str__(self):
        return f"{self.project} / {self.name}"


class TaskAssignee(models.Model):
    task = models.ForeignKey(
        Task, on_delete=models.CASCADE, related_name="assignments"
    )
    employee = models.ForeignKey(
        Employee, on_delete=models.CASCADE, related_name="task_assignments"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["task", "employee"], name="uniq_task_assignee"
            )
        ]


class Tag(models.Model):
    name = models.CharField(_("Name"), max_length=100, unique=True)
    colour = models.CharField(_("Colour"), max_length=7, default="#f2b705")
    active = models.BooleanField(_("Active"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("Tag")
        verbose_name_plural = _("Tags")

    def __str__(self):
        return self.name
