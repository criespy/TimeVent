"""Self-service change password: new + retype, from user menu."""

from django.test import TestCase
from django.urls import reverse

from .models import AuditLog
from .tests import make_employee, make_user


class ChangePasswordTests(TestCase):
    def setUp(self):
        self.emp = make_employee("Member One", "member@example.com")
        self.user, self.profile = make_user(self.emp, "member1")
        self.client.force_login(self.user)
        self.url = reverse("change_password")

    def test_menu_link_and_form_fields(self):
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, f'href="{self.url}"')
        self.assertContains(response, "Change password")
        response = self.client.get(self.url)
        self.assertContains(response, 'name="new_password"')
        self.assertContains(response, 'name="confirm_password"')
        self.assertNotContains(response, 'name="old_password"')

    def test_change_keeps_session_and_audits(self):
        response = self.client.post(self.url, {
            "new_password": "N3w-Strong-Pass!",
            "confirm_password": "N3w-Strong-Pass!",
        })
        self.assertRedirects(response, reverse("dashboard"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("N3w-Strong-Pass!"))
        # Still signed in after the change.
        self.assertEqual(
            self.client.get(reverse("dashboard")).status_code, 200
        )
        self.assertTrue(
            AuditLog.objects.filter(action="password_change").exists()
        )

    def test_mismatch_rejected(self):
        old_hash = self.user.password
        response = self.client.post(self.url, {
            "new_password": "N3w-Strong-Pass!",
            "confirm_password": "different-pass!",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Passwords do not match.")
        self.user.refresh_from_db()
        self.assertEqual(self.user.password, old_hash)

    def test_weak_password_rejected(self):
        response = self.client.post(self.url, {
            "new_password": "12345678",
            "confirm_password": "12345678",
        })
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.check_password("12345678"))

    def test_login_required(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response.url)
