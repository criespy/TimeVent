from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile, WorkspaceSettings
from core.tests import PASSWORD, make_employee, make_user
from projects.models import Project, Tag, Task

from . import services
from .models import TimeEntry

User = get_user_model()
TZ = timezone.get_current_timezone()


def at(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


class TrackingBase(TestCase):
    def setUp(self):
        self.member_emp = make_employee("Member", "m@example.com")
        self.member, self.member_profile = make_user(
            self.member_emp, "member"
        )
        self.other_emp = make_employee("Other", "o@example.com")
        self.other, _ = make_user(self.other_emp, "other")
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(
            self.admin_emp, "admin1", UserProfile.Role.ADMIN
        )

        self.project = Project.objects.create(
            name="Alpha", billable_default=True,
            hourly_rate=Decimal("100.00"),
        )
        self.project.members.add(self.member_emp, self.other_emp)
        self.secret = Project.objects.create(name="Secret")
        self.secret.members.add(self.other_emp)
        self.open_task = Task.objects.create(
            project=self.project, name="Open task"
        )
        self.others_task = Task.objects.create(
            project=self.project, name="Others task"
        )
        self.others_task.assignees.add(self.other_emp)
        self.tag = Tag.objects.create(name="focus")

        # A Monday safely in the past for manual-entry tests.
        self.monday = services.week_start(
            timezone.localdate() - timedelta(days=14)
        )


class TimerServiceTests(TrackingBase):
    def test_start_and_stop(self):
        entry = services.start_timer(
            self.member_emp, self.project, task=self.open_task,
            description="work", tags=[self.tag],
        )
        self.assertTrue(entry.is_running)
        self.assertTrue(entry.billable)  # project default
        self.assertEqual(entry.rate_snapshot, Decimal("100.00"))
        self.assertEqual(list(entry.tags.all()), [self.tag])
        stopped = services.stop_timer(self.member_emp)
        self.assertFalse(stopped.is_running)
        with self.assertRaises(ValidationError):
            services.stop_timer(self.member_emp)

    def test_one_running_entry_db_constraint(self):
        now = timezone.now()
        TimeEntry.objects.create(
            employee=self.member_emp, project=self.project,
            started_at=now - timedelta(hours=1),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                TimeEntry.objects.create(
                    employee=self.member_emp, project=self.project,
                    started_at=now,
                )

    def test_switch_stops_previous_atomically(self):
        first = services.start_timer(
            self.member_emp, self.project, task=self.open_task,
            description="first",
        )
        second = services.start_timer(
            self.member_emp, self.project, task=self.open_task,
            description="next",
        )
        first.refresh_from_db()
        self.assertIsNotNone(first.ended_at)
        self.assertLessEqual(first.ended_at, second.started_at)
        self.assertEqual(
            TimeEntry.objects.filter(
                employee=self.member_emp, ended_at__isnull=True
            ).count(),
            1,
        )

    def test_continue_copies_entry(self):
        past = services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 10),
            task=self.open_task, description="again",
            tags=[self.tag], billable=False,
        )
        new = services.continue_entry(self.member_emp, past)
        self.assertTrue(new.is_running)
        self.assertEqual(new.description, "again")
        self.assertEqual(new.task, self.open_task)
        self.assertFalse(new.billable)
        self.assertEqual(list(new.tags.all()), [self.tag])
        with self.assertRaises(ValidationError):
            services.continue_entry(self.other_emp, past)

    def test_latest_continuable_entry(self):
        self.assertIsNone(
            services.latest_continuable_entry(self.member_emp)
        )
        older = services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 10),
            task=self.open_task, description="older job",
        )
        latest = services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 11), at(self.monday, 12),
            task=self.open_task, description="latest job",
        )
        self.assertEqual(
            services.latest_continuable_entry(self.member_emp), latest
        )
        # A completed task is not offered for quick resume; the
        # next older continuable entry shows instead.
        done_task = Task.objects.create(
            project=self.project, name="Done task",
        )
        services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 13), at(self.monday, 14),
            task=done_task, description="finished job",
        )
        done_task.completed_at = timezone.now()
        done_task.save(update_fields=["completed_at"])
        self.assertEqual(
            services.latest_continuable_entry(self.member_emp), latest
        )
        self.assertNotEqual(
            services.latest_continuable_entry(self.member_emp), older
        )

    def test_timer_card_shows_latest_with_continue(self):
        services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 10),
            task=self.open_task, description="resume me",
        )
        self.client.force_login(self.member)
        response = self.client.get(reverse("entries"))
        self.assertContains(response, "Latest")
        self.assertContains(response, "resume me")
        self.assertContains(response, "Alpha / Open task")
        self.assertContains(response, "Continue")
        # Floating timer: sticky wrapper + CSS ship on the page.
        self.assertContains(response, "timer-sticky")
        self.assertContains(response, "position: sticky")
        # While a timer runs, the quick-resume row is hidden.
        services.start_timer(
            self.member_emp, self.project, task=self.open_task,
            description="running now",
        )
        response = self.client.get(reverse("entries"))
        self.assertNotContains(response, "resume me")

    def test_assigned_only_enforced(self):
        with self.assertRaises(ValidationError):
            services.start_timer(
                self.member_emp, self.secret, task=self.open_task,
                description="x",
            )
        with self.assertRaises(ValidationError):
            services.start_timer(
                self.member_emp, self.project, task=self.others_task,
                description="x",
            )
        with self.assertRaises(ValidationError):
            services.create_manual_entry(
                self.member_emp, self.secret,
                at(self.monday, 9), at(self.monday, 10),
                task=self.open_task, description="x",
            )
        archived = Project.objects.create(
            name="Old", status=Project.Status.ARCHIVED
        )
        archived.members.add(self.member_emp)
        with self.assertRaises(ValidationError):
            services.start_timer(
                self.member_emp, archived, task=self.open_task,
                description="x",
            )
        # Admin may track any active project.
        secret_task = Task.objects.create(
            project=self.secret, name="Secret task"
        )
        entry = services.start_timer(
            self.admin_emp, self.secret, task=secret_task,
            description="admin work",
        )
        self.assertTrue(entry.is_running)


class OverlapTests(TrackingBase):
    def test_manual_overlap_names_conflict(self):
        services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 11),
            task=self.open_task, description="a",
        )
        with self.assertRaises(ValidationError) as ctx:
            services.create_manual_entry(
                self.member_emp, self.project,
                at(self.monday, 10), at(self.monday, 12),
                task=self.open_task, description="b",
            )
        self.assertIn("Alpha", str(ctx.exception))
        self.assertIn("09:00", str(ctx.exception))
        # Adjacent entries are fine.
        services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 11), at(self.monday, 12),
            task=self.open_task, description="c",
        )

    def test_manual_overlapping_running_rejected(self):
        services.start_timer(
            self.member_emp, self.project, task=self.open_task,
            description="running",
        )
        now = timezone.now()
        with self.assertRaises(ValidationError) as ctx:
            services.create_manual_entry(
                self.member_emp, self.project,
                now - timedelta(minutes=30), now + timedelta(minutes=1),
                task=self.open_task, description="clash",
            )
        self.assertIn("running", str(ctx.exception))

    def test_start_blocked_by_future_manual_entry(self):
        now = timezone.now()
        TimeEntry.objects.create(
            employee=self.member_emp, project=self.project,
            started_at=now + timedelta(hours=1),
            ended_at=now + timedelta(hours=2),
            source=TimeEntry.Source.MANUAL,
        )
        with self.assertRaises(ValidationError):
            services.start_timer(
                self.member_emp, self.project, task=self.open_task,
                description="blocked",
            )

    def test_edit_into_overlap_rejected(self):
        services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 10),
            task=self.open_task, description="a",
        )
        second = services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 10), at(self.monday, 11),
            task=self.open_task, description="b",
        )
        with self.assertRaises(ValidationError):
            services.update_entry(
                self.member_emp, second, self.project,
                at(self.monday, 9, 30), at(self.monday, 11),
                task=self.open_task, description="b",
            )

    def test_future_and_too_long_manual_rejected(self):
        now = timezone.now()
        with self.assertRaises(ValidationError):
            services.create_manual_entry(
                self.member_emp, self.project,
                now - timedelta(hours=1), now + timedelta(hours=1),
                task=self.open_task, description="future",
            )
        with self.assertRaises(ValidationError):
            services.create_manual_entry(
                self.member_emp, self.project,
                at(self.monday, 0),
                at(self.monday, 0) + timedelta(hours=25),
                task=self.open_task, description="long",
            )


class OwnOnlyTests(TrackingBase):
    def test_cannot_edit_or_delete_others_entry(self):
        entry = services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 10),
            task=self.open_task, description="mine",
        )
        with self.assertRaises(ValidationError):
            services.update_entry(
                self.other_emp, entry, self.project,
                at(self.monday, 9), at(self.monday, 10),
            )
        with self.assertRaises(ValidationError):
            services.delete_entry(self.other_emp, entry)
        self.client.force_login(self.other)
        response = self.client.get(
            reverse("entry_edit", args=[entry.pk])
        )
        self.assertEqual(response.status_code, 404)


class TotalsTests(TrackingBase):
    def test_midnight_crossing_splits_daily_totals(self):
        services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 23), at(self.monday + timedelta(days=1), 1),
            task=self.open_task, description="night",
        )
        totals = services.daily_totals(self.member_emp, self.monday)
        self.assertEqual(totals[0], 3600)
        self.assertEqual(totals[1], 3600)
        self.assertEqual(sum(totals), 7200)

    def test_timesheet_grid_totals(self):
        services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 11),
            task=self.open_task, description="grid",
        )
        services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday + timedelta(days=2), 9),
            at(self.monday + timedelta(days=2), 10, 30),
            task=self.open_task, description="grid 2",
        )
        self.client.force_login(self.member)
        response = self.client.get(
            reverse("timesheet"), {"week": self.monday.isoformat()}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["week_total_seconds"], 3.5 * 3600)
        self.assertEqual(response.context["daily_totals"][0], 7200)
        self.assertEqual(response.context["daily_totals"][2], 5400)
        self.assertContains(response, "Alpha")
        # Slice 3: submit is available (approval on by default).
        self.assertContains(response, "Submit week")


class ViewTests(TrackingBase):
    def test_entries_requires_login(self):
        response = self.client.get(reverse("entries"))
        self.assertRedirects(
            response, f"{reverse('login')}?next={reverse('entries')}"
        )

    def test_timer_bar_start_stop_via_views(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "What are you working on?")
        self.client.post(reverse("timer_start"), {
            "description": "via bar", "project": self.project.pk,
            "task": self.open_task.pk, "next": "/",
        })
        entry = TimeEntry.objects.get(employee=self.member_emp)
        self.assertTrue(entry.is_running)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "via bar")
        self.assertContains(response, "Running")
        self.client.post(reverse("timer_stop"), {"next": "/"})
        entry.refresh_from_db()
        self.assertFalse(entry.is_running)

    def test_manual_add_with_duration_via_view(self):
        self.client.force_login(self.member)
        start = at(self.monday, 9)
        response = self.client.post(reverse("entry_create"), {
            "description": "manual", "project": self.project.pk,
            "task": self.open_task.pk, "started_at": start.strftime("%Y-%m-%dT%H:%M"),
            "ended_at": "", "duration": "1:30",
            "week": self.monday.isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        entry = TimeEntry.objects.get(employee=self.member_emp)
        self.assertEqual(entry.duration(), timedelta(minutes=90))
        self.assertEqual(entry.source, TimeEntry.Source.MANUAL)

    def test_edit_entry_prefills_all_fields(self):
        entry = services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 9, 3),
            task=self.open_task, description="fix login",
        )
        self.client.force_login(self.member)
        response = self.client.get(reverse("entry_edit", args=[entry.pk]))
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        self.assertEqual(form.initial["description"], "fix login")
        self.assertEqual(form.initial["project"], self.project.pk)
        self.assertEqual(form.initial["task"], self.open_task.pk)
        self.assertEqual(form.initial["duration"], "00:03")
        self.assertContains(response, 'value="fix login"')
        self.assertContains(response, 'value="00:03"')
        self.assertContains(
            response,
            at(self.monday, 9).strftime("%Y-%m-%dT%H:%M"),
        )
        self.assertContains(
            response,
            at(self.monday, 9, 3).strftime("%Y-%m-%dT%H:%M"),
        )

    def test_format_duration_zero_padded(self):
        self.assertEqual(services.format_duration(3 * 60), "00:03")
        self.assertEqual(services.format_duration(90 * 60), "01:30")
        self.assertEqual(services.format_duration(0), "00:00")

    def test_long_timer_flag(self):
        TimeEntry.objects.create(
            employee=self.member_emp, project=self.project,
            started_at=timezone.now() - timedelta(hours=13),
        )
        self.client.force_login(self.member)
        for url in (reverse("dashboard"), reverse("entries")):
            response = self.client.get(url)
            self.assertContains(response, "over 12 hours")

    def test_rates_hidden_when_disabled(self):
        workspace = WorkspaceSettings.get_solo()
        self.assertFalse(workspace.rates_enabled)
        entry = services.create_manual_entry(
            self.member_emp, self.project,
            at(self.monday, 9), at(self.monday, 10),
            task=self.open_task, description="rated",
        )
        self.assertEqual(entry.rate_snapshot, Decimal("100.00"))
        self.client.force_login(self.member)
        for url in (reverse("dashboard"), reverse("entries"),
                    reverse("timesheet")):
            response = self.client.get(url)
            self.assertNotContains(response, "100.00")

    def test_superuser_without_employee_no_crash(self):
        root = User.objects.create_superuser(
            username="root", password=PASSWORD
        )
        self.client.force_login(root)
        for url in (reverse("dashboard"), reverse("entries"),
                    reverse("timesheet")):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
        self.assertContains(
            self.client.get(reverse("entries")),
            "not linked to an employee",
        )

    def test_bahasa_renders_tracking_pages(self):
        self.member_profile.language = "id"
        self.member_profile.save()
        self.client.force_login(self.member)
        response = self.client.get(reverse("entries"))
        self.assertContains(response, "Catatan saya")
        self.assertContains(response, "Tambah catatan")
        response = self.client.get(reverse("timesheet"))
        self.assertContains(response, "Lembar waktu")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Minggu ini")
