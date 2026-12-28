from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from projects.models import Project

from .models import AuditLog, Employee, UserProfile, WorkspaceSettings

User = get_user_model()
PASSWORD = "Str0ng!Passw0rd42"


def make_employee(name, email, **kwargs):
    return Employee.objects.create(name=name, email=email, **kwargs)


def make_user(employee, username, role=UserProfile.Role.MEMBER,
              language="en"):
    user = User.objects.create_user(username=username, password=PASSWORD)
    profile = UserProfile.objects.create(
        user=user, employee=employee, role=role, language=language
    )
    return user, profile


class AuthTests(TestCase):
    def setUp(self):
        self.emp = make_employee("Member One", "member@example.com")
        self.user, self.profile = make_user(self.emp, "member1")

    def test_dashboard_requires_login(self):
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(
            response, f"{reverse('login')}?next={reverse('dashboard')}"
        )

    def test_login_page_renders(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Log in")

    def test_login_and_dashboard(self):
        self.assertTrue(self.client.login(username="member1",
                                          password=PASSWORD))
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Member One")

    def test_no_public_registration(self):
        for url in ("/register/", "/signup/", "/console/users/add/"):
            response = self.client.get(url)
            self.assertIn(response.status_code, (302, 404))


class SidebarLayoutTests(TestCase):
    def setUp(self):
        self.emp = make_employee("Member One", "member@example.com",
                                 department="Engineering")
        self.user, self.profile = make_user(self.emp, "member1")
        self.client.force_login(self.user)

    def test_floating_sidebar_no_top_header_user_submenu(self):
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "navbar-vertical")
        self.assertContains(response, "navbar-floating")
        self.assertNotContains(response, "navbar-expand-md")
        self.assertContains(response, "sidebar-user dropup")
        for name in ("set_language", "set_theme", "logout"):
            self.assertContains(response, f'action="{reverse(name)}"')
        # Initials avatar + name + role/department in the submenu.
        self.assertContains(response, ">MO<")
        self.assertContains(response, "Member One")
        self.assertContains(response, "Engineering")

    def test_logo_64_and_title_both_shown(self):
        workspace = WorkspaceSettings.get_solo()
        workspace.app_name = "A Very Long Application Title That Wraps"
        workspace.logo = "logos/example.png"
        workspace.save()
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, 'class="brand-logo"')
        self.assertContains(response, 'width="64" height="64"')
        self.assertContains(
            response,
            '<span class="brand-title">'
            "A Very Long Application Title That Wraps</span>",
        )

    def test_no_logo_default_icon_and_title(self):
        response = self.client.get(reverse("dashboard"))
        self.assertContains(
            response,
            '<img class="brand-logo" src="/static/img/timevent-icon.svg"',
        )
        self.assertContains(response, 'class="brand-title"')

    def test_menu_icons_member(self):
        response = self.client.get(reverse("dashboard"))
        # Sprite symbols defined once + a use per visible menu item.
        for icon in ("layout-dashboard", "clock", "calendar-week",
                     "folder", "chart-bar", "language", "moon",
                     "logout"):
            self.assertContains(response, f'id="icon-{icon}"', count=1)
            self.assertContains(response, f'href="#icon-{icon}"')
        # Member: no Team/Approvals/Console icons in the menu.
        for icon in ("users", "checks", "settings"):
            self.assertNotContains(response, f'href="#icon-{icon}"')

    def test_menu_icons_manager_and_admin(self):
        mgr_emp = make_employee("Manager", "mgr@example.com")
        self.emp.manager = mgr_emp
        self.emp.save()
        mgr, _ = make_user(mgr_emp, "manager1", UserProfile.Role.MANAGER)
        self.client.force_login(mgr)
        response = self.client.get(reverse("dashboard"))
        for icon in ("users", "checks"):
            self.assertContains(response, f'href="#icon-{icon}"')
        self.assertNotContains(response, 'href="#icon-settings"')

        admin_emp = make_employee("Admin", "a@example.com")
        admin, _ = make_user(admin_emp, "admin1", UserProfile.Role.ADMIN)
        self.client.force_login(admin)
        response = self.client.get(reverse("dashboard"))
        for icon in ("terminal-2", "home", "id-badge", "user-cog",
                     "building", "folder-cog", "list-check", "tags",
                     "settings", "history"):
            self.assertContains(response, f'href="#icon-{icon}"')

    def test_console_expandable_submenu(self):
        admin_emp = make_employee("Admin", "a@example.com")
        admin, _ = make_user(admin_emp, "admin1", UserProfile.Role.ADMIN)
        self.client.force_login(admin)
        # Dashboard: submenu present but collapsed.
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, 'href="#console-submenu"')
        self.assertContains(response, 'data-bs-toggle="collapse"')
        self.assertContains(response, 'aria-expanded="false"')
        self.assertContains(response, 'class="collapse" id="console-submenu"')
        self.assertContains(response, "nav-submenu")
        # Console page: auto-expanded, child active.
        response = self.client.get(reverse("console_settings"))
        self.assertContains(response, 'aria-expanded="true"')
        self.assertContains(
            response, 'class="collapse show" id="console-submenu"')
        self.assertContains(response, 'nav-item active"><a class="nav-link" '
                                      f'href="{reverse("console_settings")}"')
        # Member: no console submenu at all.
        self.client.force_login(self.user)
        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, "console-submenu")

    def test_favicon_from_logo_and_fallback(self):
        workspace = WorkspaceSettings.get_solo()
        workspace.logo = "logo/example.png"
        workspace.save()
        self.assertEqual(workspace.favicon_type, "image/png")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(
            response,
            f'<link rel="icon" href="{workspace.logo.url}" '
            'type="image/png">')
        # Login page (anonymous) gets it too.
        self.client.logout()
        response = self.client.get(reverse("login"))
        self.assertContains(response, f'href="{workspace.logo.url}"')
        # No logo: default icon fallback, no broken link.
        workspace.logo = None
        workspace.save()
        response = self.client.get(reverse("login"))
        self.assertContains(
            response,
            '<link rel="icon" href="/static/img/timevent-icon.svg" '
            'type="image/svg+xml">')

    def test_login_page_has_no_sidebar(self):
        self.client.logout()
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "navbar-floating")
        self.assertNotContains(response, 'class="sidebar-user')


class ConsolePermissionTests(TestCase):
    def setUp(self):
        self.member_emp = make_employee("Member", "m@example.com")
        self.member, _ = make_user(self.member_emp, "member")
        self.manager_emp = make_employee("Manager", "mgr@example.com")
        self.manager, _ = make_user(self.manager_emp, "manager",
                                    UserProfile.Role.MANAGER)
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(self.admin_emp, "admin1",
                                  UserProfile.Role.ADMIN)
        self.superuser = User.objects.create_superuser(
            "root", "root@example.com", PASSWORD
        )

    def test_member_cannot_open_console(self):
        self.client.force_login(self.member)
        for name in ("console_home", "console_employee_list",
                     "console_user_list", "console_settings",
                     "console_project_list"):
            self.assertEqual(
                self.client.get(reverse(name)).status_code, 403, name
            )

    def test_manager_cannot_open_console(self):
        self.client.force_login(self.manager)
        self.assertEqual(
            self.client.get(reverse("console_home")).status_code, 403
        )

    def test_admin_can_open_console(self):
        self.client.force_login(self.admin)
        for name in ("console_home", "console_employee_list",
                     "console_user_list", "console_settings",
                     "console_project_list", "console_audit"):
            self.assertEqual(
                self.client.get(reverse(name)).status_code, 200, name
            )

    def test_superuser_without_profile_can_open_console(self):
        self.client.force_login(self.superuser)
        self.assertEqual(
            self.client.get(reverse("console_home")).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("dashboard")).status_code, 200
        )


class AddUserTests(TestCase):
    def setUp(self):
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(self.admin_emp, "admin1",
                                  UserProfile.Role.ADMIN)
        self.client.force_login(self.admin)
        self.new_emp = make_employee("New Person", "new@example.com")

    def test_create_account_atomically(self):
        response = self.client.post(reverse("console_user_add"), {
            "form_kind": "create",
            "employee": self.new_emp.pk,
            "username": "newperson",
            "role": "MEMBER",
            "language": "id",
            "password": PASSWORD,
        })
        self.assertRedirects(response, reverse("console_user_list"))
        user = User.objects.get(username="newperson")
        self.assertEqual(user.profile.employee, self.new_emp)
        self.assertEqual(user.profile.language, "id")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertTrue(
            AuditLog.objects.filter(action="user.create").exists()
        )

    def test_create_account_duplicate_username_rejected(self):
        response = self.client.post(reverse("console_user_add"), {
            "form_kind": "create",
            "employee": self.new_emp.pk,
            "username": "admin1",
            "role": "MEMBER",
            "language": "en",
            "password": PASSWORD,
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            UserProfile.objects.filter(employee=self.new_emp).exists()
        )

    def test_employee_with_account_not_offered(self):
        response = self.client.get(reverse("console_user_add"))
        form = response.context["create_form"]
        self.assertNotIn(
            self.admin_emp, list(form.fields["employee"].queryset)
        )
        self.assertIn(self.new_emp, list(form.fields["employee"].queryset))

    def test_link_existing_superuser_keeps_password(self):
        superuser = User.objects.create_superuser(
            "boss", "boss@example.com", PASSWORD
        )
        old_hash = superuser.password
        response = self.client.post(reverse("console_user_add"), {
            "form_kind": "link",
            "user": superuser.pk,
            "employee": self.new_emp.pk,
            "role": "ADMIN",
        })
        self.assertRedirects(response, reverse("console_user_list"))
        superuser.refresh_from_db()
        self.assertEqual(superuser.password, old_hash)
        self.assertEqual(superuser.profile.employee, self.new_emp)
        self.assertTrue(
            AuditLog.objects.filter(action="user.link").exists()
        )


class SettingsTests(TestCase):
    def setUp(self):
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(self.admin_emp, "admin1",
                                  UserProfile.Role.ADMIN)
        self.client.force_login(self.admin)

    def test_defaults(self):
        workspace = WorkspaceSettings.get_solo()
        self.assertEqual(workspace.app_name, "expertpath.id TimeVent")
        self.assertTrue(workspace.approval_enabled)
        self.assertFalse(workspace.rates_enabled)
        self.assertEqual(workspace.default_language, "en")

    def test_singleton(self):
        first = WorkspaceSettings.get_solo()
        second = WorkspaceSettings(app_name="Other")
        second.save()
        self.assertEqual(WorkspaceSettings.objects.count(), 1)
        self.assertEqual(second.pk, first.pk)

    def test_toggle_approval_and_rates_audited(self):
        response = self.client.post(reverse("console_settings"), {
            "app_name": "TimeVent",
            "primary_colour": "#0b3d5c",
            "accent_colour": "#f2b705",
            "rates_enabled": "on",
            "default_language": "en",
            # approval_enabled absent = off
        })
        self.assertRedirects(response, reverse("console_settings"))
        workspace = WorkspaceSettings.get_solo()
        self.assertFalse(workspace.approval_enabled)
        self.assertTrue(workspace.rates_enabled)
        entry = AuditLog.objects.get(action="settings.update")
        self.assertIn("approval True->False", entry.summary)
        self.assertIn("rates False->True", entry.summary)


    def test_accent_colour_wired_into_ui(self):
        workspace = WorkspaceSettings.get_solo()
        workspace.accent_colour = "#12ab34"
        workspace.save()
        response = self.client.get(reverse("console_settings"))
        # Active-nav bar/icon, hours progress bars, timer card.
        self.assertContains(
            response, "inset 3px 0 0 #12ab34"
        )
        self.assertContains(
            response, ".progress-bar:not(.bg-green)"
        )
        self.assertContains(response, "timer-running-card")
        self.assertContains(
            response,
            "Active menu item, hours progress bars",
        )

    def test_logo_preview_on_settings_page(self):
        workspace = WorkspaceSettings.get_solo()
        workspace.logo = "logo/example.png"
        workspace.save()
        response = self.client.get(reverse("console_settings"))
        self.assertContains(response, 'id="logo-preview-box"')
        self.assertContains(response, 'id="logo-preview"')
        self.assertContains(response, 'id="logo-preview-favicon"')
        self.assertContains(response, workspace.logo.url)
        # Live-preview JS hook + clear checkbox reflected.
        self.assertContains(response, "URL.createObjectURL")
        self.assertContains(response, 'id="logo-clear_id"')
        # No logo yet: preview box hidden, JS still wired.
        workspace.logo = None
        workspace.save()
        response = self.client.get(reverse("console_settings"))
        self.assertContains(response, 'id="logo-preview-box"')
        self.assertContains(response, "hidden")


class LanguageTests(TestCase):
    def setUp(self):
        self.emp = make_employee("Member One", "member@example.com")
        self.user, self.profile = make_user(self.emp, "member1")

    def test_english_default(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "My active projects")

    def test_switch_to_bahasa_persists(self):
        self.client.force_login(self.user)
        self.client.post(reverse("set_language"),
                         {"language": "id", "next": "/"})
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.language, "id")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Proyek aktif saya")
        self.assertNotContains(response, "My active projects")

    def test_bahasa_profile_applied_on_login(self):
        self.profile.language = "id"
        self.profile.save()
        self.assertTrue(self.client.login(username="member1",
                                          password=PASSWORD))
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Proyek aktif saya")

    def test_invalid_language_falls_back_to_english(self):
        self.client.force_login(self.user)
        self.client.post(reverse("set_language"),
                         {"language": "xx", "next": "/"})
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.language, "en")

    def test_theme_switch_persists(self):
        self.client.force_login(self.user)
        self.client.post(reverse("set_theme"),
                         {"theme": "dark", "next": "/"})
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.theme, "dark")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, 'data-bs-theme="dark"')


class EmployeeArchiveTests(TestCase):
    def setUp(self):
        self.admin_emp = make_employee("Admin", "a@example.com")
        self.admin, _ = make_user(self.admin_emp, "admin1",
                                  UserProfile.Role.ADMIN)
        self.client.force_login(self.admin)
        self.emp = make_employee("Person", "p@example.com")

    def test_archive_and_reactivate(self):
        self.client.post(reverse("console_employee_toggle",
                                 args=[self.emp.pk]))
        self.emp.refresh_from_db()
        self.assertFalse(self.emp.active)
        self.client.post(reverse("console_employee_toggle",
                                 args=[self.emp.pk]))
        self.emp.refresh_from_db()
        self.assertTrue(self.emp.active)
        self.assertTrue(Employee.objects.filter(pk=self.emp.pk).exists())

    def test_employee_photo_upload_and_avatar(self):
        import io

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (8, 8), (11, 61, 92)).save(buf, "PNG")
        photo = SimpleUploadedFile(
            "person.png", buf.getvalue(), content_type="image/png"
        )
        with self.settings(MEDIA_ROOT="/tmp/timevent-test-media"):
            response = self.client.post(
                reverse("console_employee_edit", args=[self.emp.pk]),
                {
                    "name": "Person",
                    "email": "p@example.com",
                    "department": "",
                    "manager": "",
                    "active": "on",
                    "photo": photo,
                },
            )
            self.assertRedirects(
                response, reverse("console_employee_list")
            )
            self.emp.refresh_from_db()
            self.assertTrue(self.emp.photo)
            self.assertIn("employee_photos/", self.emp.photo.name)
        # Initials + stable colour when no photo.
        other = make_employee("Budi Santoso", "b@example.com")
        self.assertEqual(other.initials, "BS")
        self.assertEqual(
            other.avatar_colour,
            make_employee("Budi Santoso", "b2@example.com").avatar_colour,
        )

    def test_manager_cycle_rejected(self):
        boss = make_employee("Boss", "boss@example.com",
                             manager=self.emp)
        self.emp.manager = boss
        with self.assertRaises(Exception):
            self.emp.full_clean()

    def test_dashboard_counts_visible_projects_only(self):
        member_emp = make_employee("Member", "m@example.com")
        member, _ = make_user(member_emp, "member")
        assigned = Project.objects.create(name="Assigned")
        assigned.members.add(member_emp)
        Project.objects.create(name="Secret")
        self.client.force_login(member)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.context["my_projects"], 1)
