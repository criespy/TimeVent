from django import forms
from django.utils.translation import gettext_lazy as _

from .models import LeaveRequest, Skill, SkillCategory


class SkillCategoryForm(forms.ModelForm):
    class Meta:
        model = SkillCategory
        fields = ["name", "sort_order", "active"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "sort_order": forms.NumberInput(
                attrs={"class": "form-control"}
            ),
            "active": forms.CheckboxInput(
                attrs={"class": "form-check-input"}
            ),
        }


class SkillForm(forms.ModelForm):
    class Meta:
        model = Skill
        fields = ["category", "name", "description", "active"]
        widgets = {
            "category": forms.Select(attrs={"class": "form-select"}),
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "description": forms.TextInput(
                attrs={"class": "form-control"}
            ),
            "active": forms.CheckboxInput(
                attrs={"class": "form-check-input"}
            ),
        }


class LeaveRequestForm(forms.ModelForm):
    class Meta:
        model = LeaveRequest
        fields = ["leave_type", "start_date", "end_date", "reason"]
        widgets = {
            "leave_type": forms.Select(attrs={"class": "form-select"}),
            "start_date": forms.DateInput(
                attrs={"type": "date", "class": "form-control"}),
            "end_date": forms.DateInput(
                attrs={"type": "date", "class": "form-control"}),
            "reason": forms.TextInput(attrs={"class": "form-control"}),
        }

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_date"), cleaned.get("end_date")
        if start and end and end < start:
            self.add_error(
                "end_date", _("End date cannot be before start date."))
        return cleaned
