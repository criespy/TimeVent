import re

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.utils.translation import gettext_lazy as _

from .models import (
    EmailSettings, Employee, Skill, SkillCategory, UserProfile,
    WorkspaceSettings,
)

User = get_user_model()
HEX_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")


class ColourMixin:
    def clean_colour_value(self, value):
        if not HEX_COLOUR.match(value or ""):
            raise forms.ValidationError(_("Use a hex colour like #0b3d5c."))
        return value.lower()


class EmployeeForm(forms.ModelForm):
    class Meta:
        model = Employee
        fields = [
            "name", "email", "department", "photo", "manager", "active",
        ]
        help_texts = {
            "photo": _(
                "Optional. Shown on team cards; initials are used "
                "when empty."
            ),
        }
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "department": forms.TextInput(attrs={"class": "form-control"}),
            "photo": forms.ClearableFileInput(
                attrs={"class": "form-control", "accept": "image/*"}
            ),
            "manager": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        qs = Employee.objects.filter(active=True)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        self.fields["manager"].queryset = qs
        self.fields["manager"].empty_label = _("— no manager —")


class CreateAccountForm(forms.Form):
    """Create auth user + profile atomically for an employee w/o account."""

    employee = forms.ModelChoiceField(
        label=_("Employee"), queryset=Employee.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    username = forms.CharField(
        label=_("Username"),
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    role = forms.ChoiceField(
        label=_("Role"), choices=UserProfile.Role.choices,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    language = forms.ChoiceField(
        label=_("Language"), choices=settings.LANGUAGES,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    password = forms.CharField(
        label=_("Password"), widget=forms.PasswordInput(
            attrs={"class": "form-control"}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = Employee.objects.filter(
            active=True, profile__isnull=True
        )

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError(_("That username is already taken."))
        return username

    def clean_password(self):
        validate_password(self.cleaned_data["password"])
        return self.cleaned_data["password"]


class LinkAccountForm(forms.Form):
    """Link an existing auth user (e.g. a superuser) to an employee."""

    user = forms.ModelChoiceField(
        label=_("Existing login user"), queryset=User.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    employee = forms.ModelChoiceField(
        label=_("Employee"), queryset=Employee.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    role = forms.ChoiceField(
        label=_("Role"), choices=UserProfile.Role.choices,
        initial=UserProfile.Role.ADMIN,
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = User.objects.filter(
            profile__isnull=True
        ).order_by("username")
        self.fields["employee"].queryset = Employee.objects.filter(
            active=True, profile__isnull=True
        )


class UserProfileForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ["role", "language", "theme"]
        widgets = {
            "role": forms.Select(attrs={"class": "form-select"}),
            "language": forms.Select(attrs={"class": "form-select"}),
            "theme": forms.Select(attrs={"class": "form-select"}),
        }


class WorkspaceSettingsForm(ColourMixin, forms.ModelForm):
    class Meta:
        model = WorkspaceSettings
        fields = [
            "app_name", "primary_colour", "accent_colour", "logo",
            "approval_enabled", "rates_enabled", "default_language",
        ]
        help_texts = {
            "primary_colour": _(
                "Buttons and primary highlights."
            ),
            "accent_colour": _(
                "Active menu item, hours progress bars, and the "
                "running-timer card edge."
            ),
        }
        widgets = {
            "app_name": forms.TextInput(attrs={"class": "form-control"}),
            "primary_colour": forms.TextInput(
                attrs={"class": "form-control", "type": "color"}
            ),
            "accent_colour": forms.TextInput(
                attrs={"class": "form-control", "type": "color"}
            ),
            "default_language": forms.Select(attrs={"class": "form-select"}),
            "logo": forms.ClearableFileInput(
                attrs={"class": "form-control", "accept": "image/*"}
            ),
        }

    def clean_primary_colour(self):
        return self.clean_colour_value(self.cleaned_data["primary_colour"])

    def clean_accent_colour(self):
        return self.clean_colour_value(self.cleaned_data["accent_colour"])

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if logo and getattr(logo, "size", 0) > 2 * 1024 * 1024:
            raise forms.ValidationError(_("Logo must be at most 2 MB."))
        return logo


class ChangePasswordForm(forms.Form):
    """Simple self-service password change: new + retype only."""

    new_password = forms.CharField(
        label=_("New password"),
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "autocomplete": "new-password"}
        ),
    )
    confirm_password = forms.CharField(
        label=_("Retype new password"),
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "autocomplete": "new-password"}
        ),
    )

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        new = cleaned.get("new_password")
        confirm = cleaned.get("confirm_password")
        if new and confirm and new != confirm:
            self.add_error(
                "confirm_password", _("Passwords do not match.")
            )
        elif new:
            validate_password(new, self.user)
        return cleaned

    def save(self):
        self.user.set_password(self.cleaned_data["new_password"])
        self.user.save(update_fields=["password"])
        return self.user


class EmailSettingsForm(forms.ModelForm):
    """SMTP settings; password blank-means-keep, never shown back."""

    password = forms.CharField(
        label=_("SMTP password"),
        required=False,
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "autocomplete": "new-password"},
            render_value=False,
        ),
        help_text=_("Leave blank to keep the saved password."),
    )

    class Meta:
        model = EmailSettings
        fields = [
            "enabled", "host", "port", "username", "password",
            "security", "from_email", "reply_to",
        ]
        widgets = {
            "host": forms.TextInput(attrs={"class": "form-control"}),
            "port": forms.NumberInput(attrs={"class": "form-control"}),
            "username": forms.TextInput(attrs={"class": "form-control"}),
            "security": forms.Select(attrs={"class": "form-select"}),
            "from_email": forms.EmailInput(
                attrs={"class": "form-control"}
            ),
            "reply_to": forms.EmailInput(attrs={"class": "form-control"}),
        }

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("enabled"):
            for field in ("host", "from_email"):
                if not cleaned.get(field):
                    self.add_error(
                        field,
                        _("Required when email is enabled."),
                    )
        return cleaned

    def save(self, commit=True):
        from .mailer import encrypt_password

        obj = super().save(commit=False)
        raw = self.cleaned_data.get("password")
        if raw:
            obj.password_encrypted = encrypt_password(raw)
        if commit:
            obj.save()
        return obj


class ForgotPasswordForm(forms.Form):
    username_or_email = forms.CharField(
        label=_("Username or email"),
        widget=forms.TextInput(
            attrs={"class": "form-control", "autocomplete": "username"}
        ),
    )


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
