from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _


class Employee(models.Model):
    """Master person record. Name/email/department live here only."""

    name = models.CharField(_("Name"), max_length=200)
    email = models.EmailField(_("Email"), unique=True)
    department = models.CharField(_("Department"), max_length=200, blank=True)
    manager = models.ForeignKey(
        "self",
        verbose_name=_("Manager"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="direct_reports",
    )
    active = models.BooleanField(_("Active"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("Employee")
        verbose_name_plural = _("Employees")

    def __str__(self):
        return self.name

    @property
    def initials(self):
        """Avatar initials (no photo field): first letters of the
        first two name words, uppercased."""
        words = [w for w in self.name.split() if w]
        return "".join(w[0] for w in words[:2]).upper() or "?"

    def clean(self):
        if self.manager_id and self.pk and self.manager_id == self.pk:
            raise ValidationError(_("An employee cannot be their own manager."))
        # Reject manager cycles (A -> B -> A).
        seen = {self.pk} if self.pk else set()
        node = self.manager
        while node is not None:
            if node.pk in seen:
                raise ValidationError(_("Manager chain would form a cycle."))
            seen.add(node.pk)
            node = node.manager


class UserProfile(models.Model):
    """Login account linked 1-to-1 to one employee (PTW pattern)."""

    class Role(models.TextChoices):
        ADMIN = "ADMIN", _("Admin")
        MANAGER = "MANAGER", _("Manager")
        MEMBER = "MEMBER", _("Member")

    class LoginSource(models.TextChoices):
        LOCAL = "LOCAL", _("Local")
        LDAP = "LDAP", _("LDAP")

    class Theme(models.TextChoices):
        LIGHT = "light", _("Light")
        DARK = "dark", _("Dark")

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    employee = models.OneToOneField(
        Employee, on_delete=models.CASCADE, related_name="profile"
    )
    role = models.CharField(
        _("Role"), max_length=10, choices=Role.choices, default=Role.MEMBER
    )
    login_source = models.CharField(
        _("Login source"),
        max_length=10,
        choices=LoginSource.choices,
        default=LoginSource.LOCAL,
    )
    language = models.CharField(
        _("Language"), max_length=10, choices=settings.LANGUAGES, default="en"
    )
    theme = models.CharField(
        _("Theme"), max_length=10, choices=Theme.choices, default=Theme.LIGHT
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["employee__name"]
        verbose_name = _("User")
        verbose_name_plural = _("Users")

    def __str__(self):
        return f"{self.employee} ({self.role})"

    @property
    def is_admin(self):
        return self.role == self.Role.ADMIN

    @property
    def is_manager(self):
        return self.role in (self.Role.ADMIN, self.Role.MANAGER)


class WorkspaceSettings(models.Model):
    """Singleton (pk=1): branding + feature toggles."""

    app_name = models.CharField(
        _("App name"), max_length=100, default="expertpath.id TimeVent"
    )
    primary_colour = models.CharField(
        _("Primary colour"), max_length=7, default="#0b3d5c"
    )
    accent_colour = models.CharField(
        _("Accent colour"), max_length=7, default="#f2b705"
    )
    logo = models.ImageField(
        _("Logo"), upload_to="logo/", null=True, blank=True
    )
    approval_enabled = models.BooleanField(
        _("Weekly approval enabled"), default=True
    )
    # Monday from which approval applies after toggling it on
    # (proposal §3.4 grandfathering). Null = applies to all weeks
    # (fresh-install default; no grandfathering).
    approval_effective_from = models.DateField(
        _("Approval effective from"), null=True, blank=True
    )
    rates_enabled = models.BooleanField(_("Rates enabled"), default=False)
    default_language = models.CharField(
        _("Default language"),
        max_length=10,
        choices=settings.LANGUAGES,
        default="en",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Workspace settings")
        verbose_name_plural = _("Workspace settings")

    def __str__(self):
        return self.app_name

    @property
    def favicon_type(self):
        """MIME type for the logo-as-favicon link, '' if unknown."""
        if not self.logo:
            return ""
        ext = self.logo.name.rsplit(".", 1)[-1].lower()
        return {
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "gif": "image/gif",
            "webp": "image/webp",
            "svg": "image/svg+xml",
            "ico": "image/x-icon",
        }.get(ext, "")

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):  # singleton: never deleted
        pass

    @classmethod
    def get_solo(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj


class AuditLog(models.Model):
    actor_employee = models.ForeignKey(
        Employee,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_entries",
    )
    actor_username = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=50)
    object_repr = models.CharField(max_length=300, blank=True)
    summary = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("Audit log")
        verbose_name_plural = _("Audit log")

    def __str__(self):
        return f"{self.action} {self.object_repr}".strip()
