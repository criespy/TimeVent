from decimal import Decimal

from django.db import models
from django.db.models import Q
from django.utils import timezone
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

    class Kind(models.TextChoices):
        PROJECT = "PROJECT", _("Project")
        # Standing support work (e.g. IT Support): tasks are reusable
        # categories, not scheduled work — no schedule badges, no
        # completion measurement. See README.
        OPERATIONAL = "OPERATIONAL", _("Operational")

    kind = models.CharField(
        _("Type"), max_length=11, choices=Kind.choices,
        default=Kind.PROJECT, db_default=Kind.PROJECT,
        help_text=_(
            "Operational is standing support work (e.g. IT Support): "
            "its tasks are reusable categories without a schedule."
        ),
    )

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

    @property
    def is_operational(self):
        return self.kind == self.Kind.OPERATIONAL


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
        """Trackable tasks: not archived and not complete."""
        return self.filter(archived=False, completed_at__isnull=True)


class Task(models.Model):
    """A unit of work with a schedule and an hour estimate.

    Status is derived, never stored (except completion): Complete if
    ``completed_at`` is set, else On Progress once any entry exists,
    else Assigned once it has assignees, else New. Schedule status
    (On-track / Overrun / Overdue) is derived from actual logged
    hours vs ``estimated_hours`` and today vs ``due_date``; Overrun
    and Overdue can apply at the same time. ``archived`` only hides
    the task from pickers.
    """

    class DerivedStatus(models.TextChoices):
        NEW = "NEW", _("New")
        ASSIGNED = "ASSIGNED", _("Assigned")
        ON_PROGRESS = "ON_PROGRESS", _("On Progress")
        COMPLETE = "COMPLETE", _("Complete")

    class ScheduleStatus(models.TextChoices):
        ON_TRACK = "ON_TRACK", _("On-track")
        OVERRUN = "OVERRUN", _("Overrun")
        OVERDUE = "OVERDUE", _("Overdue")

    project = models.ForeignKey(
        Project, verbose_name=_("Project"),
        on_delete=models.CASCADE, related_name="tasks",
    )
    name = models.CharField(_("Name"), max_length=200)
    start_date = models.DateField(_("Start date"), null=True, blank=True)
    due_date = models.DateField(_("Due date"), null=True, blank=True)
    estimated_hours = models.DecimalField(
        _("Estimated hours"), max_digits=10, decimal_places=2,
        null=True, blank=True,
    )
    completed_at = models.DateTimeField(
        _("Completed at"), null=True, blank=True
    )
    completed_by = models.ForeignKey(
        Employee, verbose_name=_("Completed by"),
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="completed_tasks",
    )
    archived = models.BooleanField(_("Archived"), default=False)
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

    # -- derived status ------------------------------------------------
    # List pages pre-attach ``_actual_seconds`` / ``_has_entries`` /
    # ``_has_assignees`` via projects.task_progress.enrich_tasks to
    # avoid per-task queries; the fallbacks query directly.

    @property
    def is_complete(self):
        return self.completed_at is not None

    @property
    def is_operational(self):
        """True when this task is a category of an operational
        project. ``_project_kind`` is pre-attached by
        task_progress.enrich_tasks; otherwise the FK is read (cached
        when select_related was used)."""
        kind = getattr(self, "_project_kind", None)
        if kind is None:
            kind = self.project.kind
        return kind == Project.Kind.OPERATIONAL

    @property
    def actual_seconds(self):
        cached = getattr(self, "_actual_seconds", None)
        if cached is not None:
            return cached
        now = timezone.now()
        total = 0.0
        for started, ended in self.time_entries.values_list(
            "started_at", "ended_at"
        ):
            total += max(((ended or now) - started).total_seconds(), 0)
        return total

    @property
    def actual_hours(self):
        return Decimal(str(self.actual_seconds)) / Decimal(3600)

    @property
    def has_entries(self):
        cached = getattr(self, "_has_entries", None)
        if cached is not None:
            return cached
        return self.time_entries.exists()

    @property
    def last_activity(self):
        """Latest entry end (now while a timer runs), or None."""
        if hasattr(self, "_last_activity"):
            return self._last_activity
        now = timezone.now()
        latest = None
        for ended in self.time_entries.values_list("ended_at", flat=True):
            activity = ended or now
            if latest is None or activity > latest:
                latest = activity
        return latest

    @property
    def has_assignees(self):
        cached = getattr(self, "_has_assignees", None)
        if cached is not None:
            return cached
        return self.assignees.exists()

    @property
    def derived_status(self):
        if self.is_complete:
            return self.DerivedStatus.COMPLETE
        if self.has_entries:
            return self.DerivedStatus.ON_PROGRESS
        if self.has_assignees:
            return self.DerivedStatus.ASSIGNED
        return self.DerivedStatus.NEW

    @property
    def derived_status_label(self):
        return self.DerivedStatus(self.derived_status).label

    @property
    def schedule_statuses(self):
        """List of ScheduleStatus values; empty for legacy tasks with
        no schedule fields and for operational categories (never
        On-track/Overrun/Overdue). Overrun and Overdue can both
        appear."""
        if self.is_operational:
            return []
        if not self.due_date and not self.estimated_hours:
            return []
        statuses = []
        if self.estimated_hours and self.actual_hours > self.estimated_hours:
            statuses.append(self.ScheduleStatus.OVERRUN)
        if self.due_date:
            if self.is_complete:
                # Lateness is judged by when the work actually
                # ended (last entry end), not by when someone
                # clicked mark-complete -- finishing 23:50 and
                # clicking complete at 00:02 is on time. Fall back
                # to the click time when the task has no entries.
                finished_at = self.last_activity or self.completed_at
                done_day = timezone.localtime(finished_at).date()
                overdue = done_day > self.due_date
            else:
                overdue = timezone.localdate() > self.due_date
            if overdue:
                statuses.append(self.ScheduleStatus.OVERDUE)
        if not statuses:
            statuses.append(self.ScheduleStatus.ON_TRACK)
        return statuses

    @property
    def schedule_status_labels(self):
        return [self.ScheduleStatus(s).label
                for s in self.schedule_statuses]

    @property
    def schedule_badges(self):
        return [
            {"key": s, "label": self.ScheduleStatus(s).label}
            for s in self.schedule_statuses
        ]

    @property
    def estimate_percent(self):
        """Actual as % of estimate (None without an estimate, and
        for operational categories)."""
        if not self.estimated_hours or self.is_operational:
            return None
        return round(float(self.actual_hours / self.estimated_hours * 100), 1)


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
