from django.urls import path

from . import views

urlpatterns = [
    path("entries/", views.entry_list, name="entries"),
    path("entries/add/", views.entry_create, name="entry_create"),
    path("entries/<int:pk>/edit/", views.entry_edit, name="entry_edit"),
    path("entries/<int:pk>/delete/", views.entry_delete,
         name="entry_delete"),
    path("entries/<int:pk>/continue/", views.entry_continue,
         name="entry_continue"),
    path("timer/start/", views.timer_start, name="timer_start"),
    path("timer/stop/", views.timer_stop, name="timer_stop"),
    path("timesheet/", views.timesheet, name="timesheet"),
]
