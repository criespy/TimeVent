"""Slice 3 approval tests: submit/lock/decide/toggle/reminders."""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog, UserProfile, WorkspaceSettings
from core.tests import PASSWORD, make_employee, make_user
from projects.models import Project, Task

from . import services
from .models import TimeEntry, WeeklySubmission
from .tests import at


class ApprovalBase(TestCase):
    def setUp(self):
        self.manager_emp = make_employee("Manager", "mgr@example.com")
        self.manager, _ = make_user(
            self.manager_emp, "manager", UserProfile.Role.MANAGER
        )
        self.other_manager_emp = make_employee(
            "OtherMgr", "omgr@example.com"
        )
        self.other_manager, _ = make_user(
            self.other_manager_emp, "othermgr", UserProfile.Role.MANAGER
        )
        self.member_emp = make_employee(
            "Member", "m@example.com", manager=self.manager_emp
        )
        self.member, self.member_profile = make_user(
            self.member_emp, "member"
        )
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(
            self.admin_emp, "admin1", UserProfile.Role.ADMIN
        )
        self.project = Project.objects.create(name="Alpha")
        self.project.members.add(
            self.member_emp, self.manager_emp, self.admin_emp
        )
        self.task = Task.objects.create(
            project=self.project, name="Alpha task"
        )
        today = timezone.localdate()
        self.this_monday = services.week_start(today)
        self.last_monday = self.this_monday - timedelta(days=7)
        self.monday = self.this_monday - timedelta(days=14)

    def entry(self, employee=None, monday=None, hour=9, hours=2):
        employee = employee or self.member_emp
        monday = monday or self.monday
        return services.create_manual_entry(
            employee, self.project,
            at(monday, hour), at(monday, hour + hours),
            task=self.task, description="work",
        )

    def submit(self, employee=None, monday=None):
        return services.submit_week(
            employee or self.member_emp, monday or self.monday
        )


class SubmitLockTests(ApprovalBase):
    def test_submit_locks_entries(self):
        entry = self.entry()
        row = self.submit()
        self.assertEqual(row.status, WeeklySubmission.Status.SUBMITTED)
        self.assertTrue(entry.is_locked())
        self.assertFalse(entry.can_edit(self.member_emp))
        with self.assertRaises(ValidationError):
            services.update_entry(
                self.member_emp, entry, self.project,
                at(self.monday, 9), at(self.monday, 12),
                task=self.task, description="work",
            )
        with self.assertRaises(ValidationError):
            services.delete_entry(self.member_emp, entry)
        with self.assertRaises(ValidationError):
            services.create_manual_entry(
                self.member_emp, self.project,
                at(self.monday + timedelta(days=1), 9),
                at(self.monday + timedelta(days=1), 10),
                task=self.task, description="locked",
            )
        self.assertTrue(
            AuditLog.objects.filter(action="submission.submit").exists()
        )

    def test_timer_start_refused_in_submitted_current_week_stop_ok(self):
        running = services.start_timer(
            self.member_emp, self.project, task=self.task,
            description="work",
        )
        row = services.submit_week(self.member_emp, self.this_monday)
        self.assertEqual(row.status, WeeklySubmission.Status.SUBMITTED)
        # Stopping a timer that started before the lock always works.
        stopped = services.stop_timer(self.member_emp)
        self.assertEqual(stopped.pk, running.pk)
        with self.assertRaises(ValidationError):
            services.start_timer(
                self.member_emp, self.project, task=self.task,
                description="again",
            )
        with self.assertRaises(ValidationError):
            services.continue_entry(self.member_emp, stopped)

    def test_switch_into_locked_week_refused_keeps_running(self):
        # Timer started before lock via backdated row, then submit.
        running = services.start_timer(
            self.member_emp, self.project, task=self.task,
            description="work",
        )
        services.submit_week(self.member_emp, self.this_monday)
        with self.assertRaises(ValidationError):
            services.start_timer(
                self.member_emp, self.project, task=self.task,
                description="switch",
            )
        running.refresh_from_db()
        self.assertTrue(running.is_running)

    def test_withdraw_reopens(self):
        entry = self.entry()
        self.submit()
        services.withdraw_week(self.member_emp, self.monday)
        self.assertFalse(entry.is_locked())
        services.update_entry(
            self.member_emp, entry, self.project,
            at(self.monday, 9), at(self.monday, 12),
            task=self.task, description="work",
        )
        self.assertTrue(
            AuditLog.objects.filter(action="submission.withdraw").exists()
        )

    def test_empty_and_future_week_blocked(self):
        with self.assertRaises(ValidationError):
            services.submit_week(self.member_emp, self.monday)
        future = self.this_monday + timedelta(days=7)
        TimeEntry.objects.create(
            employee=self.member_emp, project=self.project,
            started_at=at(future, 9), ended_at=at(future, 10),
        )
        with self.assertRaises(ValidationError):
            services.submit_week(
                self.member_emp, self.this_monday + timedelta(days=7)
            )

    def test_double_submit_blocked(self):
        self.entry()
        self.submit()
        with self.assertRaises(ValidationError):
            self.submit()


class DecideTests(ApprovalBase):
    def test_reject_reopens_and_resubmit_then_approve(self):
        entry = self.entry()
        row = self.submit()
        with self.assertRaises(ValidationError):  # note required
            services.decide_submission(
                self.manager_emp, row, approve=False, note=""
            )
        services.decide_submission(
            self.manager_emp, row, approve=False, note="Missing Friday"
        )
        self.assertFalse(entry.is_locked())
        row = self.submit()  # resubmit after rejection
        self.assertEqual(row.status, WeeklySubmission.Status.SUBMITTED)
        services.decide_submission(
            self.manager_emp, row, approve=True,
            actor_user=self.manager,
        )
        row.refresh_from_db()
        self.assertEqual(row.status, WeeklySubmission.Status.APPROVED)
        self.assertEqual(row.decided_by, self.manager_emp)
        self.assertTrue(entry.is_locked())
        # Manager cannot edit the member's approved entry either.
        with self.assertRaises(ValidationError):
            services.update_entry(
                self.manager_emp, entry, self.project,
                at(self.monday, 9), at(self.monday, 12),
                task=self.task, description="work",
                actor_user=self.manager,
            )

    def test_first_decision_wins(self):
        self.entry()
        row = self.submit()
        services.decide_submission(self.manager_emp, row, approve=True)
        with self.assertRaises(ValidationError):
            services.decide_submission(
                self.admin_emp, row, approve=False, note="late"
            )

    def test_manager_scope(self):
        self.entry()
        row = self.submit()
        self.assertIn(
            row, services.decidable_submissions(self.manager_emp)
        )
        self.assertNotIn(
            row, services.decidable_submissions(self.other_manager_emp)
        )
        with self.assertRaises(ValidationError):
            services.decide_submission(
                self.other_manager_emp, row, approve=True
            )
        # Views: other manager gets 403 on detail, member on queue.
        self.client.force_login(self.other_manager)
        self.assertEqual(
            self.client.get(
                reverse("approval_detail", args=[row.pk])
            ).status_code,
            403,
        )
        self.client.force_login(self.member)
        self.assertEqual(
            self.client.get(reverse("approvals")).status_code, 403
        )
        self.client.force_login(self.manager)
        response = self.client.get(reverse("approvals"))
        self.assertContains(response, "Member")
        response = self.client.get(
            reverse("approval_detail", args=[row.pk])
        )
        self.assertContains(response, "Alpha")

    def test_self_approval_routing(self):
        # Manager's own week: decided by admin, not themselves.
        self.entry(employee=self.manager_emp)
        row = services.submit_week(self.manager_emp, self.monday)
        self.assertFalse(
            services.can_decide(self.manager_emp, self.manager, row)
        )
        self.assertTrue(
            services.can_decide(self.admin_emp, self.admin, row)
        )
        # Admin with no manager may self-approve (audited).
        self.entry(employee=self.admin_emp)
        own = services.submit_week(self.admin_emp, self.monday)
        self.assertTrue(
            services.can_decide(self.admin_emp, self.admin, own)
        )
        services.decide_submission(
            self.admin_emp, own, approve=True, actor_user=self.admin
        )
        # Admin with a manager may not self-approve.
        self.admin_emp.manager = self.manager_emp
        self.admin_emp.save()
        self.entry(employee=self.admin_emp, monday=self.last_monday)
        own2 = services.submit_week(self.admin_emp, self.last_monday)
        self.assertFalse(
            services.can_decide(self.admin_emp, self.admin, own2)
        )
        self.assertTrue(
            services.can_decide(self.manager_emp, self.manager, own2)
        )


class AdminUnlockTests(ApprovalBase):
    def test_admin_unlock_and_edit_locked_audited(self):
        entry = self.entry()
        row = self.submit()
        services.decide_submission(self.manager_emp, row, approve=True)
        # Admin edits the locked entry (audited), member cannot.
        services.update_entry(
            self.admin_emp, entry, self.project,
            at(self.monday, 9), at(self.monday, 13),
            task=self.task, description="work",
            actor_user=self.admin,
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="entry.update_locked"
            ).exists()
        )
        with self.assertRaises(ValidationError):  # note required
            services.unlock_submission(self.admin_emp, row, note="")
        with self.assertRaises(ValidationError):  # manager cannot
            services.unlock_submission(
                self.manager_emp, row, note="please"
            )
        services.unlock_submission(
            self.admin_emp, row, note="Fixing hours",
            actor_user=self.admin,
        )
        row.refresh_from_db()
        self.assertEqual(row.status, WeeklySubmission.Status.DRAFT)
        self.assertFalse(entry.is_locked())
        self.assertTrue(
            AuditLog.objects.filter(action="submission.unlock").exists()
        )


class ToggleTests(ApprovalBase):
    def set_approval(self, enabled):
        workspace = WorkspaceSettings.get_solo()
        workspace.approval_enabled = enabled
        workspace.save()
        return workspace

    def test_approval_off_no_submit_no_queue_editable(self):
        self.set_approval(False)
        entry = self.entry()
        with self.assertRaises(ValidationError):
            self.submit()
        services.update_entry(
            self.member_emp, entry, self.project,
            at(self.monday, 9), at(self.monday, 12),
            task=self.task, description="work",
        )
        self.client.force_login(self.member)
        response = self.client.get(
            f"{reverse('timesheet')}?week={self.monday}"
        )
        self.assertNotContains(response, "Submit week")
        self.assertNotContains(response, "Status")
        self.client.force_login(self.manager)
        response = self.client.get(reverse("approvals"))
        self.assertRedirects(response, reverse("dashboard"))

    def test_pending_still_decidable_when_off_and_bulk_close(self):
        self.entry()
        row = self.submit()
        self.entry(monday=self.last_monday)
        row2 = services.submit_week(self.member_emp, self.last_monday)
        self.set_approval(False)
        # Queue still reachable while submissions are pending.
        self.client.force_login(self.manager)
        self.assertEqual(
            self.client.get(reverse("approvals")).status_code, 200
        )
        services.decide_submission(self.manager_emp, row, approve=True)
        # Bulk-close is admin-only.
        with self.assertRaises(ValidationError):
            services.bulk_close_submissions(self.manager_emp)
        count = services.bulk_close_submissions(
            self.admin_emp, actor_user=self.admin
        )
        self.assertEqual(count, 1)
        row2.refresh_from_db()
        self.assertEqual(row2.status, WeeklySubmission.Status.APPROVED)
        self.assertEqual(
            row2.note, "Closed by admin (approval disabled)"
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="submission.bulk_close"
            ).exists()
        )

    def test_toggle_on_grandfathers_history(self):
        old = self.entry()  # two weeks ago
        current = self.entry(monday=self.this_monday, hour=8, hours=1) \
            if timezone.localtime().hour >= 10 else None
        self.set_approval(False)
        # Admin toggles approval on via the settings page.
        self.client.force_login(self.admin)
        response = self.client.post(reverse("console_settings"), {
            "app_name": "TimeVent",
            "primary_colour": "#0b3d5c",
            "accent_colour": "#f2b705",
            "approval_enabled": "on",
            "default_language": "en",
        })
        self.assertRedirects(response, reverse("console_settings"))
        workspace = WorkspaceSettings.get_solo()
        next_monday = self.this_monday + timedelta(days=7)
        self.assertEqual(workspace.approval_effective_from, next_monday)
        audit = AuditLog.objects.filter(
            action="settings.update"
        ).latest("created_at")
        self.assertIn(
            f"approval effective from {next_monday:%Y-%m-%d}",
            audit.summary,
        )
        # History week: locked for member, editable for admin,
        # not submittable.
        self.assertTrue(old.is_locked())
        with self.assertRaises(ValidationError):
            services.update_entry(
                self.member_emp, old, self.project,
                at(self.monday, 9), at(self.monday, 12),
                task=self.task, description="work",
            )
        services.update_entry(
            self.admin_emp, old, self.project,
            at(self.monday, 9), at(self.monday, 12),
            task=self.task, description="work",
            actor_user=self.admin,
        )
        with self.assertRaises(ValidationError):
            self.submit()
        # Current week stays editable but cannot be submitted yet.
        if current is not None:
            self.assertFalse(current.is_locked())
        with self.assertRaises(ValidationError):
            services.submit_week(self.member_emp, self.this_monday)
        # Settings page shows the effective date.
        response = self.client.get(reverse("console_settings"))
        self.assertContains(response, str(next_monday))


class ViewFlowTests(ApprovalBase):
    def test_submit_confirm_and_withdraw_via_views(self):
        self.entry()
        self.client.force_login(self.member)
        response = self.client.get(
            f"{reverse('timesheet_submit')}?week={self.monday}"
        )
        self.assertContains(response, "Submit week for approval")
        self.assertContains(response, "no entries")  # empty-day warning
        response = self.client.post(
            reverse("timesheet_submit"), {"week": str(self.monday)}
        )
        self.assertRedirects(
            response, f"{reverse('timesheet')}?week={self.monday}"
        )
        self.assertEqual(
            services.week_status(self.member_emp, self.monday),
            WeeklySubmission.Status.SUBMITTED,
        )
        response = self.client.get(
            f"{reverse('timesheet')}?week={self.monday}"
        )
        self.assertContains(response, "Submitted")
        self.assertContains(response, "Withdraw submission")
        self.client.post(
            reverse("timesheet_withdraw"), {"week": str(self.monday)}
        )
        self.assertEqual(
            services.week_status(self.member_emp, self.monday),
            WeeklySubmission.Status.DRAFT,
        )

    def test_copy_last_week_rows(self):
        self.entry()  # project Alpha two weeks ago
        self.client.force_login(self.member)
        response = self.client.get(
            f"{reverse('timesheet')}?week={self.last_monday}"
        )
        self.assertEqual(response.context["rows"], [])
        response = self.client.get(
            f"{reverse('timesheet')}?week={self.last_monday}&copy=1"
        )
        self.assertEqual(len(response.context["rows"]), 1)
        self.assertEqual(
            response.context["rows"][0]["total_seconds"], 0
        )
        # Structure only: no entries were created.
        self.assertEqual(
            self.member_emp.time_entries.count(), 1
        )

    def test_reminders_on_dashboard(self):
        self.entry(monday=self.last_monday)
        self.client.force_login(self.member)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "has not been submitted")
        # Manager sees pending count after submit.
        services.submit_week(self.member_emp, self.last_monday)
        self.client.force_login(self.manager)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "waiting for your decision")
        # Rejected week reminds the member.
        row = services.submission_for(self.member_emp, self.last_monday)
        services.decide_submission(
            self.manager_emp, row, approve=False, note="Check Friday"
        )
        self.client.force_login(self.member)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "was rejected")
        self.assertContains(response, "Check Friday")

    def test_bahasa_approval_pages(self):
        self.entry()
        row = self.submit()
        self.member_profile.language = "id"
        self.member_profile.save()
        self.client.force_login(self.member)
        response = self.client.get(
            f"{reverse('timesheet')}?week={self.monday}"
        )
        self.assertContains(response, "Diajukan")  # Submitted
        self.assertContains(response, "Tarik pengajuan")
        manager_profile = self.manager.profile
        manager_profile.language = "id"
        manager_profile.save()
        self.client.force_login(self.manager)
        response = self.client.get(reverse("approvals"))
        self.assertContains(response, "Persetujuan")
        response = self.client.get(
            reverse("approval_detail", args=[row.pk])
        )
        self.assertContains(response, "Setujui")

    def test_approvals_requires_login(self):
        response = self.client.get(reverse("approvals"))
        self.assertRedirects(
            response, f"{reverse('login')}?next={reverse('approvals')}"
        )
