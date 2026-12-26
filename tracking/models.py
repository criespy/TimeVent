from datetime import timedelta

from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.models import Employee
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

    def is_locked(self):
        """Week-locking hook for Slice 3 (approval).

        Slice 2 has no submissions yet, so nothing is locked. Slice 3
        plugs the weekly-submission status in here; services already
        refuse edits/deletes when this returns True.
        """
        return False

    def can_edit(self, employee):
        return (
            employee is not None
            and self.employee_id == employee.pk
            and not self.is_locked()
        )
