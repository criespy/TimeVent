"""Project view (/projects/) + table header filters."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from core.tests import PASSWORD, make_employee, make_user
from tracking.models import TimeEntry

from .models import Client, Project, Task

TODAY = timezone.localdate()
User = get_user_model()


def make_task(project, name, assignees=(), **kwargs):
    kwargs.setdefault("start_date", TODAY - timedelta(days=10))
    kwargs.setdefault("due_date", TODAY + timedelta(days=10))
    kwargs.setdefault("estimated_hours", Decimal("10.00"))
    task = Task.objects.create(project=project, name=name, **kwargs)
    if assignees:
        task.assignees.add(*assignees)
    return task


def add_entry(emp, project, task, hours, days_ago, description=""):
    start = timezone.now() - timedelta(days=days_ago, hours=hours)
    return TimeEntry.objects.create(
        employee=emp, project=project, task=task,
        description=description,
        started_at=start, ended_at=start + timedelta(hours=hours),
        source=TimeEntry.Source.MANUAL,
    )


class ProjectViewBase(TestCase):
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
        self.outsider_emp = make_employee("Outsider", "out@example.com")
        self.outsider, _ = make_user(self.outsider_emp, "outsider")
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(
            self.admin_emp, "admin1", UserProfile.Role.ADMIN
        )

        client = Client.objects.create(name="PT Contoh")
        self.erp = Project.objects.create(
            name="ERP Implementation", client=client,
            estimated_hours=Decimal("100.00"),
        )
        self.erp.members.add(
            self.manager_emp, self.alice_emp, self.bob_emp
        )
        # Manager is not a member; only his report Alice is.
        self.reports_only = Project.objects.create(name="Reports Only")
        self.reports_only.members.add(self.alice_emp)
        self.secret = Project.objects.create(name="Secret Project")
        self.secret.members.add(self.outsider_emp)
        self.archived = Project.objects.create(
            name="Old Project", status=Project.Status.ARCHIVED
        )
        self.archived.members.add(self.alice_emp)

        self.alice_task = make_task(
            self.erp, "Alice Task", [self.alice_emp]
        )
        add_entry(self.alice_emp, self.erp, self.alice_task, 5, 3,
                  "alice work")
        self.bob_task = make_task(self.erp, "Bob Task", [self.bob_emp])
        add_entry(self.bob_emp, self.erp, self.bob_task, 3, 2,
                  "bob work")
        self.open_task = make_task(self.erp, "Open Task")
        self.assigned_task = make_task(
            self.erp, "Assigned Task", [self.alice_emp]
        )
        self.overdue_task = make_task(
            self.erp, "Overdue Task", [self.bob_emp],
            due_date=TODAY - timedelta(days=1),
            estimated_hours=Decimal("100.00"),
        )
        self.overrun_task = make_task(
            self.erp, "Overrun Task", [self.alice_emp],
            estimated_hours=Decimal("1.00"),
        )
        add_entry(self.alice_emp, self.erp, self.overrun_task, 2, 1,
                  "alice overrun")
        self.done_task = make_task(
            self.erp, "Done Task", [self.alice_emp],
            completed_at=timezone.now(), completed_by=self.alice_emp,
        )
        make_task(self.reports_only, "Reports Task", [self.alice_emp])


class ProjectListVisibilityTests(ProjectViewBase):
    def list_names(self, user):
        self.client.force_login(user)
        response = self.client.get(reverse("project_list"))
        self.assertEqual(response.status_code, 200)
        return response, {
            row["project"].name for row in response.context["summaries"]
        }

    def test_login_required(self):
        response = self.client.get(reverse("project_list"))
        self.assertEqual(response.status_code, 302)
        response = self.client.get(
            reverse("project_detail", args=[self.erp.pk])
        )
        self.assertEqual(response.status_code, 302)

    def test_member_sees_own_active_only(self):
        response, names = self.list_names(self.alice)
        self.assertEqual(names, {"ERP Implementation", "Reports Only"})
        self.assertContains(response, "PT Contoh")
        # Sidebar entry for everyone.
        self.assertContains(response, reverse("project_list"))

    def test_manager_sees_own_plus_reports(self):
        _response, names = self.list_names(self.manager)
        self.assertEqual(names, {"ERP Implementation", "Reports Only"})

    def test_admin_sees_all_active(self):
        _response, names = self.list_names(self.admin)
        self.assertEqual(
            names,
            {"ERP Implementation", "Reports Only", "Secret Project"},
        )

    def test_superuser_without_profile_sees_all(self):
        root = User.objects.create_superuser(
            username="root", password=PASSWORD
        )
        _response, names = self.list_names(root)
        self.assertIn("Secret Project", names)

    def test_list_aggregates(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("project_list"))
        row = next(
            r for r in response.context["summaries"]
            if r["project"].pk == self.erp.pk
        )
        self.assertEqual(row["member_count"], 3)
        self.assertEqual(row["task_count"], 7)
        self.assertEqual(row["counts"]["NEW"], 1)
        self.assertEqual(row["counts"]["ASSIGNED"], 2)
        self.assertEqual(row["counts"]["ON_PROGRESS"], 3)
        self.assertEqual(row["counts"]["COMPLETE"], 1)
        self.assertEqual(row["overdue"], 1)
        self.assertEqual(row["overrun"], 1)
        self.assertEqual(row["seconds"], 10 * 3600)
        self.assertEqual(row["percent"], 10.0)


class ProjectDetailTests(ProjectViewBase):
    def detail(self, user, project):
        self.client.force_login(user)
        return self.client.get(
            reverse("project_detail", args=[project.pk])
        )

    def test_member_task_scoping_and_counts(self):
        response = self.detail(self.alice, self.erp)
        self.assertEqual(response.status_code, 200)
        names = {t.name for t in response.context["tasks"]}
        self.assertEqual(names, {
            "Alice Task", "Open Task", "Assigned Task",
            "Overrun Task", "Done Task",
        })
        self.assertEqual(response.context["counts"]["ON_PROGRESS"], 2)
        # Logged hours are the whole project's (incl. Bob's 3h).
        self.assertEqual(response.context["logged_seconds"], 10 * 3600)
        self.assertEqual(response.context["percent"], 10.0)
        # Recent entries: own only.
        self.assertContains(response, "alice work")
        self.assertNotContains(response, "bob work")
        # No add-task button for members.
        self.assertNotContains(response, "Add task")

    def test_manager_sees_all_tasks_and_reports_project(self):
        response = self.detail(self.manager, self.erp)
        names = {t.name for t in response.context["tasks"]}
        self.assertIn("Bob Task", names)
        self.assertIn("Overdue Task", names)
        self.assertContains(response, "bob work")
        self.assertContains(response, "Add task")
        # Project where only a direct report is a member.
        response = self.detail(self.manager, self.reports_only)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Reports Task")

    def test_invisible_project_is_404(self):
        self.assertEqual(
            self.detail(self.alice, self.secret).status_code, 404
        )
        self.assertEqual(
            self.detail(self.manager, self.secret).status_code, 404
        )
        self.assertEqual(
            self.detail(self.outsider, self.erp).status_code, 404
        )

    def test_archived_detail_reachable_and_marked(self):
        response = self.detail(self.alice, self.archived)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Archived")

    def test_members_panel(self):
        response = self.detail(self.manager, self.erp)
        rows = {
            r["employee"].name: r
            for r in response.context["member_rows"]
        }
        self.assertEqual(rows["Alice"]["seconds"], 7 * 3600)
        self.assertEqual(rows["Alice"]["assigned_tasks"], 4)
        self.assertEqual(rows["Bob"]["seconds"], 3 * 3600)
        self.assertEqual(rows["Bob"]["assigned_tasks"], 2)
        self.assertIsNone(rows["Alice"]["running"])

    def test_team_and_reports_links_prefiltered(self):
        response = self.detail(self.manager, self.erp)
        self.assertContains(
            response, f"{reverse('team')}?project={self.erp.pk}"
        )
        self.assertContains(
            response, f"{reverse('reports')}?project={self.erp.pk}"
        )
        # Member: reports link only (team page is manager-only).
        response = self.detail(self.alice, self.erp)
        self.assertNotContains(
            response, f"{reverse('team')}?project={self.erp.pk}"
        )


class HeaderFilterMarkupTests(ProjectViewBase):
    def test_project_list_and_detail_filters(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("project_list"))
        self.assertContains(response, "data-table-filters")
        self.assertContains(response, "data-filter-col")
        self.assertContains(response, "js/table-filters.js")
        self.assertContains(response, "data-filter-count-for")
        response = self.client.get(
            reverse("project_detail", args=[self.erp.pk])
        )
        self.assertContains(response, 'data-filter-match="token"')
        self.assertContains(response, 'value="ON_PROGRESS"')
        self.assertContains(response, 'value="OVERRUN"')
        self.assertContains(response, "All assignees")
        # Status cell carries machine tokens for the dropdowns.
        self.assertContains(response, "ON_PROGRESS OVERRUN")

    def test_console_task_list_filters(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("console_task_list"))
        self.assertContains(response, "data-table-filters")
        self.assertContains(response, "All statuses")
        self.assertContains(response, "All assignees")

    def test_team_task_table_filters(self):
        add_entry(self.alice_emp, self.erp, self.alice_task, 1, 0)
        self.client.force_login(self.manager)
        response = self.client.get(reverse("team"))
        self.assertContains(response, "data-table-filters")
        self.assertContains(response, "All schedules")


class ManagerTaskCreateTests(ProjectViewBase):
    def post_task(self, project, **extra):
        data = {
            "project": project.pk,
            "name": "New Manager Task",
            "start_date": TODAY.isoformat(),
            "due_date": (TODAY + timedelta(days=5)).isoformat(),
            "estimated_hours": "4.00",
            "assignees": [self.alice_emp.pk],
        }
        data.update(extra)
        return self.client.post(reverse("console_task_create"), data)

    def test_manager_create_prefilled_and_returns_to_detail(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("console_task_create"),
            {"project": self.reports_only.pk,
             "next": reverse("project_detail",
                             args=[self.reports_only.pk])},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, f'value="{self.reports_only.pk}" selected'
        )
        response = self.post_task(
            self.reports_only,
            next=reverse("project_detail", args=[self.reports_only.pk]),
        )
        self.assertRedirects(
            response,
            reverse("project_detail", args=[self.reports_only.pk]),
        )
        self.assertTrue(Task.objects.filter(
            project=self.reports_only, name="New Manager Task"
        ).exists())

    def test_manager_cannot_create_in_invisible_project(self):
        self.client.force_login(self.manager)
        response = self.post_task(self.secret)
        self.assertEqual(response.status_code, 200)  # form error
        self.assertFalse(Task.objects.filter(
            project=self.secret, name="New Manager Task"
        ).exists())

    def test_member_cannot_create(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("console_task_create"))
        self.assertEqual(response.status_code, 403)
        response = self.post_task(self.erp)
        self.assertEqual(response.status_code, 403)

    def test_admin_create_unchanged(self):
        self.client.force_login(self.admin)
        response = self.post_task(self.secret)
        self.assertRedirects(response, reverse("console_task_list"))
        self.assertTrue(Task.objects.filter(
            project=self.secret, name="New Manager Task"
        ).exists())


class ProjectAccordionTests(ProjectViewBase):
    def test_accordion_markup_first_expanded_open_param(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("project_list"))
        self.assertContains(response, 'id="projects-accordion"')
        self.assertContains(response, "data-accordion-item")
        self.assertContains(response, 'data-bs-toggle="collapse"')
        self.assertContains(response, "data-accordion-search")
        # First project (ERP, name order) expanded by default.
        self.assertContains(
            response,
            f'id="project-body-{self.erp.pk}"\n'
            '       class="accordion-collapse collapse show"',
        )
        self.assertNotContains(
            response,
            f'id="project-body-{self.reports_only.pk}"\n'
            '       class="accordion-collapse collapse show"',
        )
        # All tasks inline + header filters per project table.
        self.assertContains(response, "Bob Task")
        self.assertContains(response, "Reports Task")
        self.assertContains(
            response, f'id="project-tasks-{self.erp.pk}"'
        )
        self.assertContains(
            response,
            f'data-filter-count-for="project-tasks-{self.erp.pk}"',
        )
        self.assertContains(response, "Open project")
        # ?open= expands that project instead.
        response = self.client.get(
            reverse("project_list"), {"open": self.reports_only.pk}
        )
        self.assertContains(
            response,
            f'id="project-body-{self.reports_only.pk}"\n'
            '       class="accordion-collapse collapse show"',
        )

    def test_member_accordion_scoping_no_add_form(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("project_list"))
        self.assertContains(response, "Alice Task")
        self.assertContains(response, "Open Task")
        self.assertNotContains(response, "Bob Task")
        self.assertNotContains(
            response,
            reverse("project_task_add", args=[self.erp.pk]),
        )
        row = next(
            r for r in response.context["summaries"]
            if r["project"].pk == self.erp.pk
        )
        self.assertEqual(row["task_count"], 5)
        self.assertIsNone(row["inline_form"])


class InlineTaskAddTests(ProjectViewBase):
    def post_inline(self, project, **extra):
        prefix = f"p{project.pk}-"
        data = {
            prefix + "name": "Inline Task",
            prefix + "start_date": TODAY.isoformat(),
            prefix + "due_date": (TODAY + timedelta(days=5)).isoformat(),
            prefix + "estimated_hours": "4.00",
            prefix + "assignees": [self.alice_emp.pk],
        }
        data.update({prefix + k: v for k, v in extra.items()})
        return self.client.post(
            reverse("project_task_add", args=[project.pk]), data
        )

    def test_manager_add_redirects_expanded_and_audits(self):
        from core.models import AuditLog

        self.client.force_login(self.manager)
        response = self.post_inline(self.erp)
        self.assertRedirects(
            response,
            f"{reverse('project_list')}?open={self.erp.pk}"
            f"#project-{self.erp.pk}",
            fetch_redirect_response=False,
        )
        task = Task.objects.get(project=self.erp, name="Inline Task")
        self.assertEqual(
            list(task.assignees.values_list("pk", flat=True)),
            [self.alice_emp.pk],
        )
        self.assertTrue(AuditLog.objects.filter(
            action="task.create",
            object_repr__contains="Inline Task",
        ).exists())
        response = self.client.get(
            reverse("project_list"), {"open": self.erp.pk}
        )
        self.assertContains(response, "Inline Task")

    def test_validation_error_rerenders_expanded_with_input(self):
        self.client.force_login(self.manager)
        response = self.post_inline(
            self.reports_only,
            due_date=(TODAY - timedelta(days=1)).isoformat(),
            estimated_hours="0",
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "Due date cannot be before start date."
        )
        self.assertContains(
            response, "Estimated hours must be more than zero."
        )
        # Input preserved, that project expanded.
        self.assertContains(response, 'value="Inline Task"')
        self.assertContains(
            response,
            f'id="project-body-{self.reports_only.pk}"\n'
            '       class="accordion-collapse collapse show"',
        )
        self.assertFalse(Task.objects.filter(
            name="Inline Task"
        ).exists())

    def test_member_post_403(self):
        self.client.force_login(self.alice)
        response = self.post_inline(self.erp)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Task.objects.filter(
            name="Inline Task"
        ).exists())

    def test_manager_invisible_project_404(self):
        self.client.force_login(self.manager)
        response = self.post_inline(self.secret)
        self.assertEqual(response.status_code, 404)

    def test_manager_assignee_outside_scope_rejected(self):
        self.client.force_login(self.manager)
        response = self.post_inline(
            self.erp, assignees=[self.outsider_emp.pk]
        )
        self.assertEqual(response.status_code, 200)  # form error
        self.assertFalse(Task.objects.filter(
            name="Inline Task"
        ).exists())

    def test_admin_add_any_project(self):
        self.client.force_login(self.admin)
        response = self.post_inline(
            self.secret, assignees=[self.outsider_emp.pk]
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Task.objects.filter(
            project=self.secret, name="Inline Task"
        ).exists())


class TasksCompletedPercentTests(ProjectViewBase):
    """Task-completion % line under every project hours bar."""

    def test_helper_math(self):
        from . import project_summary

        self.assertEqual(project_summary.tasks_percent({}), 0.0)
        self.assertEqual(
            project_summary.tasks_percent(
                {"NEW": 0, "ASSIGNED": 0, "ON_PROGRESS": 0,
                 "COMPLETE": 0}
            ),
            0.0,
        )
        self.assertEqual(
            project_summary.tasks_percent({"COMPLETE": 4}), 100.0
        )
        self.assertEqual(
            project_summary.tasks_percent(
                {"COMPLETE": 1, "ON_PROGRESS": 15}
            ),
            6.2,
        )
        self.assertEqual(
            project_summary.tasks_percent(
                {"COMPLETE": 1, "NEW": 2}
            ),
            33.3,
        )

    def test_accordion_manager_whole_project_member_scoped(self):
        # ERP: 7 tasks, 1 complete. Alice sees 5 of them (incl. the
        # completed one) under the assigned-only rule.
        self.client.force_login(self.manager)
        response = self.client.get(reverse("project_list"))
        self.assertContains(
            response, "Tasks: 1/7 completed (14.3%)"
        )
        # Green task-completion bar under the line, width = percent.
        self.assertContains(
            response,
            '<span class="progress-bar bg-green" '
            'style="width: 14.3%"></span>',
        )
        self.assertContains(response, 'aria-valuenow="14.3"')
        # Reports Only has no estimate (no hours bar) but the
        # task line still shows: 1 task, none complete.
        self.assertContains(
            response, "Tasks: 0/1 completed (0.0%)"
        )
        self.assertContains(
            response,
            '<span class="progress-bar bg-green" '
            'style="width: 0.0%"></span>',
        )
        self.client.force_login(self.alice)
        response = self.client.get(reverse("project_list"))
        self.assertContains(
            response, "Tasks: 1/5 completed (20.0%)"
        )
        self.assertNotContains(
            response, "Tasks: 1/7 completed (14.3%)"
        )

    def test_detail_line_follows_scoped_counts(self):
        self.client.force_login(self.manager)
        response = self.client.get(
            reverse("project_detail", args=[self.erp.pk])
        )
        self.assertContains(
            response, "Tasks: 1/7 completed (14.3%)"
        )
        self.assertContains(
            response,
            '<span class="progress-bar bg-green" '
            'style="width: 14.3%"></span>',
        )
        self.assertEqual(response.context["tasks_percent"], 14.3)
        self.client.force_login(self.alice)
        response = self.client.get(
            reverse("project_detail", args=[self.erp.pk])
        )
        self.assertContains(
            response, "Tasks: 1/5 completed (20.0%)"
        )
        self.assertEqual(response.context["task_count"], 5)
        self.assertEqual(response.context["tasks_complete"], 1)


class ArchiveFlowTests(ProjectViewBase):
    def test_old_completed_hidden_with_toggle(self):
        old = make_task(
            self.erp, "Ancient Done Task", [self.alice_emp],
            completed_at=timezone.now() - timedelta(days=60),
            completed_by=self.alice_emp,
        )
        self.client.force_login(self.manager)
        response = self.client.get(reverse("project_list"))
        row = [r for r in response.context["summaries"]
               if r["project"].pk == self.erp.pk][0]
        names = [t.name for t in row["tasks"]]
        self.assertNotIn("Ancient Done Task", names)
        self.assertIn("Done Task", names)  # recent completion stays
        self.assertEqual(row["hidden_completed"], 1)
        # Counts still include the hidden task.
        self.assertEqual(row["counts"]["COMPLETE"], 2)
        response = self.client.get(
            reverse("project_list") + "?completed=1"
        )
        row = [r for r in response.context["summaries"]
               if r["project"].pk == self.erp.pk][0]
        self.assertIn(
            "Ancient Done Task", [t.name for t in row["tasks"]]
        )
        # Detail page same rule.
        response = self.client.get(
            reverse("project_detail", args=[self.erp.pk])
        )
        self.assertEqual(response.context["hidden_completed"], 1)
        self.assertNotIn(
            old.pk, [t.pk for t in response.context["tasks"]]
        )

    def test_archive_prompt_and_toggle(self):
        finished = Project.objects.create(name="Finished Project")
        finished.members.add(self.alice_emp, self.manager_emp)
        make_task(
            finished, "Only Task", [self.alice_emp],
            completed_at=timezone.now(),
            completed_by=self.alice_emp,
        )
        self.client.force_login(self.manager)
        response = self.client.get(reverse("project_list"))
        self.assertContains(response, "All tasks complete")
        self.assertContains(response, "Archive project")
        # Member sees no archive button and cannot POST it.
        self.client.force_login(self.alice)
        response = self.client.get(reverse("project_list"))
        self.assertNotContains(response, "Archive project")
        response = self.client.post(
            reverse("project_archive_toggle", args=[finished.pk])
        )
        self.assertEqual(response.status_code, 403)
        # Manager archives: leaves active list, appears under
        # ?archived=1 with unarchive.
        self.client.force_login(self.manager)
        self.client.post(
            reverse("project_archive_toggle", args=[finished.pk])
        )
        finished.refresh_from_db()
        self.assertEqual(finished.status, Project.Status.ARCHIVED)
        response = self.client.get(reverse("project_list"))
        self.assertNotContains(response, "Finished Project")
        response = self.client.get(
            reverse("project_list") + "?archived=1"
        )
        self.assertContains(response, "Finished Project")
        self.assertContains(response, "Unarchive project")
        self.client.post(
            reverse("project_archive_toggle", args=[finished.pk])
        )
        finished.refresh_from_db()
        self.assertEqual(finished.status, Project.Status.ACTIVE)
