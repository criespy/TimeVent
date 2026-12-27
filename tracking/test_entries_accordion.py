"""My Entries per-day accordion: grouping, default open day, ?open=."""

from datetime import date, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.tests import PASSWORD, make_employee, make_user
from projects.models import Project

from . import services
from .models import TimeEntry
from .tests import at


class EntriesAccordionTests(TestCase):
    def setUp(self):
        self.emp = make_employee("Member", "m@example.com")
        self.user, _ = make_user(self.emp, "member")
        self.project = Project.objects.create(name="Alpha")
        self.project.members.add(self.emp)
        self.today = timezone.localdate()
        self.monday = services.week_start(self.today)
        self.client.login(username="member", password=PASSWORD)

    def entry(self, day, hour, hours=1, description="work"):
        return TimeEntry.objects.create(
            employee=self.emp, project=self.project,
            started_at=at(day, hour), ended_at=at(day, hour + hours),
            description=description,
        )

    def get(self, params=""):
        response = self.client.get(reverse("entries") + params)
        self.assertEqual(response.status_code, 200)
        return response

    def open_days(self, response):
        return [
            g["day"] for g in response.context["grouped_days"] if g["is_open"]
        ]

    def test_today_expanded_by_default_others_shrunk(self):
        self.entry(self.today, 0, description="today early")
        if self.today > self.monday:
            self.entry(self.monday, 9, description="monday work")
        response = self.get()
        self.assertEqual(self.open_days(response), [self.today])
        html = response.content.decode()
        self.assertEqual(html.count("accordion-collapse collapse show"), 1)
        self.assertEqual(html.count('data-bs-parent="#entries-accordion"'), 7)
        self.assertIn("Today ·", html)
        self.assertIn("today early", html)
        # Actions survive inside the card body.
        self.assertIn("Continue", html)
        self.assertIn("Edit", html)
        self.assertIn("Delete", html)
        self.assertIn("Add entry", html)

    def test_days_and_entries_newest_first_with_counts_and_totals(self):
        past_monday = self.monday - timedelta(days=14)
        self.entry(past_monday, 9, hours=2, description="mon morning")
        self.entry(past_monday, 13, hours=1, description="mon afternoon")
        self.entry(past_monday + timedelta(days=2), 9, hours=3,
                   description="wed work")
        response = self.get(f"?week={past_monday}")
        groups = response.context["grouped_days"]
        self.assertEqual(
            [g["day"] for g in groups],
            [past_monday + timedelta(days=offset)
             for offset in range(6, -1, -1)],
        )
        wed = groups[4]
        mon = groups[6]
        self.assertEqual(wed["entry_count"], 1)
        self.assertEqual(wed["total_seconds"], 3 * 3600)
        self.assertEqual(mon["entry_count"], 2)
        self.assertEqual(mon["total_seconds"], 3 * 3600)
        self.assertEqual(
            [e.description for e in mon["entries"]],
            ["mon afternoon", "mon morning"],
        )
        # No today in a past week: most recent day with entries opens.
        self.assertEqual(self.open_days(response),
                         [past_monday + timedelta(days=2)])

    def test_monday_today_is_first_card(self):
        # Regression: newest-first put a Monday today at the bottom.
        monday = date(2026, 12, 28)
        self.assertEqual(monday.weekday(), 0)
        self.entry(monday, 9, description="monday today work")
        with patch("django.utils.timezone.localdate",
                   return_value=monday):
            response = self.get()
        groups = response.context["grouped_days"]
        self.assertEqual(
            [g["day"] for g in groups],
            [monday + timedelta(days=offset) for offset in range(7)],
        )
        self.assertTrue(groups[0]["is_today"])
        self.assertEqual(self.open_days(response), [monday])

    def test_today_first_then_past_descending_future_ascending(self):
        monday = date(2026, 12, 28)
        wednesday = monday + timedelta(days=2)
        self.entry(monday, 9, description="monday work")
        self.entry(wednesday, 9, description="wednesday work")
        with patch("django.utils.timezone.localdate",
                   return_value=wednesday):
            response = self.get()
        groups = response.context["grouped_days"]
        self.assertEqual(
            [g["day"] for g in groups],
            [wednesday,
             monday + timedelta(days=1), monday,
             monday + timedelta(days=3), monday + timedelta(days=4),
             monday + timedelta(days=5), monday + timedelta(days=6)],
        )
        self.assertTrue(groups[0]["is_today"])
        self.assertEqual(self.open_days(response), [wednesday])

    def test_open_param_expands_that_day_only(self):
        past_monday = self.monday - timedelta(days=14)
        self.entry(past_monday, 9)
        self.entry(past_monday + timedelta(days=2), 9)
        response = self.get(f"?week={past_monday}&open={past_monday}")
        self.assertEqual(self.open_days(response), [past_monday])
        # Invalid / out-of-week values fall back to the default.
        response = self.get(f"?week={past_monday}&open=banana")
        self.assertEqual(self.open_days(response),
                         [past_monday + timedelta(days=2)])
        response = self.get(f"?week={past_monday}&open={self.today}")
        self.assertEqual(self.open_days(response),
                         [past_monday + timedelta(days=2)])

    def test_running_entry_day_total_and_badge(self):
        started = timezone.now() - timedelta(minutes=30)
        TimeEntry.objects.create(
            employee=self.emp, project=self.project,
            started_at=started,
            description="running now",
        )
        response = self.get()
        groups = response.context["grouped_days"]
        running_groups = [g for g in groups if g["has_running"]]
        self.assertEqual(len(running_groups), 1)
        # Day total counts the running entry up to now (split at
        # midnight, so just after 00:00 only today's slice shows).
        self.assertGreater(running_groups[0]["total_seconds"], 0)
        if timezone.localtime(started).date() == self.today:
            self.assertGreaterEqual(
                running_groups[0]["total_seconds"], 25 * 60
            )
        self.assertEqual(self.open_days(response),
                         [running_groups[0]["day"]])
        self.assertIn("Running", response.content.decode())

    def test_locked_day_badge(self):
        past_monday = self.monday - timedelta(days=14)
        self.entry(past_monday, 9)
        services.submit_week(self.emp, past_monday)
        response = self.get(f"?week={past_monday}")
        mon = [g for g in response.context["grouped_days"]
               if g["day"] == past_monday][0]
        self.assertTrue(mon["has_locked"])
        self.assertIn("Locked", response.content.decode())

    def test_empty_week_still_renders_all_days(self):
        response = self.get()
        groups = response.context["grouped_days"]
        self.assertEqual(len(groups), 7)
        self.assertTrue(all(g["entry_count"] == 0 for g in groups))
        self.assertEqual(self.open_days(response), [self.today])
        self.assertIn("No entries.", response.content.decode())

    def test_delete_redirect_reopens_entry_day(self):
        past_monday = self.monday - timedelta(days=14)
        entry = self.entry(past_monday + timedelta(days=1), 9)
        response = self.client.post(
            reverse("entry_delete", args=[entry.pk])
        )
        self.assertRedirects(
            response,
            f"{reverse('entries')}?week={past_monday}"
            f"&open={past_monday + timedelta(days=1)}",
            fetch_redirect_response=False,
        )
