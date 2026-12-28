"""Kanban board: columns by derived status, scope, filters."""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from core.tests import make_employee, make_user
from tracking.models import TimeEntry

from .models import Project, Task

TODAY = timezone.localdate()


def make_task(project, name, **kwargs):
    kwargs.setdefault("start_date", TODAY - timedelta(days=5))
    kwargs.setdefault("due_date", TODAY + timedelta(days=5))
    kwargs.setdefault("estimated_hours", Decimal("10.00"))
    return Task.objects.create(project=project, name=name, **kwargs)


class KanbanTests(TestCase):
    def setUp(self):
        self.manager_emp = make_employee("Manager", "mgr@example.com")
        self.manager, _ = make_user(
            self.manager_emp, "manager", UserProfile.Role.MANAGER
        )
        self.alice_emp = make_employee(
            "Alice", "alice@example.com", manager=self.manager_emp
        )
        self.alice, _ = make_user(self.alice_emp, "alice")
        self.outsider_emp = make_employee("Outsider", "out@example.com")
        self.outsider, _ = make_user(self.outsider_emp, "outsider")

        self.project = Project.objects.create(name="Alpha")
        self.project.members.add(self.alice_emp, self.manager_emp)
        self.secret = Project.objects.create(name="Secret")
        self.secret.members.add(self.outsider_emp)
        self.ops = Project.objects.create(
            name="IT Support", kind=Project.Kind.OPERATIONAL
        )
        self.ops.members.add(self.alice_emp)

        self.new_task = make_task(self.project, "New task")
        self.assigned = make_task(self.project, "Assigned task")
        self.assigned.assignees.add(self.alice_emp)
        self.progress = make_task(self.project, "Progress task")
        self.progress.assignees.add(self.alice_emp)
        now = timezone.now()
        TimeEntry.objects.create(
            employee=self.alice_emp, project=self.project,
            task=self.progress, description="work",
            started_at=now - timedelta(hours=2),
            ended_at=now - timedelta(hours=1),
        )
        self.done = make_task(self.project, "Done task")
        self.done.assignees.add(self.alice_emp)
        self.done.completed_at = now
        self.done.save(update_fields=["completed_at"])
        self.old_done = make_task(self.project, "Old done task")
        self.old_done.assignees.add(self.alice_emp)
        self.old_done.completed_at = now - timedelta(days=60)
        self.old_done.save(update_fields=["completed_at"])
        self.secret_task = make_task(self.secret, "Secret task")
        self.secret_task.assignees.add(self.outsider_emp)
        self.ops_task = Task.objects.create(
            project=self.ops, name="Printer category"
        )
        self.ops_task.assignees.add(self.alice_emp)

    def columns(self, response):
        return {
            c["status"]: [t.name for t in c["tasks"]]
            for c in response.context["columns"]
        }

    def test_member_board_columns_and_scope(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("kanban"))
        self.assertEqual(response.status_code, 200)
        cols = self.columns(response)
        self.assertEqual(cols["NEW"], ["New task"])
        self.assertEqual(cols["ASSIGNED"], ["Assigned task"])
        self.assertEqual(cols["ON_PROGRESS"], ["Progress task"])
        # Recent completion only; 60-day-old done is excluded.
        self.assertEqual(cols["COMPLETE"], ["Done task"])
        # No secret project, no operational categories.
        self.assertNotContains(response, "Secret task")
        # Operational category may appear in the timer picker, but
        # never as a kanban card.
        all_names = [n for names in cols.values() for n in names]
        self.assertNotIn("Printer category", all_names)
        self.assertContains(response, "Sortable.min.js")
        self.assertContains(response, "Kanban")

    def test_manager_sees_reports_tasks(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("kanban"))
        cols = self.columns(response)
        self.assertIn("Progress task", cols["ON_PROGRESS"])
        self.assertNotContains(response, "Secret task")

    def test_outsider_sees_only_own_project(self):
        self.client.force_login(self.outsider)
        response = self.client.get(reverse("kanban"))
        cols = self.columns(response)
        self.assertEqual(cols["ASSIGNED"], ["Secret task"])
        self.assertNotContains(response, "Progress task")

    def test_mine_and_project_filters(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("kanban") + "?mine=1")
        cols = self.columns(response)
        self.assertEqual(cols["NEW"], [])
        self.assertEqual(cols["ASSIGNED"], ["Assigned task"])
        response = self.client.get(
            reverse("kanban") + f"?project={self.secret.pk}"
        )
        cols = self.columns(response)
        self.assertTrue(all(not names for names in cols.values()))

    def test_anonymous_redirected(self):
        response = self.client.get(reverse("kanban"))
        self.assertEqual(response.status_code, 302)
