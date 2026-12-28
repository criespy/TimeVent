"""Task schedule, derived status, schedule badges, complete/reopen,
manager dashboard cards."""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog, UserProfile
from core.tests import make_employee, make_user
from tracking.forms import TimerStartForm
from tracking.models import TimeEntry

from .forms import TaskForm
from .models import Project, Task

TODAY = timezone.localdate()


def make_task(project, name="Task", **kwargs):
    kwargs.setdefault("start_date", TODAY - timedelta(days=10))
    kwargs.setdefault("due_date", TODAY + timedelta(days=10))
    kwargs.setdefault("estimated_hours", Decimal("10.00"))
    return Task.objects.create(project=project, name=name, **kwargs)


def add_entry(emp, project, task, hours, days_ago=1):
    start = timezone.now() - timedelta(days=days_ago, hours=hours)
    return TimeEntry.objects.create(
        employee=emp, project=project, task=task,
        started_at=start, ended_at=start + timedelta(hours=hours),
        source=TimeEntry.Source.MANUAL,
    )


class ScheduleBase(TestCase):
    def setUp(self):
        self.manager_emp = make_employee("Manager", "mgr@example.com")
        self.manager, _ = make_user(
            self.manager_emp, "manager", UserProfile.Role.MANAGER
        )
        self.alice_emp = make_employee(
            "Alice", "alice@example.com", manager=self.manager_emp,
            department="Consulting",
        )
        self.alice, _ = make_user(self.alice_emp, "alice")
        self.bob_emp = make_employee(
            "Bob", "bob@example.com", manager=self.manager_emp
        )
        self.bob, _ = make_user(self.bob_emp, "bob")
        self.outsider_emp = make_employee("Outsider", "out@example.com")
        self.outsider, _ = make_user(self.outsider_emp, "outsider")
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(
            self.admin_emp, "admin1", UserProfile.Role.ADMIN
        )
        self.project = Project.objects.create(
            name="ERP Implementation",
            estimated_hours=Decimal("100.00"),
        )
        self.project.members.add(
            self.alice_emp, self.bob_emp, self.outsider_emp,
            self.manager_emp,
        )


class DerivedStatusTests(ScheduleBase):
    def test_all_four_statuses_and_precedence(self):
        new = make_task(self.project, "New task")
        self.assertEqual(new.derived_status, Task.DerivedStatus.NEW)
        self.assertEqual(str(new.derived_status_label), "New")

        assigned = make_task(self.project, "Assigned task")
        assigned.assignees.add(self.alice_emp)
        self.assertEqual(
            assigned.derived_status, Task.DerivedStatus.ASSIGNED
        )

        # Entries beat Assigned.
        add_entry(self.alice_emp, self.project, assigned, 2)
        self.assertEqual(
            assigned.derived_status, Task.DerivedStatus.ON_PROGRESS
        )
        self.assertEqual(
            str(assigned.derived_status_label), "On Progress"
        )

        # Complete beats On Progress.
        assigned.completed_at = timezone.now()
        assigned.save(update_fields=["completed_at"])
        self.assertEqual(
            assigned.derived_status, Task.DerivedStatus.COMPLETE
        )

    def test_manual_entry_starts_progress(self):
        task = make_task(self.project)
        task.assignees.add(self.alice_emp)
        entry = add_entry(self.alice_emp, self.project, task, 1)
        self.assertEqual(entry.source, TimeEntry.Source.MANUAL)
        self.assertEqual(
            task.derived_status, Task.DerivedStatus.ON_PROGRESS
        )


class ScheduleBadgeTests(ScheduleBase):
    def badges(self, task):
        return [str(s) for s in task.schedule_statuses]

    def test_on_track(self):
        task = make_task(self.project)
        task.assignees.add(self.alice_emp)
        add_entry(self.alice_emp, self.project, task, 5)
        self.assertEqual(self.badges(task), ["ON_TRACK"])

    def test_overrun_only(self):
        task = make_task(self.project, estimated_hours=Decimal("4"))
        add_entry(self.alice_emp, self.project, task, 5)
        self.assertEqual(self.badges(task), ["OVERRUN"])

    def test_overdue_only(self):
        task = make_task(
            self.project, due_date=TODAY - timedelta(days=1)
        )
        self.assertEqual(self.badges(task), ["OVERDUE"])

    def test_overrun_and_overdue_together(self):
        task = make_task(
            self.project, due_date=TODAY - timedelta(days=1),
            estimated_hours=Decimal("4"),
        )
        add_entry(self.alice_emp, self.project, task, 5)
        self.assertEqual(
            set(self.badges(task)), {"OVERRUN", "OVERDUE"}
        )

    def test_due_today_not_overdue(self):
        task = make_task(self.project, due_date=TODAY)
        self.assertEqual(self.badges(task), ["ON_TRACK"])

    def test_complete_late_stays_overdue(self):
        task = make_task(
            self.project, due_date=TODAY - timedelta(days=3)
        )
        task.completed_at = timezone.now()
        task.save(update_fields=["completed_at"])
        self.assertEqual(self.badges(task), ["OVERDUE"])

    def test_complete_click_after_due_but_work_ended_on_time(self):
        # Work ended before the due date; the mark-complete click
        # came after it. Lateness follows the last entry end.
        task = make_task(
            self.project, due_date=TODAY - timedelta(days=1)
        )
        add_entry(self.alice_emp, self.project, task, 2, days_ago=2)
        task.completed_at = timezone.now()
        task.save(update_fields=["completed_at"])
        self.assertEqual(self.badges(task), ["ON_TRACK"])

    def test_work_ended_late_stays_overdue(self):
        task = make_task(
            self.project, due_date=TODAY - timedelta(days=3)
        )
        add_entry(self.alice_emp, self.project, task, 2, days_ago=1)
        task.completed_at = timezone.now()
        task.save(update_fields=["completed_at"])
        self.assertEqual(self.badges(task), ["OVERDUE"])

    def test_complete_on_time_on_track(self):
        task = make_task(self.project)
        task.completed_at = timezone.now()
        task.save(update_fields=["completed_at"])
        self.assertEqual(self.badges(task), ["ON_TRACK"])

    def test_legacy_task_no_badge(self):
        task = Task.objects.create(project=self.project, name="Legacy")
        self.assertEqual(task.schedule_statuses, [])
        self.assertIsNone(task.estimate_percent)

    def test_running_entry_counts_toward_overrun(self):
        task = make_task(self.project, estimated_hours=Decimal("1"))
        TimeEntry.objects.create(
            employee=self.alice_emp, project=self.project, task=task,
            started_at=timezone.now() - timedelta(hours=2),
            ended_at=None,
        )
        self.assertIn("OVERRUN", self.badges(task))


class TaskFormTests(ScheduleBase):
    def form_data(self, **over):
        data = {
            "project": self.project.pk, "name": "Design",
            "start_date": "2026-12-01", "due_date": "2026-12-31",
            "estimated_hours": "16",
        }
        data.update(over)
        return data

    def test_schedule_required(self):
        for field in ("start_date", "due_date", "estimated_hours"):
            data = self.form_data()
            del data[field]
            form = TaskForm(data)
            self.assertFalse(form.is_valid(), field)
            self.assertIn(field, form.errors)

    def test_due_before_start_rejected(self):
        form = TaskForm(self.form_data(due_date="2026-11-30"))
        self.assertFalse(form.is_valid())
        self.assertIn("due_date", form.errors)

    def test_estimate_must_be_positive(self):
        for value in ("0", "-5"):
            form = TaskForm(self.form_data(estimated_hours=value))
            self.assertFalse(form.is_valid(), value)
            self.assertIn("estimated_hours", form.errors)

    def test_valid_form_saves_schedule(self):
        form = TaskForm(self.form_data())
        self.assertTrue(form.is_valid(), form.errors)
        task = form.save()
        self.assertEqual(task.estimated_hours, Decimal("16.00"))
        self.assertEqual(task.due_date.isoformat(), "2026-12-31")


class CompleteReopenTests(ScheduleBase):
    def setUp(self):
        super().setUp()
        self.task = make_task(self.project, "Config")
        self.task.assignees.add(self.alice_emp)

    def complete(self, user):
        self.client.force_login(user)
        return self.client.post(
            reverse("task_complete", args=[self.task.pk])
        )

    def reopen(self, user):
        self.client.force_login(user)
        return self.client.post(
            reverse("task_reopen", args=[self.task.pk])
        )

    def test_assignee_can_complete_audited(self):
        response = self.complete(self.alice)
        self.assertEqual(response.status_code, 302)
        self.task.refresh_from_db()
        self.assertTrue(self.task.is_complete)
        self.assertEqual(self.task.completed_by, self.alice_emp)
        self.assertTrue(
            AuditLog.objects.filter(action="task.complete").exists()
        )

    def test_unrelated_member_cannot_complete(self):
        response = self.complete(self.outsider)
        self.assertEqual(response.status_code, 403)
        self.task.refresh_from_db()
        self.assertFalse(self.task.is_complete)

    def test_manager_and_admin_can_complete(self):
        self.assertEqual(self.complete(self.manager).status_code, 302)
        self.task.refresh_from_db()
        self.assertTrue(self.task.is_complete)

    def test_assignee_cannot_reopen_manager_can(self):
        self.complete(self.alice)
        self.assertEqual(self.reopen(self.alice).status_code, 403)
        self.task.refresh_from_db()
        self.assertTrue(self.task.is_complete)
        self.assertEqual(self.reopen(self.manager).status_code, 302)
        self.task.refresh_from_db()
        self.assertFalse(self.task.is_complete)
        self.assertIsNone(self.task.completed_by)
        self.assertTrue(
            AuditLog.objects.filter(action="task.reopen").exists()
        )

    def test_admin_can_reopen(self):
        self.complete(self.alice)
        self.assertEqual(self.reopen(self.admin).status_code, 302)

    def test_completed_task_not_in_picker(self):
        open_task = make_task(self.project, "Open")
        open_task.assignees.add(self.alice_emp)
        self.complete(self.alice)
        form = TimerStartForm(employee=self.alice_emp)
        picker_ids = set(
            form.fields["task"].queryset.values_list("pk", flat=True)
        )
        self.assertIn(open_task.pk, picker_ids)
        self.assertNotIn(self.task.pk, picker_ids)
        # Reopen restores it.
        self.reopen(self.manager)
        form = TimerStartForm(employee=self.alice_emp)
        self.assertIn(
            self.task.pk,
            set(form.fields["task"].queryset.values_list("pk", flat=True)),
        )

    def test_archived_task_not_in_picker(self):
        self.task.archived = True
        self.task.save(update_fields=["archived"])
        form = TimerStartForm(employee=self.alice_emp)
        self.assertNotIn(
            self.task.pk,
            set(form.fields["task"].queryset.values_list("pk", flat=True)),
        )


class DashboardCardsTests(ScheduleBase):
    def setUp(self):
        super().setUp()
        self.overdue_task = make_task(
            self.project, "Late config",
            due_date=TODAY - timedelta(days=2),
            estimated_hours=Decimal("4"),
        )
        self.overdue_task.assignees.add(self.alice_emp)
        add_entry(self.alice_emp, self.project, self.overdue_task, 6)
        self.new_task = make_task(self.project, "Fresh task")
        self.new_task.assignees.add(self.bob_emp)
        self.done_task = make_task(self.project, "Done task")
        self.done_task.assignees.add(self.bob_emp)
        self.done_task.completed_at = timezone.now()
        self.done_task.save(update_fields=["completed_at"])

    def test_manager_dashboard_cards(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        cards = response.context["manager_cards"]
        self.assertIsNotNone(cards)
        names = [c["employee"].name for c in cards["employee_cards"]]
        self.assertEqual(names, ["Alice", "Bob"])
        alice_card = cards["employee_cards"][0]
        self.assertIn("ERP Implementation", alice_card["project_names"])
        self.assertEqual(alice_card["tasks"][0].name, "Late config")
        self.assertContains(response, "Late config")
        self.assertContains(response, "Overdue")
        self.assertContains(response, "Overrun")
        # Simple card: initials avatar (no photo), idle state,
        # footer counts, top-2 tasks only.
        # Team cards only: compact OP/OD/OR badges.
        self.assertContains(response, ">OP</span>")
        self.assertContains(response, ">OD</span>")
        self.assertContains(response, ">OR</span>")
        self.assertContains(response, "employee-avatar")
        self.assertContains(response, "Idle")
        self.assertContains(response, "No timer running")
        self.assertEqual(alice_card["project_count"], 1)
        self.assertLessEqual(len(alice_card["tasks"]), 2)

        project_cards = cards["project_cards"]
        self.assertEqual(len(project_cards), 1)
        card = project_cards[0]
        self.assertEqual(card["counts"]["ON_PROGRESS"], 1)
        self.assertEqual(card["counts"]["ASSIGNED"], 1)
        self.assertEqual(card["counts"]["COMPLETE"], 1)
        self.assertEqual(card["overdue"], 1)
        self.assertEqual(card["overrun"], 1)
        self.assertEqual(card["member_count"], 4)
        # Task completion under the hours bar: 1 of 3 complete.
        self.assertEqual(card["task_count"], 3)
        self.assertEqual(card["tasks_complete"], 1)
        self.assertEqual(card["tasks_percent"], 33.3)
        self.assertContains(
            response, "Tasks: 1/3 completed (33.3%)"
        )

    def test_member_dashboard_has_no_cards(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["manager_cards"])
        self.assertNotContains(response, "Team members")

    def test_admin_dashboard_sees_all_employees(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("dashboard"))
        names = [
            c["employee"].name
            for c in response.context["manager_cards"]["employee_cards"]
        ]
        self.assertIn("Alice", names)
        self.assertIn("Outsider", names)
        self.assertNotIn("Admin", names)


class MigrationTests(TransactionTestCase):
    def test_done_and_archived_migrate(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate([("projects", "0001_initial")])
        old_apps = executor.loader.project_state(
            [("projects", "0001_initial")]
        ).apps
        OldProject = old_apps.get_model("projects", "Project")
        OldTask = old_apps.get_model("projects", "Task")
        project = OldProject.objects.create(name="Legacy")
        done = OldTask.objects.create(
            project=project, name="Done", status="DONE"
        )
        archived = OldTask.objects.create(
            project=project, name="Old", status="ARCHIVED"
        )
        try:
            executor.loader.build_graph()
            executor.migrate(
                [("projects", "0003_project_kind")]
            )
            # Pre-kind projects land on the PROJECT default.
            self.assertEqual(
                Project.objects.get(pk=project.pk).kind,
                Project.Kind.PROJECT,
            )
            done_now = Task.objects.get(pk=done.pk)
            archived_now = Task.objects.get(pk=archived.pk)
            self.assertIsNotNone(done_now.completed_at)
            self.assertFalse(done_now.archived)
            self.assertTrue(archived_now.archived)
            self.assertIsNone(archived_now.completed_at)
        finally:
            executor.loader.build_graph()
            executor.migrate(
                [("projects", "0003_project_kind")]
            )
