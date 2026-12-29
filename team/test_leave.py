"""Leave requests: submit, overlap, manager decision, cancel."""

from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from core.tests import make_employee, make_user

from .models import LeaveRequest


class LeaveTests(TestCase):
    def setUp(self):
        self.manager_emp = make_employee("Manager", "m@example.com")
        self.manager, _ = make_user(
            self.manager_emp, "manager", UserProfile.Role.MANAGER)
        self.alice_emp = make_employee(
            "Alice", "alice@example.com", manager=self.manager_emp)
        self.alice, _ = make_user(self.alice_emp, "alice")
        self.bob_emp = make_employee("Bob", "bob@example.com")
        self.bob, _ = make_user(self.bob_emp, "bob")
        self.today = timezone.localdate()

    def _request(self, start_offset=7, days=2):
        start = self.today + timedelta(days=start_offset)
        return self.client.post(reverse("leave_create"), {
            "leave_type": "ANNUAL",
            "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=days)).isoformat(),
            "reason": "Family",
        })

    def test_submit_and_manager_approves(self):
        self.client.force_login(self.alice)
        self._request()
        leave = LeaveRequest.objects.get()
        self.assertEqual(leave.status, "PENDING")
        self.client.force_login(self.manager)
        response = self.client.get(reverse("leave_list"))
        self.assertContains(response, "Alice")
        self.client.post(reverse("leave_decide", args=[leave.pk]),
                         {"decision": "approve"})
        leave.refresh_from_db()
        self.assertEqual(leave.status, "APPROVED")
        self.assertEqual(leave.decided_by, self.manager_emp)

    def test_overlap_refused(self):
        self.client.force_login(self.alice)
        self._request()
        self._request(start_offset=8)
        self.assertEqual(LeaveRequest.objects.count(), 1)

    def test_outsider_cannot_decide(self):
        self.client.force_login(self.alice)
        self._request()
        leave = LeaveRequest.objects.get()
        self.client.force_login(self.bob)
        response = self.client.post(
            reverse("leave_decide", args=[leave.pk]),
            {"decision": "approve"})
        self.assertEqual(response.status_code, 403)
        leave.refresh_from_db()
        self.assertEqual(leave.status, "PENDING")

    def test_cancel_own(self):
        self.client.force_login(self.alice)
        self._request()
        leave = LeaveRequest.objects.get()
        self.client.post(reverse("leave_cancel", args=[leave.pk]))
        leave.refresh_from_db()
        self.assertEqual(leave.status, "CANCELLED")

    def test_working_days_skips_weekend(self):
        # 2026-12-25 is a Friday; Fri-Mon = 2 working days.
        leave = LeaveRequest(
            employee=self.alice_emp, start_date=date(2026, 12, 25),
            end_date=date(2026, 12, 28))
        self.assertEqual(leave.working_days, 2)


class LeaveSelfApproveTests(TestCase):
    def test_admin_without_manager_sees_own_in_queue(self):
        admin_emp = make_employee("Admin", "a@example.com")
        admin, _ = make_user(admin_emp, "admin1",
                             UserProfile.Role.ADMIN)
        self.client.force_login(admin)
        today = timezone.localdate()
        LeaveRequest.objects.create(
            employee=admin_emp, start_date=today + timedelta(days=3),
            end_date=today + timedelta(days=4))
        response = self.client.get(reverse("leave_list"))
        self.assertContains(response, "Waiting for your decision")
        self.assertContains(response, "Approve")
