from datetime import datetime, time, timedelta

from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.models import Employee, UserProfile, WorkspaceSettings
from projects.models import Project, Tag, Task

# A timer running longer than this is flagged as probably forgotten
# (proposal §3.3). No auto-stop: flagging never destroys real data.
LONG_TIMER_THRESHOLD = timedelta(hours=12)


class TimeEntry(models.Model):
    """One stretch of working hours on a project/task.

    ``ended_at`` is null while the timer runs. Duration is always
    computed from the timestamps, never stored.
    """

    class Source(models.TextChoices):
        TIMER = "TIMER", _("Timer")
        MANUAL = "MANUAL", _("Manual")

    employee = models.ForeignKey(
        Employee, verbose_name=_("Employee"),
        on_delete=models.CASCADE, related_name="time_entries",
    )
    project = models.ForeignKey(
        Project, verbose_name=_("Project"),
        on_delete=models.PROTECT, related_name="time_entries",
    )
    task = models.ForeignKey(
        Task, verbose_name=_("Task"),
        null=True, blank=True,
        on_delete=models.SET_NULL, related_name="time_entries",
    )
    description = models.CharField(
        _("Description"), max_length=500, blank=True
    )
    started_at = models.DateTimeField(_("Started at"))
    ended_at = models.DateTimeField(_("Ended at"), null=True, blank=True)
    billable = models.BooleanField(_("Billable"), default=False)
    # Copied from the project rate at creation (proposal §3.5) so a
    # later rate change never rewrites history. Stored even while
    # rates are disabled; only ever displayed when rates are enabled.
    rate_snapshot = models.DecimalField(
        _("Rate snapshot"), max_digits=14, decimal_places=2,
        null=True, blank=True,
    )
    source = models.CharField(
        _("Source"), max_length=10, choices=Source.choices,
        default=Source.TIMER,
    )
    tags = models.ManyToManyField(
        Tag, verbose_name=_("Tags"), related_name="time_entries", blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-started_at"]
        verbose_name = _("Time entry")
        verbose_name_plural = _("Time entries")
        constraints = [
            # One running timer per employee, enforced by the database.
            models.UniqueConstraint(
                fields=["employee"],
                condition=Q(ended_at__isnull=True),
                name="uniq_one_running_entry_per_employee",
            ),
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True)
                | Q(ended_at__gt=models.F("started_at")),
                name="ck_entry_ended_after_started",
            ),
        ]
        indexes = [
            models.Index(fields=["employee", "started_at"]),
        ]

    def __str__(self):
        return f"{self.employee} · {self.project} · {self.started_at:%Y-%m-%d %H:%M}"

    @property
    def is_running(self):
        return self.ended_at is None

    def duration(self, now=None):
        end = self.ended_at or now or timezone.now()
        return max(end - self.started_at, timedelta(0))

    @property
    def is_long_running(self):
        """Forgot-to-stop flag: running longer than 12 hours."""
        return self.is_running and self.duration() > LONG_TIMER_THRESHOLD

    def is_locked(self, now=None):
        """Locked if the entry overlaps a SUBMITTED/APPROVED week, or
        (approval on with an effective date) any time before that
        Monday — grandfathered history (proposal §3.4). A running
        entry counts up to ``now``; stopping it is still always
        allowed (enforced in services.stop_timer, which never checks
        the lock)."""
        end = self.ended_at or now or timezone.now()
        return interval_is_locked(self.employee_id, self.started_at, end)

    def can_edit(self, employee, is_admin_actor=False):
        """Owner may edit unless locked; an admin may edit any entry,
        including locked ones (audited in the service layer)."""
        if is_admin_actor:
            return True
        if employee is None:
            return False
        profile = getattr(employee, "profile", None)
        if profile is not None and profile.role == UserProfile.Role.ADMIN:
            return True
        return self.employee_id == employee.pk and not self.is_locked()


def _monday(day):
    return day - timedelta(days=day.weekday())


def _week_bounds(monday):
    tz = timezone.get_current_timezone()
    start = datetime.combine(monday, time.min, tzinfo=tz)
    return start, start + timedelta(days=7)


def interval_is_locked(employee_id, started_at, ended_at):
    """True if [started_at, ended_at) touches a locked week for the
    employee: a SUBMITTED/APPROVED submission week, or grandfathered
    time before ``approval_effective_from`` while approval is on."""
    if ended_at is None:
        ended_at = timezone.now()
    if ended_at <= started_at:
        ended_at = started_at + timedelta(seconds=1)
    workspace = WorkspaceSettings.get_solo()
    if workspace.approval_enabled and workspace.approval_effective_from:
        # Grandfathered history locks, but the week in which approval
        # was toggled on stays editable (it just cannot be submitted)
        # so tracking is not frozen mid-week. Once the effective
        # Monday arrives, every pre-effective week is locked.
        cutoff = min(
            workspace.approval_effective_from,
            _monday(timezone.localdate()),
        )
        cutoff_start, _ = _week_bounds(cutoff)
        if started_at < cutoff_start:
            return True
    first_monday = _monday(timezone.localtime(started_at).date())
    last_monday = _monday(
        timezone.localtime(ended_at - timedelta(microseconds=1)).date()
    )
    return WeeklySubmission.objects.filter(
        employee_id=employee_id,
        week_start__gte=first_monday,
        week_start__lte=last_monday,
        status__in=[
            WeeklySubmission.Status.SUBMITTED,
            WeeklySubmission.Status.APPROVED,
        ],
    ).exists()


class WeeklySubmission(models.Model):
    """One employee-week approval record. Created lazily on first
    submit; no row means DRAFT (proposal §3.4)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", _("Draft")
        SUBMITTED = "SUBMITTED", _("Submitted")
        APPROVED = "APPROVED", _("Approved")
        REJECTED = "REJECTED", _("Rejected")

    employee = models.ForeignKey(
        Employee, verbose_name=_("Employee"),
        on_delete=models.CASCADE, related_name="weekly_submissions",
    )
    week_start = models.DateField(_("Week starting"))  # a Monday
    status = models.CharField(
        _("Status"), max_length=10, choices=Status.choices,
        default=Status.DRAFT,
    )
    submitted_at = models.DateTimeField(
        _("Submitted at"), null=True, blank=True
    )
    decided_by = models.ForeignKey(
        Employee, verbose_name=_("Decided by"),
        null=True, blank=True,
        on_delete=models.SET_NULL, related_name="decided_submissions",
    )
    decided_at = models.DateTimeField(
        _("Decided at"), null=True, blank=True
    )
    note = models.TextField(_("Note"), blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-week_start", "employee__name"]
        verbose_name = _("Weekly submission")
        verbose_name_plural = _("Weekly submissions")
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "week_start"],
                name="uniq_submission_per_employee_week",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "week_start"]),
        ]

    def __str__(self):
        return (
            f"{self.employee} · {self.week_start:%Y-%m-%d} · {self.status}"
        )

    @property
    def week_end(self):
        return self.week_start + timedelta(days=6)

    @property
    def is_locked_status(self):
        return self.status in (self.Status.SUBMITTED, self.Status.APPROVED)
