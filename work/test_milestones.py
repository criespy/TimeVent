"""Milestones: CRUD permissions, progress, overdue, dashboard."""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from core.tests import make_employee, make_user
from projects.models import Project, Task

from .models import Milestone

TODAY = timezone.localdate()


class MilestoneTests(TestCase):
    def setUp(self):
        self.manager_emp = make_employee("Manager", "m@example.com")
        self.manager, _ = make_user(
            self.manager_emp, "manager", UserProfile.Role.MANAGER)
        self.alice_emp = make_employee(
            "Alice", "alice@example.com", manager=self.manager_emp)
        self.alice, _ = make_user(self.alice_emp, "alice")
        self.project = Project.objects.create(name="ERP")
        self.project.members.add(self.manager_emp, self.alice_emp)
        self.task = Task.objects.create(
            project=self.project, name="Setup",
            start_date=TODAY, due_date=TODAY + timedelta(days=5),
            estimated_hours=Decimal("10.00"))

    def test_manager_creates_and_completes(self):
        self.client.force_login(self.manager)
        self.client.post(
            reverse("milestone_create", args=[self.project.pk]), {
                "name": "Go-live",
                "due_date": (TODAY + timedelta(days=14)).isoformat(),
                "description": "",
                "tasks": [self.task.pk],
            })
        milestone = Milestone.objects.get()
        self.assertEqual(milestone.task_progress(), (0, 1))
        response = self.client.get(
            reverse("project_detail", args=[self.project.pk]))
        self.assertContains(response, "Go-live")
        self.client.post(reverse("milestone_toggle",
                                 args=[milestone.pk]))
        milestone.refresh_from_db()
        self.assertTrue(milestone.is_complete)

    def test_member_cannot_create(self):
        self.client.force_login(self.alice)
        response = self.client.post(
            reverse("milestone_create", args=[self.project.pk]), {
                "name": "Nope",
                "due_date": TODAY.isoformat(),
                "description": "",
            })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Milestone.objects.count(), 0)

    def test_overdue_and_dashboard(self):
        Milestone.objects.create(
            project=self.project, name="Late one",
            due_date=TODAY - timedelta(days=2))
        self.client.force_login(self.manager)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Late one")
        self.assertContains(response, "Overdue")
