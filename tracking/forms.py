from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django import forms
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from projects.models import Project, Tag, Task


class ProjectTaskFieldsMixin:
    """Project/task/tag choices restricted to assigned-only visibility.

    Templates render the selects manually (task options carry
    data-project for the dependent dropdown); these fields do the
    server-side validation.
    """

    def _setup_choices(self, employee):
        self.employee = employee
        self.fields["project"].queryset = (
            Project.objects.visible_to(employee).active()
        )
        self.fields["project"].empty_label = _("— choose project —")
        self.fields["task"].queryset = (
            Task.objects.visible_to(employee).active()
            .select_related("project")
        )
        self.fields["task"].empty_label = _("— no task —")
        self.fields["tags"].queryset = Tag.objects.filter(active=True)


class TimerStartForm(ProjectTaskFieldsMixin, forms.Form):
    description = forms.CharField(
        label=_("Description"), max_length=500, required=False,
        widget=forms.TextInput(attrs={
            "class": "form-control",
            "placeholder": _("What are you working on?"),
        }),
    )
    project = forms.ModelChoiceField(
        label=_("Project"), queryset=Project.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    task = forms.ModelChoiceField(
        label=_("Task"), queryset=Task.objects.none(), required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    tags = forms.ModelMultipleChoiceField(
        label=_("Tags"), queryset=Tag.objects.none(), required=False,
        widget=forms.SelectMultiple(attrs={"class": "form-select"}),
    )
    billable = forms.BooleanField(
        label=_("Billable"), required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def __init__(self, *args, employee=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._setup_choices(employee)


class ManualEntryForm(ProjectTaskFieldsMixin, forms.Form):
    """Add/edit an entry: start + end, or start + duration (hours,
    e.g. 1.5 or 1:30) instead of end."""

    description = forms.CharField(
        label=_("Description"), max_length=500, required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    project = forms.ModelChoiceField(
        label=_("Project"), queryset=Project.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    task = forms.ModelChoiceField(
        label=_("Task"), queryset=Task.objects.none(), required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    tags = forms.ModelMultipleChoiceField(
        label=_("Tags"), queryset=Tag.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    billable = forms.BooleanField(
        label=_("Billable"), required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    started_at = forms.DateTimeField(
        label=_("Start"),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
        widget=forms.DateTimeInput(
            attrs={"class": "form-control", "type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
    )
    ended_at = forms.DateTimeField(
        label=_("End"), required=False,
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
        widget=forms.DateTimeInput(
            attrs={"class": "form-control", "type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
        help_text=_("Leave empty for a running entry, or use duration."),
    )
    duration = forms.CharField(
        label=_("Duration"), required=False,
        widget=forms.TextInput(attrs={
            "class": "form-control", "placeholder": "1:30",
        }),
        help_text=_("Hours as 1.5 or 1:30, instead of an end time."),
    )

    def __init__(self, *args, employee=None, entry=None, **kwargs):
        # Unbound form (GET edit page): prefill every field from the
        # entry. args[0] is None when the view passes request.POST or
        # None, so test that, not just `not args`.
        if entry is not None and (not args or args[0] is None):
            duration = None
            if entry.ended_at:
                total_minutes = int(
                    (entry.ended_at - entry.started_at).total_seconds()
                ) // 60
                duration = (
                    f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"
                )
            kwargs.setdefault("initial", {
                "description": entry.description,
                "project": entry.project_id,
                "task": entry.task_id,
                "tags": list(entry.tags.values_list("pk", flat=True)),
                "billable": entry.billable,
                "started_at": timezone.localtime(entry.started_at),
                "ended_at": (
                    timezone.localtime(entry.ended_at)
                    if entry.ended_at else None
                ),
                "duration": duration,
            })
        super().__init__(*args, **kwargs)
        self._setup_choices(employee)
        # Editing an entry whose project was archived/unassigned since:
        # keep its current project/task selectable so other fields can
        # still be fixed; services re-validate on save.
        if entry is not None:
            # pk__in subquery, not queryset | queryset: visible_to()
            # is distinct() for non-admins and cannot be OR-combined.
            self.fields["project"].queryset = Project.objects.filter(
                models.Q(pk__in=self.fields["project"].queryset.values("pk"))
                | models.Q(pk=entry.project_id)
            )
            if entry.task_id:
                self.fields["task"].queryset = Task.objects.filter(
                    models.Q(
                        pk__in=self.fields["task"].queryset.values("pk")
                    )
                    | models.Q(pk=entry.task_id)
                ).select_related("project")

    def clean_duration(self):
        raw = (self.cleaned_data.get("duration") or "").strip()
        if not raw:
            return None
        try:
            if ":" in raw:
                hours, minutes = raw.split(":", 1)
                delta = timedelta(hours=int(hours), minutes=int(minutes))
            else:
                delta = timedelta(hours=float(Decimal(raw.replace(",", "."))))
        except (ValueError, InvalidOperation, OverflowError):
            raise forms.ValidationError(
                _("Enter duration as hours, e.g. 1.5 or 1:30.")
            )
        if delta <= timedelta(0):
            raise forms.ValidationError(_("Duration must be positive."))
        return delta

    def clean(self):
        cleaned = super().clean()
        started = cleaned.get("started_at")
        ended = cleaned.get("ended_at")
        duration = cleaned.get("duration")
        if started and duration and not ended:
            cleaned["ended_at"] = started + duration
        return cleaned
