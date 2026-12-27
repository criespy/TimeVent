"""Description + project + task are required to start a timer
(Aries, 2026-12-28) and for manual entries (same rule, chosen for
consistency). Old rows lacking them stay viewable; continue/edit
require filling them in."""

from datetime import timedelta

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.urls import reverse

from . import services
from .forms import ManualEntryForm, TimerStartForm
from .models import TimeEntry
from .tests import TrackingBase, at


class RequiredFormTests(TrackingBase):
    def test_timer_form_requires_each_field(self):
        base = {
            "description": "work",
            "project": self.project.pk,
            "task": self.open_task.pk,
        }
        form = TimerStartForm(base, employee=self.member_emp)
        self.assertTrue(form.is_valid(), form.errors)
        for missing in ("description", "project", "task"):
            data = {**base, missing: ""}
            form = TimerStartForm(data, employee=self.member_emp)
            self.assertFalse(form.is_valid(), missing)
            self.assertIn(missing, form.errors)
        form = TimerStartForm(
            {**base, "description": "   "}, employee=self.member_emp
        )
        self.assertFalse(form.is_valid())
        self.assertIn("description", form.errors)

    def test_manual_form_requires_description_and_task(self):
        base = {
            "description": "work",
            "project": self.project.pk,
            "task": self.open_task.pk,
            "started_at": at(self.monday, 9).strftime("%Y-%m-%dT%H:%M"),
            "ended_at": at(self.monday, 10).strftime("%Y-%m-%dT%H:%M"),
        }
        form = ManualEntryForm(base, employee=self.member_emp)
        self.assertTrue(form.is_valid(), form.errors)
        for missing in ("description", "project", "task"):
            form = ManualEntryForm(
                {**base, missing: ""}, employee=self.member_emp
            )
            self.assertFalse(form.is_valid(), missing)
            self.assertIn(missing, form.errors)
        form = ManualEntryForm(
            {**base, "description": "  "}, employee=self.member_emp
        )
        self.assertFalse(form.is_valid())
        self.assertIn("description", form.errors)


class RequiredServiceTests(TrackingBase):
    def test_start_timer_requires_project_task_description(self):
        cases = [
            (None, self.open_task, "work", "Choose a project."),
            (self.project, None, "work", "Choose a task."),
            (self.project, self.open_task, "", "Description is required."),
            (self.project, self.open_task, "   ",
             "Description is required."),
        ]
        for project, task, description, message in cases:
            with self.assertRaises(ValidationError) as ctx:
                services.start_timer(
                    self.member_emp, project, task=task,
                    description=description,
                )
            self.assertIn(message, str(ctx.exception))
        self.assertEqual(TimeEntry.objects.count(), 0)
        entry = services.start_timer(
            self.member_emp, self.project, task=self.open_task,
            description="work",
        )
        self.assertTrue(entry.is_running)

    def test_switch_also_requires_fields_keeps_running(self):
        running = services.start_timer(
            self.member_emp, self.project, task=self.open_task,
            description="first",
        )
        with self.assertRaises(ValidationError):
            services.start_timer(
                self.member_emp, self.project, description="switch"
            )
        running.refresh_from_db()
        self.assertTrue(running.is_running)

    def test_manual_create_and_edit_require_fields(self):
        with self.assertRaises(ValidationError):
            services.create_manual_entry(
                self.member_emp, self.project,
                at(self.monday, 9), at(self.monday, 10),
                description="no task",
            )
        with self.assertRaises(ValidationError):
            services.create_manual_entry(
                self.member_emp, self.project,
                at(self.monday, 9), at(self.monday, 10),
                task=self.open_task, description=" ",
            )
        entry = services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 10),
            task=self.open_task, description="work",
        )
        with self.assertRaises(ValidationError):
            services.update_entry(
                self.member_emp, entry, self.project,
                at(self.monday, 9), at(self.monday, 11),
                description="work",
            )
        with self.assertRaises(ValidationError):
            services.update_entry(
                self.member_emp, entry, self.project,
                at(self.monday, 9), at(self.monday, 11),
                task=self.open_task, description="",
            )
        services.update_entry(
            self.member_emp, entry, self.project,
            at(self.monday, 9), at(self.monday, 11),
            task=self.open_task, description="work",
        )

    def test_continue_blocked_for_incomplete_old_entry(self):
        # Old rows created before the rule (direct ORM).
        for description, task in (
            ("", self.open_task),
            ("work", None),
            ("", None),
        ):
            old = TimeEntry.objects.create(
                employee=self.member_emp, project=self.project,
                task=task, description=description,
                started_at=at(self.monday, 9),
                ended_at=at(self.monday, 10),
                source=TimeEntry.Source.MANUAL,
            )
            with self.assertRaises(ValidationError) as ctx:
                services.continue_entry(self.member_emp, old)
            self.assertIn("Edit the entry first", str(ctx.exception))
            old.delete()
        complete = TimeEntry.objects.create(
            employee=self.member_emp, project=self.project,
            task=self.open_task, description="work",
            started_at=at(self.monday, 9),
            ended_at=at(self.monday, 10),
            source=TimeEntry.Source.MANUAL,
        )
        new = services.continue_entry(self.member_emp, complete)
        self.assertTrue(new.is_running)


class RequiredViewTests(TrackingBase):
    def _messages(self, response):
        return [str(m) for m in get_messages(response.wsgi_request)]

    def test_timer_start_post_missing_fields_no_entry(self):
        self.client.force_login(self.member)
        for data, named in (
            ({"project": self.project.pk,
              "task": self.open_task.pk}, "Description"),
            ({"description": "work",
              "project": self.project.pk}, "Task"),
            ({"description": "work",
              "task": self.open_task.pk}, "Project"),
            ({"description": "   ", "project": self.project.pk,
              "task": self.open_task.pk}, "Description"),
        ):
            response = self.client.post(
                reverse("timer_start"), {**data, "next": "/"}
            )
            self.assertEqual(response.status_code, 302)
            self.assertTrue(
                any(named in m for m in self._messages(response)),
                (named, self._messages(response)),
            )
        self.assertEqual(TimeEntry.objects.count(), 0)
        self.client.post(reverse("timer_start"), {
            "description": "work", "project": self.project.pk,
            "task": self.open_task.pk, "next": "/",
        })
        self.assertTrue(
            TimeEntry.objects.get(employee=self.member_emp).is_running
        )

    def test_timer_bar_marks_fields_required(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "— choose task —")
        self.assertContains(response, 'id="timer-task"')
        self.assertContains(response, "required")

    def test_manual_create_post_missing_task_rejected(self):
        self.client.force_login(self.member)
        start = at(self.monday, 9)
        response = self.client.post(reverse("entry_create"), {
            "description": "manual", "project": self.project.pk,
            "task": "",
            "started_at": start.strftime("%Y-%m-%dT%H:%M"),
            "ended_at": "", "duration": "1:30",
            "week": self.monday.isoformat(),
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn("task", response.context["form"].errors)
        self.assertEqual(TimeEntry.objects.count(), 0)

    def test_edit_old_incomplete_entry_requires_filling(self):
        old = TimeEntry.objects.create(
            employee=self.member_emp, project=self.project,
            started_at=at(self.monday, 9),
            ended_at=at(self.monday, 10),
            source=TimeEntry.Source.MANUAL,
        )
        self.client.force_login(self.member)
        # Still viewable in the entries list.
        response = self.client.get(
            reverse("entries"), {"week": self.monday.isoformat()}
        )
        self.assertEqual(response.status_code, 200)
        # Editing without filling description/task is refused...
        response = self.client.post(
            reverse("entry_edit", args=[old.pk]), {
                "description": "", "project": self.project.pk,
                "task": "",
                "started_at": at(self.monday, 9).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "ended_at": at(self.monday, 11).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "duration": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("description", response.context["form"].errors)
        self.assertIn("task", response.context["form"].errors)
        # ...and succeeds once both are filled in.
        response = self.client.post(
            reverse("entry_edit", args=[old.pk]), {
                "description": "filled", "project": self.project.pk,
                "task": self.open_task.pk,
                "started_at": at(self.monday, 9).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "ended_at": at(self.monday, 11).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "duration": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        old.refresh_from_db()
        self.assertEqual(old.description, "filled")
        self.assertEqual(old.task, self.open_task)
        self.assertEqual(old.duration(), timedelta(hours=2))

    def test_continue_view_blocked_message(self):
        old = TimeEntry.objects.create(
            employee=self.member_emp, project=self.project,
            description="work",
            started_at=at(self.monday, 9),
            ended_at=at(self.monday, 10),
            source=TimeEntry.Source.MANUAL,
        )
        self.client.force_login(self.member)
        response = self.client.post(
            reverse("entry_continue", args=[old.pk]), {"next": "/"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            any("Edit the entry first" in m
                for m in self._messages(response))
        )
        self.assertFalse(
            TimeEntry.objects.filter(ended_at__isnull=True).exists()
        )
