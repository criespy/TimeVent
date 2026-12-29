from django.urls import path

from . import views

urlpatterns = [
    path("projects/<int:project_pk>/milestones/add/",
         views.milestone_create, name="milestone_create"),
    path("milestones/<int:pk>/edit/", views.milestone_edit,
         name="milestone_edit"),
    path("milestones/<int:pk>/toggle/", views.milestone_toggle_complete,
         name="milestone_toggle"),
    path("milestones/<int:pk>/delete/", views.milestone_delete,
         name="milestone_delete"),
]
