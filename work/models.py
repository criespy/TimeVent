"""Work management: milestones above tasks (Slice D).

Project/Task stay in `projects`; this app adds the planning layer.
"""

from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Milestone(models.Model):
    project = models.ForeignKey(
        "projects.Project", on_delete=models.CASCADE,
        related_name="milestones", verbose_name=_("project"),
    )
    name = models.CharField(_("name"), max_length=160)
    description = models.CharField(
        _("description"), max_length=255, blank=True)
    due_date = models.DateField(_("due date"))
    tasks = models.ManyToManyField(
        "projects.Task", blank=True, related_name="milestones",
        verbose_name=_("tasks"),
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        "core.Employee", on_delete=models.SET_NULL, null=True,
        blank=True, related_name="completed_milestones",
        verbose_name=_("completed by"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_date", "id"]
        verbose_name = _("Milestone")
        verbose_name_plural = _("Milestones")

    def __str__(self):
        return f"{self.project.name}: {self.name}"

    @property
    def is_complete(self):
        return self.completed_at is not None

    @property
    def is_overdue(self):
        return (not self.is_complete
                and self.due_date < timezone.localdate())

    @property
    def status_label(self):
        if self.is_complete:
            return _("Complete")
        if self.is_overdue:
            return _("Overdue")
        return _("Upcoming")

    @property
    def status_badge(self):
        if self.is_complete:
            return "bg-green"
        if self.is_overdue:
            return "bg-red"
        return "bg-blue"

    def task_progress(self):
        """(done, total) from linked tasks; complete = completed_at."""
        tasks = list(self.tasks.all())
        done = sum(1 for t in tasks if t.completed_at)
        return done, len(tasks)
