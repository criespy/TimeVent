from django import forms
from django.utils.translation import gettext_lazy as _

from core.forms import ColourMixin
from core.models import Employee

from .models import Client, Project, Tag, Task


class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = ["name", "active"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-control"})}


class ProjectForm(ColourMixin, forms.ModelForm):
    members = forms.ModelMultipleChoiceField(
        label=_("Assigned members"),
        queryset=Employee.objects.filter(active=True),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=_("Only assigned members can see and track this project."),
    )

    class Meta:
        model = Project
        fields = [
            "name", "client", "colour", "billable_default",
            "estimated_hours", "hourly_rate", "status",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "client": forms.Select(attrs={"class": "form-select"}),
            "colour": forms.TextInput(
                attrs={"class": "form-control", "type": "color"}
            ),
            "estimated_hours": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.25", "min": "0"}
            ),
            "hourly_rate": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01", "min": "0"}
            ),
            "status": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, rates_enabled=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not rates_enabled:
            # Rates hidden by default (D4): field absent, value untouched.
            self.fields.pop("hourly_rate")
        self.fields["client"].queryset = Client.objects.filter(active=True)
        self.fields["client"].empty_label = _("— internal (no client) —")
        if self.instance.pk:
            self.initial["members"] = list(
                self.instance.members.values_list("pk", flat=True)
            )

    def clean_colour(self):
        return self.clean_colour_value(self.cleaned_data["colour"])

    def save(self, commit=True):
        project = super().save(commit=commit)
        if commit:
            project.members.set(self.cleaned_data.get("members") or [])
        return project


class BulkAssignForm(forms.Form):
    members = forms.ModelMultipleChoiceField(
        label=_("Assigned members"),
        queryset=Employee.objects.filter(active=True),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )


class TaskForm(forms.ModelForm):
    assignees = forms.ModelMultipleChoiceField(
        label=_("Assignees"),
        queryset=Employee.objects.filter(active=True),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=_(
            "Leave empty to let any assigned project member track this task."
        ),
    )

    class Meta:
        model = Task
        fields = [
            "project", "name", "start_date", "due_date",
            "estimated_hours",
        ]
        widgets = {
            "project": forms.Select(attrs={"class": "form-select"}),
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "start_date": forms.DateInput(
                attrs={"class": "form-control", "type": "date"},
                format="%Y-%m-%d",
            ),
            "due_date": forms.DateInput(
                attrs={"class": "form-control", "type": "date"},
                format="%Y-%m-%d",
            ),
            "estimated_hours": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.25", "min": "0"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Schedule is required in the console even though the model
        # allows null (legacy tasks); editing one means filling it in.
        for name in ("start_date", "due_date", "estimated_hours"):
            self.fields[name].required = True
        if self.instance.pk:
            self.initial["assignees"] = list(
                self.instance.assignees.values_list("pk", flat=True)
            )

    def clean_estimated_hours(self):
        value = self.cleaned_data.get("estimated_hours")
        if value is not None and value <= 0:
            raise forms.ValidationError(
                _("Estimated hours must be more than zero.")
            )
        return value

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("start_date")
        due = cleaned.get("due_date")
        if start and due and due < start:
            self.add_error(
                "due_date", _("Due date cannot be before start date.")
            )
        return cleaned

    def save(self, commit=True):
        task = super().save(commit=commit)
        if commit:
            task.assignees.set(self.cleaned_data.get("assignees") or [])
        return task


class TagForm(ColourMixin, forms.ModelForm):
    class Meta:
        model = Tag
        fields = ["name", "colour", "active"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "colour": forms.TextInput(
                attrs={"class": "form-control", "type": "color"}
            ),
        }

    def clean_colour(self):
        return self.clean_colour_value(self.cleaned_data["colour"])


class InlineTaskForm(TaskForm):
    """TaskForm without the project field, for the inline add-task
    form at the bottom of each project accordion on /projects/.
    Same schedule validation as the console form."""

    assignees = forms.ModelMultipleChoiceField(
        label=_("Assignees"),
        queryset=Employee.objects.filter(active=True),
        required=False,
        widget=forms.SelectMultiple(
            attrs={"class": "form-select", "size": "3"}
        ),
        help_text=_(
            "Leave empty to let any assigned project member track this task."
        ),
    )

    class Meta(TaskForm.Meta):
        fields = ["name", "start_date", "due_date", "estimated_hours"]

    def save_for_project(self, project):
        task = forms.ModelForm.save(self, commit=False)
        task.project = project
        task.save()
        task.assignees.set(self.cleaned_data.get("assignees") or [])
        return task
