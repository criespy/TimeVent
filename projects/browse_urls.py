from django.urls import path

from . import views

# Non-console project view, mounted at /projects/ (the console
# master-data pages live under /console/projects/ via urls.py).
urlpatterns = [
    path("", views.project_browse_list, name="project_list"),
    path("kanban/", views.kanban, name="kanban"),
    path("<int:pk>/", views.project_browse_detail, name="project_detail"),
    path("<int:pk>/tasks/add/", views.project_task_add,
         name="project_task_add"),
    path("<int:pk>/archive-toggle/", views.project_archive_toggle,
         name="project_archive_toggle"),
]
