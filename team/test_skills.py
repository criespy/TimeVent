"""Skills: categories, 1-5 scores, assessment permissions."""

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from core.models import UserProfile
from core.tests import make_employee, make_user

from .models import EmployeeSkill, Skill, SkillCategory


class SkillTests(TestCase):
    def setUp(self):
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(
            self.admin_emp, "admin1", UserProfile.Role.ADMIN
        )
        self.manager_emp = make_employee("Manager", "m@example.com")
        self.manager, _ = make_user(
            self.manager_emp, "manager", UserProfile.Role.MANAGER
        )
        self.alice_emp = make_employee(
            "Alice", "alice@example.com", manager=self.manager_emp
        )
        self.alice, _ = make_user(self.alice_emp, "alice")
        self.bob_emp = make_employee("Bob", "bob@example.com")
        self.bob, _ = make_user(self.bob_emp, "bob")
        self.category = SkillCategory.objects.create(
            name="Programming"
        )
        self.python = Skill.objects.create(
            category=self.category, name="Python"
        )
        self.docker = Skill.objects.create(
            category=self.category, name="Docker"
        )

    def test_admin_creates_category_and_skill(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("console_skill_category_create"),
            {"name": "Infrastructure", "sort_order": 2, "active": "on"},
        )
        self.assertEqual(response.status_code, 302)
        category = SkillCategory.objects.get(name="Infrastructure")
        response = self.client.post(
            reverse("console_skill_create"),
            {"category": category.pk, "name": "Linux",
             "description": "", "active": "on"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Skill.objects.filter(name="Linux").exists())
        response = self.client.get(reverse("console_skill_list"))
        self.assertContains(response, "Programming")
        self.assertContains(response, "Python")

    def test_member_cannot_open_console_skills(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("console_skill_list"))
        self.assertIn(response.status_code, (302, 403))

    def test_manager_scores_report_self_read_only(self):
        url = reverse("employee_skills", args=[self.alice_emp.pk])
        self.client.force_login(self.manager)
        response = self.client.post(
            url, {"skill": self.python.pk, "score": 4,
                  "note": "solid"}
        )
        self.assertEqual(response.status_code, 302)
        es = EmployeeSkill.objects.get(
            employee=self.alice_emp, skill=self.python
        )
        self.assertEqual(es.score, 4)
        self.assertEqual(es.assessed_by, self.manager_emp)
        # Update + remove.
        self.client.post(url, {"skill": self.python.pk, "score": 5})
        es.refresh_from_db()
        self.assertEqual(es.score, 5)
        # Self: read-only, POST forbidden.
        self.client.force_login(self.alice)
        response = self.client.get(url)
        self.assertContains(response, "5 · Expert")
        response = self.client.post(
            url, {"skill": self.docker.pk, "score": 3}
        )
        self.assertEqual(response.status_code, 403)
        # Outsider: no access at all.
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(url).status_code, 403)
        # Manager removes with score 0.
        self.client.force_login(self.manager)
        self.client.post(url, {"skill": self.python.pk, "score": 0})
        self.assertFalse(
            EmployeeSkill.objects.filter(
                employee=self.alice_emp, skill=self.python
            ).exists()
        )

    def test_score_range_enforced(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeSkill.objects.create(
                    employee=self.alice_emp, skill=self.python,
                    score=6,
                )

    def test_dashboard_top_skills_and_team_finder(self):
        EmployeeSkill.objects.create(
            employee=self.alice_emp, skill=self.python, score=4
        )
        EmployeeSkill.objects.create(
            employee=self.alice_emp, skill=self.docker, score=2
        )
        self.client.force_login(self.manager)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Python 4")
        response = self.client.get(
            reverse("team")
            + f"?skill={self.python.pk}&min_score=3"
        )
        self.assertContains(response, "Alice · 4")
        response = self.client.get(
            reverse("team")
            + f"?skill={self.docker.pk}&min_score=3"
        )
        self.assertContains(response, "No one in scope matches.")
        # Own skills on own dashboard.
        self.client.force_login(self.alice)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "My skills")
        self.assertContains(response, "Docker 2")


class SkillBarAjaxTests(SkillTests):
    def test_ajax_save_returns_json_and_bar_markup(self):
        url = reverse("employee_skills", args=[self.alice_emp.pk])
        self.client.force_login(self.manager)
        response = self.client.get(url)
        self.assertContains(response, "skill-seg")
        self.assertNotContains(response, "<select name=\"score\"")
        response = self.client.post(
            url, {"skill": self.python.pk, "score": 3},
            HTTP_X_REQUESTED_WITH="fetch",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "score": 3})
        response = self.client.post(
            url, {"skill": self.python.pk, "score": 9},
            HTTP_X_REQUESTED_WITH="fetch",
        )
        self.assertEqual(response.status_code, 400)
