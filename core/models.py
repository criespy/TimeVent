from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _


class Employee(models.Model):
    """Master person record. Name/email/department live here only."""

    name = models.CharField(_("Name"), max_length=200)
    email = models.EmailField(_("Email"), unique=True)
    department = models.CharField(_("Department"), max_length=200, blank=True)
    photo = models.ImageField(
        _("Photo"), upload_to="employee_photos/", blank=True, null=True
    )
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
        """Avatar initials (when no photo): first letters of the
        first two name words, uppercased."""
        words = [w for w in self.name.split() if w]
        return "".join(w[0] for w in words[:2]).upper() or "?"

    @property
    def avatar_colour(self):
        """Stable initials-avatar background from the name, so the
        same person always gets the same colour."""
        palette = [
            "#0b3d5c", "#206bc4", "#7048b6", "#0ca678",
            "#e8590c", "#d6336c", "#1098ad", "#5f3dc4",
        ]
        seed = sum(self.name.encode("utf-8"))
        return palette[seed % len(palette)]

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
    # Email validation: verified_for records WHICH address was
    # verified, so changing the employee email automatically drops
    # the status back to not-verified until the new address confirms.
    email_verified_at = models.DateTimeField(
        _("Email verified at"), null=True, blank=True
    )
    email_verified_for = models.EmailField(
        _("Email verified for"), blank=True, default=""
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

    @property
    def email_verified(self):
        return bool(
            self.email_verified_at
            and self.email_verified_for.lower()
            == self.employee.email.lower()
        )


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


class EmailSettings(models.Model):
    """Singleton (pk=1): SMTP server settings, edited in Console.

    The password is stored Fernet-encrypted (key derived from
    SECRET_KEY, see core.mailer), never rendered back.
    """

    class Security(models.TextChoices):
        STARTTLS = "STARTTLS", _("STARTTLS")
        SSL = "SSL", _("SSL")
        NONE = "NONE", _("None")

    enabled = models.BooleanField(_("Email enabled"), default=False)
    host = models.CharField(_("SMTP host"), max_length=200, blank=True)
    port = models.PositiveIntegerField(_("SMTP port"), default=587)
    username = models.CharField(
        _("SMTP username"), max_length=200, blank=True
    )
    password_encrypted = models.TextField(blank=True, default="")
    security = models.CharField(
        _("Security"), max_length=10, choices=Security.choices,
        default=Security.STARTTLS,
    )
    from_email = models.EmailField(_("Sender address"), blank=True)
    reply_to = models.EmailField(_("Reply-To"), blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Email settings")
        verbose_name_plural = _("Email settings")

    def __str__(self):
        return self.host or "Email settings"

    @property
    def configured(self):
        return bool(self.enabled and self.host and self.from_email)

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


class SkillCategory(models.Model):
    """Grouping for skills (Programming, Infrastructure, ...)."""

    name = models.CharField(_("Name"), max_length=120, unique=True)
    sort_order = models.PositiveIntegerField(_("Sort order"), default=0)
    active = models.BooleanField(_("Active"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name = _("Skill category")
        verbose_name_plural = _("Skill categories")

    def __str__(self):
        return self.name


class Skill(models.Model):
    category = models.ForeignKey(
        SkillCategory,
        verbose_name=_("Category"),
        on_delete=models.CASCADE,
        related_name="skills",
    )
    name = models.CharField(_("Name"), max_length=160)
    description = models.CharField(
        _("Description"), max_length=300, blank=True
    )
    active = models.BooleanField(_("Active"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category__sort_order", "category__name", "name"]
        verbose_name = _("Skill")
        verbose_name_plural = _("Skills")
        constraints = [
            models.UniqueConstraint(
                fields=["category", "name"],
                name="unique_skill_name_per_category",
            )
        ]

    def __str__(self):
        return f"{self.category.name} / {self.name}"


class EmployeeSkill(models.Model):
    """One employee's assessed score (1-5) for one skill."""

    class Score(models.IntegerChoices):
        BEGINNER = 1, _("1 · Beginner")
        BASIC = 2, _("2 · Basic")
        INTERMEDIATE = 3, _("3 · Intermediate")
        ADVANCED = 4, _("4 · Advanced")
        EXPERT = 5, _("5 · Expert")

    employee = models.ForeignKey(
        Employee,
        verbose_name=_("Employee"),
        on_delete=models.CASCADE,
        related_name="employee_skills",
    )
    skill = models.ForeignKey(
        Skill,
        verbose_name=_("Skill"),
        on_delete=models.CASCADE,
        related_name="employee_skills",
    )
    score = models.PositiveSmallIntegerField(
        _("Score"), choices=Score.choices
    )
    note = models.CharField(_("Note"), max_length=300, blank=True)
    assessed_by = models.ForeignKey(
        Employee,
        verbose_name=_("Assessed by"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="skill_assessments",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-score", "skill__name"]
        verbose_name = _("Employee skill")
        verbose_name_plural = _("Employee skills")
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "skill"],
                name="unique_employee_skill",
            ),
            models.CheckConstraint(
                condition=models.Q(score__gte=1, score__lte=5),
                name="employee_skill_score_1_to_5",
            ),
        ]

    def __str__(self):
        return f"{self.employee.name}: {self.skill.name} {self.score}"

    @property
    def score_label(self):
        return self.Score(self.score).label
