"""Email validation status, reset by email, SMTP settings."""

import re
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import mailer
from .models import EmailSettings, Employee
from .tests import make_employee, make_user


def capture_mail():
    sent = []

    def fake(subject, body, to):
        sent.append((subject, body, to))
        return True, ""

    return sent, mock.patch.object(
        mailer, "send_app_email", side_effect=fake
    )


def link_from(body, fragment):
    match = re.search(r"https?://[^\s]+" + fragment + r"[^\s]*", body)
    return match.group(0).split("testserver", 1)[1]


class EmailValidationTests(TestCase):
    def setUp(self):
        self.emp = make_employee("Member One", "member@example.com")
        self.user, self.profile = make_user(self.emp, "member1")

    def test_starts_unverified_banner_and_status(self):
        self.assertFalse(self.profile.email_verified)
        self.client.force_login(self.user)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Not verified")
        self.assertContains(response, "Resend verification email")

    def test_verify_link_marks_verified(self):
        sent, patcher = capture_mail()
        with patcher:
            self.client.force_login(self.user)
            self.client.post(reverse("resend_verification"))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][2], "member@example.com")
        path = link_from(sent[0][1], "/verify-email/")
        self.client.logout()
        response = self.client.get(path)
        self.assertRedirects(response, reverse("login"))
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.email_verified)
        self.assertIsNotNone(self.profile.email_verified_at)

    def test_bad_token_rejected(self):
        response = self.client.get("/verify-email/not-a-token/")
        self.assertRedirects(response, reverse("login"))
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.email_verified)

    def test_email_change_drops_verification(self):
        self.profile.email_verified_at = timezone.now()
        self.profile.email_verified_for = "member@example.com"
        self.profile.save()
        self.assertTrue(self.profile.email_verified)
        self.emp.email = "new@example.com"
        self.emp.save()
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.email_verified)


class PasswordResetEmailTests(TestCase):
    def setUp(self):
        self.emp = make_employee("Member One", "member@example.com")
        self.user, self.profile = make_user(self.emp, "member1")

    def _verify(self):
        self.profile.email_verified_at = timezone.now()
        self.profile.email_verified_for = self.emp.email
        self.profile.save()

    def test_reset_only_for_verified_email(self):
        sent, patcher = capture_mail()
        with patcher:
            self.client.post(
                reverse("forgot_password"),
                {"username_or_email": "member1"},
            )
        self.assertEqual(sent, [])

    def test_reset_flow(self):
        self._verify()
        sent, patcher = capture_mail()
        with patcher:
            response = self.client.post(
                reverse("forgot_password"),
                {"username_or_email": "member@example.com"},
            )
        self.assertRedirects(response, reverse("login"))
        self.assertEqual(len(sent), 1)
        path = link_from(sent[0][1], "/reset-password/")
        response = self.client.post(path, {
            "new_password": "R3set-Strong-Pass!",
            "confirm_password": "R3set-Strong-Pass!",
        })
        self.assertRedirects(response, reverse("login"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("R3set-Strong-Pass!"))
        # Link is single-use: token dies with the password change.
        response = self.client.get(path)
        self.assertRedirects(response, reverse("forgot_password"))

    def test_unknown_account_same_response(self):
        sent, patcher = capture_mail()
        with patcher:
            response = self.client.post(
                reverse("forgot_password"),
                {"username_or_email": "nobody"},
                follow=True,
            )
        self.assertEqual(sent, [])
        self.assertContains(
            response, "If the account exists"
        )


class EmailSettingsTests(TestCase):
    def setUp(self):
        admin_emp = make_employee("Admin", "admin@example.com")
        self.admin, _ = make_user(
            admin_emp, "admin1", role="ADMIN"
        )
        member_emp = make_employee("Member", "m@example.com")
        self.member, _ = make_user(member_emp, "member1")
        self.url = reverse("console_email_settings")

    def test_admin_only(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_password_encrypted_blank_keeps(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, {
            "enabled": "on", "host": "mail.example.com", "port": 587,
            "username": "smtpuser", "password": "s3cret-smtp",
            "security": "STARTTLS",
            "from_email": "noreply@example.com", "reply_to": "",
        })
        cfg = EmailSettings.get_solo()
        self.assertTrue(cfg.configured)
        self.assertNotIn("s3cret-smtp", cfg.password_encrypted)
        self.assertEqual(
            mailer.decrypt_password(cfg.password_encrypted),
            "s3cret-smtp",
        )
        # Blank password on re-save keeps the stored one.
        self.client.post(self.url, {
            "enabled": "on", "host": "mail2.example.com", "port": 587,
            "username": "smtpuser", "password": "",
            "security": "STARTTLS",
            "from_email": "noreply@example.com", "reply_to": "",
        })
        cfg.refresh_from_db()
        self.assertEqual(cfg.host, "mail2.example.com")
        self.assertEqual(
            mailer.decrypt_password(cfg.password_encrypted),
            "s3cret-smtp",
        )
        # Password never rendered back.
        response = self.client.get(self.url)
        self.assertNotContains(response, "s3cret-smtp")

    def test_new_user_sends_verification(self):
        self.client.force_login(self.admin)
        employee = Employee.objects.create(
            name="New Person", email="new@example.com"
        )
        sent, patcher = capture_mail()
        with patcher:
            self.client.post(reverse("console_user_add"), {
                "form_kind": "create",
                "employee": employee.pk,
                "username": "newperson",
                "role": "MEMBER",
                "language": "en",
                "password": "Temp-Strong-1!",
            })
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][2], "new@example.com")
        self.assertIn("/verify-email/", sent[0][1])
