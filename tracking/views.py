from datetime import date, timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.permissions import get_profile

from . import services
from .forms import ManualEntryForm, TimerStartForm
from .models import TimeEntry


def employee_required(view):
    """Login + linked employee. A superuser without an employee
    profile gets a hint page instead of a crash."""

    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        profile = get_profile(request.user)
        if profile is None:
            return render(request, "tracking/no_employee.html", status=200)
        request.employee = profile.employee
        return view(request, *args, **kwargs)

    return wrapper


def _safe_next(request, fallback):
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if nxt and url_has_allowed_host_and_scheme(
        nxt, allowed_hosts={request.get_host()}
    ):
        return nxt
    return fallback


def _parse_week(request):
    raw = request.GET.get("week") or request.POST.get("week") or ""
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        day = timezone.localdate()
    return services.week_start(day)


def _week_context(monday):
    today = timezone.localdate()
    return {
        "monday": monday,
        "sunday": monday + timedelta(days=6),
        "prev_week": (monday - timedelta(days=7)).isoformat(),
        "next_week": (monday + timedelta(days=7)).isoformat(),
        "this_week": services.week_start(today).isoformat(),
        "is_current_week": monday == services.week_start(today),
        "days": [monday + timedelta(days=i) for i in range(7)],
    }


# ------------------------------------------------------------------- timer

@employee_required
@require_POST
def timer_start(request):
    form = TimerStartForm(request.POST, employee=request.employee)
    if form.is_valid():
        data = form.cleaned_data
        try:
            services.start_timer(
                request.employee,
                data["project"],
                task=data["task"],
                description=data["description"],
                tags=list(data["tags"]),
                billable=data["billable"],
            )
            messages.success(request, _("Timer started."))
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    else:
        messages.error(request, _("Could not start the timer."))
    return redirect(_safe_next(request, reverse("entries")))


@employee_required
@require_POST
def timer_stop(request):
    try:
        services.stop_timer(request.employee)
        messages.success(request, _("Timer stopped."))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(_safe_next(request, reverse("entries")))


@employee_required
@require_POST
def entry_continue(request, pk):
    entry = get_object_or_404(
        TimeEntry, pk=pk, employee=request.employee
    )
    try:
        services.continue_entry(request.employee, entry)
        messages.success(request, _("Timer started."))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(_safe_next(request, reverse("entries")))


# ----------------------------------------------------------------- entries

def _entries_context(request, monday, form=None):
    employee = request.employee
    range_start, range_end = services.week_range(monday)
    entries = list(
        services.own_entries_overlapping(employee, range_start, range_end)
    )
    totals = services.daily_totals(employee, monday)
    grouped = []
    for offset in range(7):
        day = monday + timedelta(days=offset)
        # An entry is listed on its local start day (entries that
        # started before this week but overlap it land on Monday);
        # daily totals still split by overlap.
        day_entries = [
            e for e in entries
            if max(timezone.localtime(e.started_at).date(), monday) == day
        ]
        grouped.append({
            "day": day,
            "entries": day_entries,
            "total_seconds": totals[offset],
            "is_today": day == timezone.localdate(),
        })
    running = services.running_entry(employee)
    context = _week_context(monday)
    context.update({
        "grouped_days": grouped,
        "week_total_seconds": sum(totals),
        "form": form or ManualEntryForm(employee=employee),
        "running_entry": running,
        "long_timer": bool(running and running.is_long_running),
    })
    return context


@employee_required
def entry_list(request):
    monday = _parse_week(request)
    return render(
        request, "tracking/entries.html",
        _entries_context(request, monday),
    )


@employee_required
@require_POST
def entry_create(request):
    monday = _parse_week(request)
    form = ManualEntryForm(request.POST, employee=request.employee)
    if form.is_valid():
        data = form.cleaned_data
        if data["ended_at"] is None:
            form.add_error(
                "ended_at",
                _("Give an end time or a duration for a manual entry."),
            )
        else:
            try:
                services.create_manual_entry(
                    request.employee,
                    data["project"],
                    data["started_at"],
                    data["ended_at"],
                    task=data["task"],
                    description=data["description"],
                    tags=list(data["tags"]),
                    billable=data["billable"],
                )
                messages.success(request, _("Entry added."))
                return redirect(f"{reverse('entries')}?week={monday}")
            except ValidationError as exc:
                form.add_error(None, exc)
    return render(
        request, "tracking/entries.html",
        _entries_context(request, monday, form=form),
    )


@employee_required
def entry_edit(request, pk):
    entry = get_object_or_404(
        TimeEntry.objects.select_related("project", "task")
        .prefetch_related("tags"),
        pk=pk, employee=request.employee,
    )
    form = ManualEntryForm(
        request.POST or None, employee=request.employee, entry=entry
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        ended_at = data["ended_at"]
        if ended_at is None and not entry.is_running:
            form.add_error(
                "ended_at",
                _("Give an end time or a duration for a manual entry."),
            )
        else:
            try:
                services.update_entry(
                    request.employee,
                    entry,
                    data["project"],
                    data["started_at"],
                    ended_at,
                    task=data["task"],
                    description=data["description"],
                    tags=list(data["tags"]),
                    billable=data["billable"],
                )
                messages.success(request, _("Entry updated."))
                monday = services.week_start(
                    timezone.localtime(entry.started_at).date()
                )
                return redirect(f"{reverse('entries')}?week={monday}")
            except ValidationError as exc:
                form.add_error(None, exc)
    return render(
        request, "tracking/entry_form.html",
        {"form": form, "entry": entry, "title": _("Edit entry")},
    )


@employee_required
@require_POST
def entry_delete(request, pk):
    entry = get_object_or_404(
        TimeEntry, pk=pk, employee=request.employee
    )
    monday = services.week_start(
        timezone.localtime(entry.started_at).date()
    )
    try:
        services.delete_entry(request.employee, entry)
        messages.success(request, _("Entry deleted."))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(f"{reverse('entries')}?week={monday}")


# --------------------------------------------------------------- timesheet

@employee_required
def timesheet(request):
    monday = _parse_week(request)
    employee = request.employee
    range_start, range_end = services.week_range(monday)
    entries = services.own_entries_overlapping(
        employee, range_start, range_end
    )
    now = timezone.now()
    rows = {}
    for entry in entries:
        key = (entry.project_id, entry.task_id)
        row = rows.setdefault(key, {
            "project": entry.project,
            "task": entry.task,
            "cells": [0] * 7,
            "total_seconds": 0,
        })
        for offset in range(7):
            day_start, day_end = services.day_range(
                monday + timedelta(days=offset)
            )
            seconds = services.overlap_seconds(
                entry, day_start, day_end, now
            )
            row["cells"][offset] += seconds
            row["total_seconds"] += seconds
    totals = services.daily_totals(employee, monday, now=now)
    context = _week_context(monday)
    context.update({
        "rows": sorted(
            rows.values(),
            key=lambda r: (r["project"].name,
                           r["task"].name if r["task"] else ""),
        ),
        "daily_totals": totals,
        "week_total_seconds": sum(totals),
    })
    return render(request, "tracking/timesheet.html", context)
