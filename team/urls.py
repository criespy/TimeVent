from django.urls import path

from . import views

# Paths unchanged from their core era (Slice A move).
urlpatterns = [
    path("team/", views.team, name="team"),
    path("leave/", views.leave_list, name="leave_list"),
    path("leave/request/", views.leave_create, name="leave_create"),
    path("leave/<int:pk>/decide/", views.leave_decide,
         name="leave_decide"),
    path("leave/<int:pk>/cancel/", views.leave_cancel,
         name="leave_cancel"),
    path("console/skills/", views.skill_list,
         name="console_skill_list"),
    path("console/skills/categories/add/",
         views.skill_category_create,
         name="console_skill_category_create"),
    path("console/skills/categories/<int:pk>/edit/",
         views.skill_category_edit,
         name="console_skill_category_edit"),
    path("console/skills/categories/<int:pk>/toggle/",
         views.skill_category_toggle,
         name="console_skill_category_toggle"),
    path("console/skills/add/", views.skill_create,
         name="console_skill_create"),
    path("console/skills/<int:pk>/edit/", views.skill_edit,
         name="console_skill_edit"),
    path("console/skills/<int:pk>/toggle/", views.skill_toggle,
         name="console_skill_toggle"),
    path("employees/<int:pk>/skills/", views.employee_skills,
         name="employee_skills"),
]
