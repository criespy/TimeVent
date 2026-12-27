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
    path("timesheet/submit/", views.timesheet_submit,
         name="timesheet_submit"),
    path("timesheet/withdraw/", views.timesheet_withdraw,
         name="timesheet_withdraw"),
    path("approvals/", views.approvals, name="approvals"),
    path("team/", views.team, name="team"),
    path("reports/", views.reports, name="reports"),
    path("reports/export/", views.reports_export, name="reports_export"),
    path("approvals/bulk-close/", views.approvals_bulk_close,
         name="approvals_bulk_close"),
    path("approvals/<int:pk>/", views.approval_detail,
         name="approval_detail"),
    path("approvals/<int:pk>/decide/", views.approval_decide,
         name="approval_decide"),
    path("approvals/<int:pk>/unlock/", views.approval_unlock,
         name="approval_unlock"),
]
