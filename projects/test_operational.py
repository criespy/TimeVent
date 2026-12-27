"""Operational project type: standing support work (IT Support)
whose tasks are reusable categories without a schedule."""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from core.tests import make_employee, make_user
from tracking.models import TimeEntry

from .forms import InlineTaskForm, ProjectForm, TaskForm
from .models import Project, Task

TODAY = timezone.localdate()
RANGE = {
    "preset": "custom",
    "from": (TODAY - timedelta(days=7)).isoformat(),
    "to": TODAY.isoformat(),
}


def add_entry(emp, project, task, hours, days_ago=1, description=""):
    start = timezone.now() - timedelta(days=days_ago, hours=hours)
    return TimeEntry.objects.create(
        employee=emp, project=project, task=task,
        description=description,
        started_at=start, ended_at=start + timedelta(hours=hours),
        source=TimeEntry.Source.MANUAL,
    )


class OperationalBase(TestCase):
    def setUp(self):
        self.manager_emp = make_employee("Manager", "mgr@example.com")
        self.manager, _ = make_user(
            self.manager_emp, "manager", UserProfile.Role.MANAGER
        )
        self.alice_emp = make_employee(
            "Alice", "alice@example.com", manager=self.manager_emp
        )
        self.alice, _ = make_user(self.alice_emp, "alice")
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(
            self.admin_emp, "admin1", UserProfile.Role.ADMIN
        )

        self.erp = Project.objects.create(
            name="ERP Implementation",
            estimated_hours=Decimal("100.00"),
        )
        self.erp.members.add(self.manager_emp, self.alice_emp)
        self.erp_task = Task.objects.create(
            project=self.erp, name="Configuration",
            start_date=TODAY - timedelta(days=10),
            due_date=TODAY + timedelta(days=10),
            estimated_hours=Decimal("10.00"),
        )
        self.erp_task.assignees.add(self.alice_emp)
        self.done_task = Task.objects.create(
            project=self.erp, name="Kickoff",
            start_date=TODAY - timedelta(days=10),
            due_date=TODAY - timedelta(days=5),
            estimated_hours=Decimal("2.00"),
            completed_at=timezone.now(), completed_by=self.alice_emp,
        )

        # Operational: no client, estimate = monthly cap.
        self.support = Project.objects.create(
            name="IT Support", kind=Project.Kind.OPERATIONAL,
            estimated_hours=Decimal("40.00"),
        )
        self.support.members.add(self.manager_emp, self.alice_emp)
        self.printer = Task.objects.create(
            project=self.support, name="Printer & hardware"
        )
        self.printer.assignees.add(self.alice_emp)
        self.helpdesk = Task.objects.create(
            project=self.support, name="User support"
        )
        self.helpdesk.assignees.add(self.alice_emp)
        add_entry(self.alice_emp, self.support, self.printer, 3,
                  description="Printer lt.2 paper jam")
        add_entry(self.alice_emp, self.erp, self.erp_task, 2)


class KindTests(OperationalBase):
    def test_default_kind_is_project(self):
        self.assertEqual(self.erp.kind, Project.Kind.PROJECT)
        self.assertFalse(self.erp.is_operational)
        self.assertTrue(self.support.is_operational)
        self.assertIsNone(self.support.client)

    def test_project_form_includes_kind(self):
        form = ProjectForm({
            "name": "Facilities", "kind": "OPERATIONAL",
            "colour": "#0b3d5c", "status": "ACTIVE",
        })
        self.assertTrue(form.is_valid(), form.errors)
        project = form.save()
        self.assertTrue(project.is_operational)
        self.assertIsNone(project.client)

    def test_console_create_operational_no_client(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("console_project_create"),
            {"name": "Facilities", "kind": "OPERATIONAL",
             "colour": "#0b3d5c", "status": "ACTIVE",
             "members": [self.alice_emp.pk]},
        )
        self.assertEqual(response.status_code, 302)
        project = Project.objects.get(name="Facilities")
        self.assertTrue(project.is_operational)
        # Badge in the console project list.
        response = self.client.get(reverse("console_project_list"))
        self.assertContains(response, "IT Support")
        self.assertContains(
            response, '<span class="badge bg-azure-lt">Operational</span>'
        )


class OperationalTaskFormTests(OperationalBase):
    def test_console_form_operational_schedule_optional(self):
        form = TaskForm({
            "project": self.support.pk, "name": "Network",
        })
        self.assertTrue(form.is_valid(), form.errors)
        task = form.save()
        self.assertIsNone(task.start_date)
        self.assertIsNone(task.due_date)
        self.assertIsNone(task.estimated_hours)

    def test_console_form_operational_partial_schedule_validated(self):
        # Filled-in values are still validated.
        form = TaskForm({
            "project": self.support.pk, "name": "Network",
            "start_date": "2026-12-10", "due_date": "2026-12-01",
        })
        self.assertFalse(form.is_valid())
        self.assertIn("due_date", form.errors)
        form = TaskForm({
            "project": self.support.pk, "name": "Network",
            "estimated_hours": "0",
        })
        self.assertFalse(form.is_valid())
        self.assertIn("estimated_hours", form.errors)

    def test_console_form_regular_schedule_still_required(self):
        for field in ("start_date", "due_date", "estimated_hours"):
            data = {
                "project": self.erp.pk, "name": "Design",
                "start_date": "2026-12-01", "due_date": "2026-12-31",
                "estimated_hours": "16",
            }
            del data[field]
            form = TaskForm(data)
            self.assertFalse(form.is_valid(), field)
            self.assertIn(field, form.errors)

    def test_console_post_create_category_without_schedule(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("console_task_create"),
            {"project": self.support.pk, "name": "Network",
             "assignees": [self.alice_emp.pk]},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Task.objects.filter(
            project=self.support, name="Network",
            start_date__isnull=True, due_date__isnull=True,
            estimated_hours__isnull=True,
        ).exists())

    def test_inline_form_operational_name_only(self):
        form = InlineTaskForm(
            {"name": "Account & access"}, project=self.support
        )
        self.assertTrue(form.is_valid(), form.errors)
        task = form.save_for_project(self.support)
        self.assertIsNone(task.due_date)

    def test_inline_post_operational_and_regular(self):
        self.client.force_login(self.manager)
        prefix = f"p{self.support.pk}-"
        response = self.client.post(
            reverse("project_task_add", args=[self.support.pk]),
            {prefix + "name": "Meeting",
             prefix + "assignees": [self.alice_emp.pk]},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Task.objects.filter(
            project=self.support, name="Meeting"
        ).exists())
        # Regular project inline still requires the schedule.
        prefix = f"p{self.erp.pk}-"
        response = self.client.post(
            reverse("project_task_add", args=[self.erp.pk]),
            {prefix + "name": "No Schedule",
             prefix + "assignees": [self.alice_emp.pk]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required.")
        self.assertFalse(Task.objects.filter(
            name="No Schedule"
        ).exists())


class OperationalBadgeAndCompletionTests(OperationalBase):
    def test_no_schedule_badges_even_past_due_and_over_estimate(self):
        task = Task.objects.create(
            project=self.support, name="Legacy category",
            start_date=TODAY - timedelta(days=30),
            due_date=TODAY - timedelta(days=1),
            estimated_hours=Decimal("1.00"),
        )
        add_entry(self.alice_emp, self.support, task, 5)
        task.refresh_from_db()
        self.assertEqual(task.schedule_statuses, [])
        self.assertEqual(task.schedule_status_labels, [])
        self.assertEqual(task.schedule_badges, [])
        self.assertIsNone(task.estimate_percent)
        # Derived status still works.
        self.assertEqual(
            task.derived_status, Task.DerivedStatus.ON_PROGRESS
        )
        self.assertEqual(
            self.helpdesk.derived_status, Task.DerivedStatus.ASSIGNED
        )

    def test_complete_and_reopen_rejected(self):
        for user in (self.alice, self.manager, self.admin):
            self.client.force_login(user)
            response = self.client.post(
                reverse("task_complete", args=[self.printer.pk])
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn(
                b"cannot be marked complete", response.content
            )
            response = self.client.post(
                reverse("task_reopen", args=[self.printer.pk])
            )
            self.assertEqual(response.status_code, 400)
        self.printer.refresh_from_db()
        self.assertFalse(self.printer.is_complete)

    def test_no_complete_button_on_operational_detail(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("project_detail", args=[self.support.pk])
        )
        self.assertContains(response, "Printer &amp; hardware")
        self.assertNotContains(response, "Mark complete")
        self.assertNotContains(response, "Reopen")


class OperationalDisplayTests(OperationalBase):
    def test_accordion_badge_no_tasks_completed_no_on_track(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("project_list"))
        self.assertContains(
            response, '<span class="badge bg-azure-lt">Operational</span>'
        )
        # Regular project keeps its completion line/bar...
        self.assertContains(response, "Tasks: 1/2 completed (50.0%)")
        # ...operational (2 categories, 0 complete) shows none.
        self.assertNotContains(response, "Tasks: 0/2 completed")
        # Hours bar for the monthly cap still renders.
        self.assertContains(response, "/ 40.00 hours (7.5%)")

    def test_detail_badge_no_tasks_completed_no_schedule_card(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("project_detail", args=[self.support.pk])
        )
        self.assertContains(
            response, '<span class="badge bg-azure-lt">Operational</span>'
        )
        self.assertNotContains(response, "completed (")
        # Badge markup (the header-filter dropdowns still list the
        # schedule options as plain <option> text).
        self.assertNotContains(
            response, 'bg-green-lt">On-track</span>'
        )
        self.assertNotContains(response, 'bg-red">Overdue</span>')
        self.assertNotContains(response, 'bg-red">Overrun</span>')
        # Regular detail keeps them.
        response = self.client.get(
            reverse("project_detail", args=[self.erp.pk])
        )
        self.assertContains(response, "Tasks: 1/2 completed (50.0%)")
        self.assertContains(response, "Schedule")

    def test_dashboard_cards(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "IT Support")
        self.assertContains(
            response, '<span class="badge bg-azure-lt">Operational</span>'
        )
        # Employee card lists the category with status, no schedule.
        self.assertContains(response, "Printer &amp; hardware")
        self.assertContains(response, "On Progress")
        # Only the regular ERP task offers Mark complete.
        self.assertEqual(
            response.content.decode().count("Mark complete"), 1
        )
        self.assertContains(response, "Tasks: 1/2 completed (50.0%)")
        self.assertNotContains(response, "Tasks: 0/2 completed")

    def test_team_and_reports_include_operational_hours(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("team"), RANGE)
        self.assertContains(response, "IT Support")
        self.assertContains(
            response, '<span class="badge bg-azure-lt">Operational</span>'
        )
        self.assertContains(response, "Printer &amp; hardware")
        self.assertNotContains(response, "Tasks: 0/2 completed")
        self.assertContains(response, "Tasks: 1/2 completed (50.0%)")

        response = self.client.get(
            reverse("reports"), {**RANGE, "group": "project"}
        )
        self.assertContains(response, "IT Support")
        response = self.client.get(
            reverse("reports"), {**RANGE, "group": "task"}
        )
        self.assertContains(
            response, "IT Support / Printer &amp; hardware"
        )
        # No schedule badges on the category row (badge markup;
        # filter dropdowns still list the options).
        self.assertNotContains(response, 'bg-red">Overdue</span>')
        self.assertNotContains(response, 'bg-red">Overrun</span>')
        # Only the regular ERP task is On-track.
        self.assertEqual(
            response.content.decode().count(
                'bg-green-lt">On-track</span>'
            ), 1
        )

        response = self.client.get(
            reverse("reports_export"),
            {**RANGE, "type": "summary", "group": "task",
             "format": "csv"},
        )
        body = response.content.decode("utf-8-sig")
        self.assertIn("IT Support / Printer & hardware", body)
