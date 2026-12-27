"""Default branding: winged-hourglass icon + "expertpath.id TimeVent".

With no uploaded logo, the sidebar brand, login page and favicon
use static/img/timevent-icon.svg (an SVG wrapper embedding the PNG,
so it stays a text file); an uploaded logo wins everywhere. The
workspace-settings preview shows the default icon with a note.
"""

import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from .models import UserProfile, WorkspaceSettings
from .tests import make_employee, make_user

User = get_user_model()
DEFAULT_ICON = "/static/img/timevent-icon.svg"


class DefaultBrandingTests(TestCase):
    def setUp(self):
        self.emp = make_employee("Member One", "member@example.com")
        self.user, self.profile = make_user(self.emp, "member1")
        self.client.force_login(self.user)

    def test_default_icon_sidebar_and_favicon(self):
        response = self.client.get(reverse("dashboard"))
        self.assertContains(
            response,
            f'<img class="brand-logo" src="{DEFAULT_ICON}" '
            'alt="" width="64" height="64">',
        )
        self.assertContains(
            response,
            f'<link rel="icon" href="{DEFAULT_ICON}" '
            'type="image/svg+xml">',
        )
        self.assertContains(
            response,
            '<span class="brand-title">expertpath.id TimeVent</span>',
        )
        self.assertContains(
            response, "<title>expertpath.id TimeVent</title>"
        )

    def test_uploaded_logo_overrides_icon_and_favicon(self):
        workspace = WorkspaceSettings.get_solo()
        workspace.logo = "logo/example.png"
        workspace.save()
        response = self.client.get(reverse("dashboard"))
        self.assertContains(
            response,
            f'<img class="brand-logo" src="{workspace.logo.url}"',
        )
        self.assertContains(
            response,
            f'<link rel="icon" href="{workspace.logo.url}" '
            'type="image/png">',
        )
        self.assertNotContains(response, DEFAULT_ICON)

    def test_login_page_default_icon_and_name(self):
        self.client.logout()
        response = self.client.get(reverse("login"))
        self.assertContains(response, f'src="{DEFAULT_ICON}"')
        self.assertContains(
            response,
            f'<link rel="icon" href="{DEFAULT_ICON}" '
            'type="image/svg+xml">',
        )
        self.assertContains(response, "expertpath.id TimeVent")

    def test_login_page_uploaded_logo_wins(self):
        workspace = WorkspaceSettings.get_solo()
        workspace.logo = "logo/example.png"
        workspace.save()
        self.client.logout()
        response = self.client.get(reverse("login"))
        self.assertContains(response, workspace.logo.url)
        self.assertNotContains(response, DEFAULT_ICON)


class UploadedLogoServingTests(TestCase):
    """The uploaded logo must serve with DEBUG off (production).

    Regression: media was only wired under DEBUG, so the live logo
    (imported settings pointing at media/logo/...) 404'd.
    """

    def test_media_served_with_debug_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            logo = Path(tmp) / "logo" / "example.png"
            logo.parent.mkdir(parents=True)
            logo.write_bytes(b"\x89PNG-fake")
            with override_settings(DEBUG=False, MEDIA_ROOT=tmp):
                response = self.client.get("/media/logo/example.png")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                b"".join(response.streaming_content), b"\x89PNG-fake"
            )


class SettingsPreviewTests(TestCase):
    def setUp(self):
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(
            self.admin_emp, "admin1", UserProfile.Role.ADMIN
        )
        self.client.force_login(self.admin)

    def test_preview_shows_default_icon_with_note(self):
        response = self.client.get(reverse("console_settings"))
        self.assertContains(response, 'id="logo-preview-box"')
        self.assertContains(response, f'src="{DEFAULT_ICON}"')
        self.assertContains(
            response, f'data-default="{DEFAULT_ICON}"'
        )
        self.assertContains(response, 'id="logo-default-note">')
        self.assertContains(response, "Default icon")

    def test_preview_uploaded_logo_hides_default_note(self):
        workspace = WorkspaceSettings.get_solo()
        workspace.logo = "logo/example.png"
        workspace.save()
        response = self.client.get(reverse("console_settings"))
        self.assertContains(response, workspace.logo.url)
        self.assertContains(
            response, 'id="logo-default-note" hidden>'
        )


class DefaultAppNameMigrationTests(TransactionTestCase):
    """0003 renames rows on the old default; custom names stay."""

    def _migrate(self, executor, target):
        executor.loader.build_graph()
        executor.migrate([("core", target)])

    def test_old_default_renamed_custom_kept(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        try:
            self._migrate(
                executor,
                "0002_workspacesettings_approval_effective_from",
            )
            old_apps = executor.loader.project_state(
                [("core",
                  "0002_workspacesettings_approval_effective_from")]
            ).apps
            OldSettings = old_apps.get_model(
                "core", "WorkspaceSettings"
            )
            # Singleton pk=1 on the old default name.
            OldSettings.objects.create(pk=1, app_name="TimeVent")
            self._migrate(executor, "0003_default_app_name")
            self.assertEqual(
                WorkspaceSettings.objects.get(pk=1).app_name,
                "expertpath.id TimeVent",
            )
            # A customised name survives the same migration.
            self._migrate(
                executor,
                "0002_workspacesettings_approval_effective_from",
            )
            OldSettings.objects.filter(pk=1).update(
                app_name="My Own Tracker"
            )
            self._migrate(executor, "0003_default_app_name")
            self.assertEqual(
                WorkspaceSettings.objects.get(pk=1).app_name,
                "My Own Tracker",
            )
        finally:
            self._migrate(executor, "0003_default_app_name")
