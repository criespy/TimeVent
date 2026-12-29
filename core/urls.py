from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("healthz/", views.healthz, name="healthz"),
    path("", views.dashboard, name="dashboard"),
    path("login/", auth_views.LoginView.as_view(
        template_name="registration/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("change-password/", views.change_password,
         name="change_password"),
    path("verify-email/<str:token>/", views.verify_email,
         name="verify_email"),
    path("resend-verification/", views.resend_verification,
         name="resend_verification"),
    path("forgot-password/", views.forgot_password,
         name="forgot_password"),
    path("reset-password/<uidb64>/<token>/", views.reset_password,
         name="reset_password"),
    path("set-language/", views.set_language, name="set_language"),
    path("set-theme/", views.set_theme, name="set_theme"),
    path("console/", views.console_home, name="console_home"),
    path("console/employees/", views.employee_list,
         name="console_employee_list"),
    path("console/employees/add/", views.employee_create,
         name="console_employee_create"),
    path("console/employees/<int:pk>/edit/", views.employee_edit,
         name="console_employee_edit"),
    path("console/employees/<int:pk>/toggle-active/",
         views.employee_toggle_active, name="console_employee_toggle"),
    path("console/users/", views.user_list, name="console_user_list"),
    path("console/users/add/", views.user_add, name="console_user_add"),
    path("console/users/<int:pk>/edit/", views.user_edit,
         name="console_user_edit"),
    path("console/users/<int:pk>/resend-verification/",
         views.user_resend_verification,
         name="console_user_resend_verification"),
    path("console/settings/", views.settings_edit, name="console_settings"),
    path("console/email-settings/", views.email_settings_edit,
         name="console_email_settings"),
    path("console/audit/", views.audit_list, name="console_audit"),
]
