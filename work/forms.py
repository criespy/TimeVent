from django import forms
from django.utils.translation import gettext_lazy as _

from projects.models import Task

from .models import Milestone


class MilestoneForm(forms.ModelForm):
    class Meta:
        model = Milestone
        fields = ["name", "due_date", "description", "tasks"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "due_date": forms.DateInput(
                attrs={"type": "date", "class": "form-control"}),
            "description": forms.TextInput(
                attrs={"class": "form-control"}),
            "tasks": forms.SelectMultiple(
                attrs={"class": "form-select", "size": "4"}),
        }

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        if project is not None:
            self.fields["tasks"].queryset = Task.objects.filter(
                project=project, archived=False)
        self.fields["tasks"].required = False
        self.fields["tasks"].label = _("Linked tasks (optional)")
