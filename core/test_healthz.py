"""Readiness probe + loopback ALLOWED_HOSTS for the healthcheck."""

from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse


class HealthzTests(TestCase):
    def test_healthz_ok_without_auth(self):
        response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok")

    def test_healthz_503_when_db_down(self):
        with mock.patch("core.views.connection") as conn:
            conn.cursor.side_effect = Exception("connection refused")
            response = self.client.get(reverse("healthz"))
        self.assertEqual(response.status_code, 503)

    def test_healthz_allows_loopback_host_header(self):
        # Container healthcheck hits 127.0.0.1 even when production
        # ALLOWED_HOSTS only lists the public domain.
        response = self.client.get(reverse("healthz"),
                                   HTTP_HOST="127.0.0.1")
        self.assertEqual(response.status_code, 200)


class AllowedHostsTests(SimpleTestCase):
    def test_loopback_always_allowed(self):
        self.assertIn("127.0.0.1", settings.ALLOWED_HOSTS)
        self.assertIn("localhost", settings.ALLOWED_HOSTS)
