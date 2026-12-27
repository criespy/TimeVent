"""Slice 4: team monitoring, reports, export."""

import io
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile, WorkspaceSettings
from core.tests import make_employee, make_user
from projects.models import Project, Task

from . import services
from .models import TimeEntry

TZ = timezone.get_current_timezone()
# Fixed past week: Mon 2026-11-30 .. Sun 2026-12-06.
MONDAY = date(2026, 11, 30)
RANGE = {"preset": "custom", "from": "2026-11-30", "to": "2026-12-06"}


def at(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


class ReportsBase(TestCase):
    def setUp(self):
        self.manager_emp = make_employee("Manager", "mgr@example.com")
        self.manager, _ = make_user(
            self.manager_emp, "manager", UserProfile.Role.MANAGER
        )
        self.alice_emp = make_employee(
            "Alice", "alice@example.com", manager=self.manager_emp
        )
        self.alice, _ = make_user(self.alice_emp, "alice")
        self.bob_emp = make_employee(
            "Bob", "bob@example.com", manager=self.manager_emp
        )
        self.bob, _ = make_user(self.bob_emp, "bob")
        # Outsider reports to nobody / another manager.
        self.outsider_emp = make_employee("Outsider", "out@example.com")
        self.outsider, _ = make_user(self.outsider_emp, "outsider")
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(
            self.admin_emp, "admin1", UserProfile.Role.ADMIN
        )

        self.project = Project.objects.create(
            name="ERP Implementation", billable_default=True,
            hourly_rate=Decimal("100.00"),
            estimated_hours=Decimal("10.00"),
        )
        self.project.members.add(
            self.alice_emp, self.bob_emp, self.outsider_emp,
            self.manager_emp,
        )
        self.task_a = Task.objects.create(
            project=self.project, name="Configuration"
        )
        self.task_b = Task.objects.create(
            project=self.project, name="Training"
        )

        def entry(emp, task, day, start, end, desc="work"):
            return TimeEntry.objects.create(
                employee=emp, project=self.project, task=task,
                description=desc,
                started_at=at(day, start), ended_at=at(day, end),
                billable=True, rate_snapshot=Decimal("100.00"),
                source=TimeEntry.Source.MANUAL,
            )

        entry(self.alice_emp, self.task_a, MONDAY, 8, 12)          # 4h
        entry(self.alice_emp, self.task_b, MONDAY + timedelta(days=1),
              8, 10)                                               # 2h
        entry(self.bob_emp, self.task_a, MONDAY, 9, 12)            # 3h
        entry(self.outsider_emp, self.task_a, MONDAY, 8, 16)       # 8h
        entry(self.manager_emp, self.task_b, MONDAY, 8, 9)         # 1h


class TeamPageTests(ReportsBase):
    def test_member_forbidden(self):
        self.client.force_login(self.alice)
        self.assertEqual(
            self.client.get(reverse("team"), RANGE).status_code, 403
        )

    def test_manager_sees_only_direct_reports(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("team"), RANGE)
        self.assertEqual(response.status_code, 200)
        # Alice 6h + Bob 3h; outsider 8h and manager's own 1h excluded.
        self.assertEqual(response.context["total_seconds"], 9 * 3600)
        self.assertContains(response, "Configuration")
        self.assertContains(response, "Alice")
        self.assertNotContains(response, "Outsider")
        task_rows = {
            r["task_name"]: r for r in response.context["task_rows"]
        }
        self.assertEqual(task_rows["Configuration"]["seconds"], 7 * 3600)
        self.assertEqual(task_rows["Configuration"]["entries"], 2)
        self.assertEqual(
            dict(task_rows["Configuration"]["member_breakdown"]),
            {"Alice": 4 * 3600, "Bob": 3 * 3600},
        )
        self.assertEqual(task_rows["Training"]["seconds"], 2 * 3600)
        # Project progress: 9h of 10h estimate.
        progress = response.context["project_progress"]
        self.assertEqual(len(progress), 1)
        self.assertEqual(progress[0]["percent"], 90.0)
        # Whole-project task completion: 2 tasks, none complete.
        self.assertEqual(progress[0]["task_count"], 2)
        self.assertEqual(progress[0]["tasks_complete"], 0)
        self.assertEqual(progress[0]["tasks_percent"], 0.0)
        self.assertContains(
            response, "Tasks: 0/2 completed (0.0%)"
        )

    def test_team_project_progress_task_completion(self):
        Task.objects.create(
            project=self.project, name="Done",
            completed_at=timezone.now(),
        )
        # Archived tasks are excluded from the count.
        Task.objects.create(
            project=self.project, name="Archived done",
            completed_at=timezone.now(), archived=True,
        )
        self.client.force_login(self.manager)
        response = self.client.get(reverse("team"), RANGE)
        progress = response.context["project_progress"]
        self.assertEqual(progress[0]["task_count"], 3)
        self.assertEqual(progress[0]["tasks_complete"], 1)
        self.assertEqual(progress[0]["tasks_percent"], 33.3)
        self.assertContains(
            response, "Tasks: 1/3 completed (33.3%)"
        )

    def test_admin_sees_everyone(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("team"), RANGE)
        # 6 + 3 + 8 + 1 = 18h (admin has no own entries).
        self.assertEqual(response.context["total_seconds"], 18 * 3600)
        self.assertContains(response, "Outsider")

    def test_team_drilldown_filters_entries(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("team"), {**RANGE, "task": self.task_b.pk}
        )
        entries = response.context["recent_entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].employee, self.alice_emp)


class ReportsPageTests(ReportsBase):
    def test_member_reports_own_only(self):
        self.client.force_login(self.alice)
        response = self.client.get(
            reverse("reports"), {**RANGE, "type": "summary",
                                 "group": "member"}
        )
        self.assertEqual(response.context["total_seconds"], 6 * 3600)
        self.assertNotContains(response, "Bob")
        # Member filter outside scope is dropped, not honoured.
        response = self.client.get(
            reverse("reports"),
            {**RANGE, "member": self.bob_emp.pk},
        )
        self.assertEqual(response.context["total_seconds"], 6 * 3600)

    def test_manager_reports_own_plus_reports(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("reports"), RANGE)
        # Own 1h + Alice 6h + Bob 3h, outsider excluded.
        self.assertEqual(response.context["total_seconds"], 10 * 3600)

    def test_summary_and_weekly_totals(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("reports"), {**RANGE, "type": "summary",
                                 "group": "task"}
        )
        rows = {r["name"]: r for r in response.context["summary_rows"]}
        self.assertEqual(
            rows["ERP Implementation / Configuration"]["seconds"],
            15 * 3600,
        )
        self.assertEqual(
            rows["ERP Implementation / Training"]["seconds"], 3 * 3600
        )
        response = self.client.get(
            reverse("reports"), {**RANGE, "type": "weekly"}
        )
        weekly = {
            r["employee"].name: r
            for r in response.context["weekly_rows"]
            if r["week_start"] == MONDAY
        }
        self.assertEqual(weekly["Alice"]["days"][0], 4 * 3600)
        self.assertEqual(weekly["Alice"]["days"][1], 2 * 3600)
        self.assertEqual(weekly["Alice"]["seconds"], 6 * 3600)

    def test_date_boundary_clips_in_local_time(self):
        # Entry Sun 23:00 -> Mon 01:00 local: only 1h falls in range
        # starting Monday; an entry ending exactly at range start
        # contributes nothing.
        TimeEntry.objects.create(
            employee=self.alice_emp, project=self.project,
            task=self.task_a, description="night",
            started_at=at(MONDAY - timedelta(days=1), 23),
            ended_at=at(MONDAY, 1),
            source=TimeEntry.Source.MANUAL,
        )
        self.client.force_login(self.alice)
        response = self.client.get(reverse("reports"), RANGE)
        self.assertEqual(
            response.context["total_seconds"], 7 * 3600
        )


class ExportTests(ReportsBase):
    def export(self, user, **params):
        self.client.force_login(user)
        return self.client.get(
            reverse("reports_export"), {**RANGE, **params}
        )

    def test_csv_summary_rates_hidden_when_off(self):
        response = self.export(self.manager, type="summary",
                               group="project", format="csv")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8-sig")
        self.assertIn("ERP Implementation", body)
        self.assertIn("10:00", body)  # manager scope total
        self.assertNotIn("Amount", body)
        self.assertNotIn("1000", body)
        self.assertIn(
            "timevent-summary-2026-11-30_2026-12-06.csv",
            response["Content-Disposition"],
        )
        self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))

    def test_csv_amounts_when_rates_on_manager_only(self):
        workspace = WorkspaceSettings.get_solo()
        workspace.rates_enabled = True
        workspace.save()
        response = self.export(self.manager, type="summary",
                               group="project", format="csv")
        body = response.content.decode("utf-8-sig")
        self.assertIn("Amount", body)
        self.assertIn("1000.0", body)  # 10h x 100
        # Members never see amounts, even with rates on.
        response = self.export(self.alice, type="summary",
                               group="project", format="csv")
        body = response.content.decode("utf-8-sig")
        self.assertNotIn("Amount", body)

    def test_xlsx_detailed_valid(self):
        from openpyxl import load_workbook

        response = self.export(self.manager, type="detailed",
                               format="xlsx")
        self.assertEqual(response.status_code, 200)
        self.assertIn(".xlsx", response["Content-Disposition"])
        wb = load_workbook(io.BytesIO(response.content))
        ws = wb.active
        values = [
            [cell.value for cell in row] for row in ws.iter_rows()
        ]
        self.assertEqual(values[0][0], "Member")
        self.assertEqual(len(values), 1 + 4)  # mgr+alice x2+bob
        self.assertNotIn("Amount", values[0])

    def test_weekly_export(self):
        response = self.export(self.admin, type="weekly", format="csv")
        body = response.content.decode("utf-8-sig")
        self.assertIn("Week starting", body)
        self.assertIn("Alice,2026-11-30,04:00,02:00", body)
