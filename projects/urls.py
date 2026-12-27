from django.urls import path

from . import views

urlpatterns = [
    path("clients/", views.client_list, name="console_client_list"),
    path("clients/add/", views.client_create, name="console_client_create"),
    path("clients/<int:pk>/edit/", views.client_edit,
         name="console_client_edit"),
    path("clients/<int:pk>/toggle-active/", views.client_toggle_active,
         name="console_client_toggle"),
    path("", views.project_list, name="console_project_list"),
    path("add/", views.project_create, name="console_project_create"),
    path("<int:pk>/edit/", views.project_edit, name="console_project_edit"),
    path("<int:pk>/members/", views.project_members,
         name="console_project_members"),
    path("<int:pk>/toggle-archive/", views.project_toggle_archive,
         name="console_project_toggle"),
    path("tasks/", views.task_list, name="console_task_list"),
    path("tasks/add/", views.task_create, name="console_task_create"),
    path("tasks/<int:pk>/edit/", views.task_edit, name="console_task_edit"),
    path("tasks/<int:pk>/toggle-archive/", views.task_toggle_archive,
         name="console_task_toggle"),
    path("tasks/<int:pk>/complete/", views.task_complete,
         name="task_complete"),
    path("tasks/<int:pk>/reopen/", views.task_reopen,
         name="task_reopen"),
    path("tags/", views.tag_list, name="console_tag_list"),
    path("tags/add/", views.tag_create, name="console_tag_create"),
    path("tags/<int:pk>/edit/", views.tag_edit, name="console_tag_edit"),
    path("tags/<int:pk>/toggle-active/", views.tag_toggle_active,
         name="console_tag_toggle"),
]
