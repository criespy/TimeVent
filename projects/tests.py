from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import AuditLog, Employee, UserProfile, WorkspaceSettings
from core.tests import PASSWORD, make_employee, make_user

from .forms import ProjectForm
from .models import Client, Project, Tag, Task

User = get_user_model()


class VisibilityTests(TestCase):
    def setUp(self):
        self.member_emp = make_employee("Member", "m@example.com")
        make_user(self.member_emp, "member")
        self.other_emp = make_employee("Other", "o@example.com")
        make_user(self.other_emp, "other")
        self.manager_emp = make_employee("Manager", "mgr@example.com")
        make_user(self.manager_emp, "manager", UserProfile.Role.MANAGER)
        self.admin_emp = make_employee("Admin", "a@example.com")
        make_user(self.admin_emp, "admin1", UserProfile.Role.ADMIN)

        self.assigned = Project.objects.create(name="Assigned")
        self.assigned.members.add(self.member_emp)
        self.secret = Project.objects.create(name="Secret")
        self.secret.members.add(self.other_emp)
        self.archived = Project.objects.create(
            name="Old", status=Project.Status.ARCHIVED
        )
        self.archived.members.add(self.member_emp)

    def test_member_sees_only_assigned(self):
        visible = Project.objects.visible_to(self.member_emp)
        self.assertEqual(
            set(visible.values_list("name", flat=True)),
            {"Assigned", "Old"},
        )

    def test_manager_assigned_only_for_tracking(self):
        self.assertEqual(
            Project.objects.visible_to(self.manager_emp).count(), 0
        )

    def test_admin_sees_all(self):
        self.assertEqual(
            Project.objects.visible_to(self.admin_emp).count(), 3
        )

    def test_none_employee_sees_nothing(self):
        self.assertEqual(Project.objects.visible_to(None).count(), 0)

    def test_active_filter(self):
        visible = Project.objects.visible_to(self.member_emp).active()
        self.assertEqual([p.name for p in visible], ["Assigned"])


class TaskVisibilityTests(TestCase):
    def setUp(self):
        self.member_emp = make_employee("Member", "m@example.com")
        make_user(self.member_emp, "member")
        self.other_emp = make_employee("Other", "o@example.com")
        make_user(self.other_emp, "other")
        self.project = Project.objects.create(name="P")
        self.project.members.add(self.member_emp, self.other_emp)
        self.open_task = Task.objects.create(
            project=self.project, name="Open"
        )
        self.mine = Task.objects.create(project=self.project, name="Mine")
        self.mine.assignees.add(self.member_emp)
        self.theirs = Task.objects.create(
            project=self.project, name="Theirs"
        )
        self.theirs.assignees.add(self.other_emp)
        self.secret_project = Project.objects.create(name="Secret")
        self.secret_task = Task.objects.create(
            project=self.secret_project, name="Hidden"
        )

    def test_task_visibility(self):
        names = set(
            Task.objects.visible_to(self.member_emp)
            .values_list("name", flat=True)
        )
        self.assertEqual(names, {"Open", "Mine"})


class ConsoleCrudTests(TestCase):
    def setUp(self):
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(self.admin_emp, "admin1",
                                  UserProfile.Role.ADMIN)
        self.client.force_login(self.admin)
        self.member_emp = make_employee("Member", "m@example.com")

    def test_create_client_project_task_tag(self):
        self.client.post(reverse("console_client_create"),
                         {"name": "Acme", "active": "on"})
        client = Client.objects.get(name="Acme")
        self.client.post(reverse("console_project_create"), {
            "name": "Website", "client": client.pk, "colour": "#0b3d5c",
            "billable_default": "on", "estimated_hours": "40",
            "status": "ACTIVE", "members": [self.member_emp.pk],
        })
        project = Project.objects.get(name="Website")
        self.assertIn(self.member_emp, project.members.all())
        self.client.post(reverse("console_task_create"), {
            "project": project.pk, "name": "Design",
            "start_date": "2026-12-01", "due_date": "2026-12-31",
            "estimated_hours": "16",
            "assignees": [self.member_emp.pk],
        })
        self.assertTrue(Task.objects.filter(name="Design").exists())
        self.client.post(reverse("console_tag_create"),
                         {"name": "urgent", "colour": "#f2b705",
                          "active": "on"})
        self.assertTrue(Tag.objects.filter(name="urgent").exists())
        for action in ("client.create", "project.create",
                       "task.create", "tag.create"):
            self.assertTrue(
                AuditLog.objects.filter(action=action).exists(), action
            )

    def test_bulk_assign_members(self):
        project = Project.objects.create(name="P")
        other = make_employee("Other", "o@example.com")
        response = self.client.post(
            reverse("console_project_members", args=[project.pk]),
            {"members": [self.member_emp.pk, other.pk]},
        )
        self.assertRedirects(response, reverse("console_project_list"))
        self.assertEqual(project.members.count(), 2)
        self.client.post(
            reverse("console_project_members", args=[project.pk]),
            {"members": [other.pk]},
        )
        self.assertEqual(
            list(project.members.values_list("name", flat=True)), ["Other"]
        )

    def test_archive_project_keeps_row(self):
        project = Project.objects.create(name="P")
        self.client.post(reverse("console_project_toggle",
                                 args=[project.pk]))
        project.refresh_from_db()
        self.assertTrue(project.is_archived)
        self.assertTrue(Project.objects.filter(pk=project.pk).exists())
        self.client.post(reverse("console_project_toggle",
                                 args=[project.pk]))
        project.refresh_from_db()
        self.assertFalse(project.is_archived)

    def test_rates_field_hidden_when_disabled(self):
        form = ProjectForm(rates_enabled=False)
        self.assertNotIn("hourly_rate", form.fields)
        form = ProjectForm(rates_enabled=True)
        self.assertIn("hourly_rate", form.fields)

    def test_rates_off_project_create_keeps_rate_empty(self):
        workspace = WorkspaceSettings.get_solo()
        self.assertFalse(workspace.rates_enabled)
        self.client.post(reverse("console_project_create"), {
            "name": "P", "colour": "#0b3d5c", "status": "ACTIVE",
            "hourly_rate": "999",
        })
        self.assertIsNone(Project.objects.get(name="P").hourly_rate)

    def test_member_cannot_create_project(self):
        member, _ = make_user(self.member_emp, "member")
        self.client.force_login(member)
        response = self.client.post(reverse("console_project_create"), {
            "name": "Nope", "colour": "#0b3d5c", "status": "ACTIVE",
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Project.objects.filter(name="Nope").exists())
