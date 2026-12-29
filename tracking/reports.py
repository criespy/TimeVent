"""Team monitoring + reports aggregation and export (Slice 4).

All totals clip entries to the selected local date range
(Asia/Jakarta), so an entry crossing midnight or the range boundary
contributes only its overlapping seconds — report totals always equal
the sum of the detailed rows for the same filters.
"""

import csv
import io
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import Employee, UserProfile, WorkspaceSettings
from core.permissions import is_admin
from projects.models import Project, Task

from . import services
from .models import TimeEntry, WeeklySubmission

PRESETS = ("this_week", "last_week", "this_month", "custom")


def is_managerish(user, employee):
    profile = getattr(user, "profile", None) if user else None
    return bool(
        is_admin(user)
        or (profile and profile.role in (
            UserProfile.Role.ADMIN, UserProfile.Role.MANAGER))
        or (employee and employee.direct_reports.exists())
    )


def team_employees(user, employee):
    """Team page scope: admin = everyone, manager = direct reports
    only (own entries excluded)."""
    if is_admin(user):
        return Employee.objects.filter(active=True).order_by("name")
    return Employee.objects.filter(
        manager=employee, active=True
    ).order_by("name")


def report_employees(user, employee):
    """Reports scope: member = own, manager = own + direct reports,
    admin = everyone."""
    if is_admin(user):
        return Employee.objects.filter(active=True).order_by("name")
    if is_managerish(user, employee):
        return Employee.objects.filter(
            Q(pk=employee.pk) | Q(manager=employee), active=True
        ).order_by("name")
    return Employee.objects.filter(pk=employee.pk)


def show_amounts(user, employee):
    """Amounts only when rates are enabled, and never for members
    (proposal §3.5)."""
    return bool(
        WorkspaceSettings.get_solo().rates_enabled
        and is_managerish(user, employee)
    )


def _parse_date(raw):
    try:
        return date.fromisoformat(raw or "")
    except ValueError:
        return None


def parse_filters(request, employees):
    """Shared filter parsing for team/reports/export.

    Returns a dict with resolved local dates plus validated
    project/member/task/billable selections (selections outside the
    caller's scope are dropped, never honoured)."""
    today = timezone.localdate()
    preset = request.GET.get("preset") or ""
    date_from = _parse_date(request.GET.get("from"))
    date_to = _parse_date(request.GET.get("to"))
    if preset not in PRESETS:
        preset = "custom" if (date_from or date_to) else "this_week"
    if preset == "this_week":
        date_from = services.week_start(today)
        date_to = date_from + timedelta(days=6)
    elif preset == "last_week":
        date_from = services.week_start(today) - timedelta(days=7)
        date_to = date_from + timedelta(days=6)
    elif preset == "this_month":
        date_from = today.replace(day=1)
        next_month = (date_from + timedelta(days=32)).replace(day=1)
        date_to = next_month - timedelta(days=1)
    else:  # custom
        date_from = date_from or services.week_start(today)
        date_to = date_to or date_from + timedelta(days=6)
        if date_to < date_from:
            date_from, date_to = date_to, date_from

    employee_ids = list(employees.values_list("pk", flat=True))
    member = None
    raw_member = request.GET.get("member") or ""
    if raw_member.isdigit() and int(raw_member) in employee_ids:
        member = employees.get(pk=int(raw_member))

    # Projects/tasks the scoped employees have entries on (or are
    # members of) — a manager need not be a project member to
    # monitor their team's work on it.
    projects = Project.objects.filter(
        Q(memberships__employee_id__in=employee_ids)
        | Q(time_entries__employee_id__in=employee_ids)
    ).distinct().order_by("name")
    project = None
    raw_project = request.GET.get("project") or ""
    if raw_project.isdigit():
        project = projects.filter(pk=int(raw_project)).first()

    tasks = Task.objects.filter(
        Q(project__in=projects)
        | Q(time_entries__employee_id__in=employee_ids)
    ).select_related("project").distinct().order_by("project__name", "name")
    if project is not None:
        tasks = tasks.filter(project=project)
    task = None
    raw_task = request.GET.get("task") or ""
    if raw_task.isdigit():
        task = tasks.filter(pk=int(raw_task)).first()

    billable = request.GET.get("billable") or ""
    if billable not in ("yes", "no"):
        billable = ""

    range_start, _ = services.day_range(date_from)
    _, range_end = services.day_range(date_to)
    return {
        "preset": preset,
        "date_from": date_from,
        "date_to": date_to,
        "range_start": range_start,
        "range_end": range_end,
        "employees": employees,
        "member": member,
        "project": project,
        "task": task,
        "task_none": raw_task == "none",
        "billable": billable,
        "projects": projects,
        "tasks": tasks,
    }


def filtered_entries(filters, now=None):
    """Entries overlapping the range, scoped + filtered, each with
    ``range_seconds`` (clipped) and ``amount`` attached."""
    now = now or timezone.now()
    qs = (
        TimeEntry.objects.filter(
            employee__in=filters["employees"],
            started_at__lt=filters["range_end"],
        )
        .filter(
            Q(ended_at__isnull=True)
            | Q(ended_at__gt=filters["range_start"])
        )
        .select_related("employee", "project", "task")
        .prefetch_related("tags")
        .order_by("started_at", "pk")
    )
    if filters["member"] is not None:
        qs = qs.filter(employee=filters["member"])
    if filters["project"] is not None:
        qs = qs.filter(project=filters["project"])
    if filters["task"] is not None:
        qs = qs.filter(task=filters["task"])
    elif filters["task_none"]:
        qs = qs.filter(task__isnull=True)
    if filters["billable"] == "yes":
        qs = qs.filter(billable=True)
    elif filters["billable"] == "no":
        qs = qs.filter(billable=False)
    entries = []
    for entry in qs:
        entry.range_seconds = services.overlap_seconds(
            entry, filters["range_start"], filters["range_end"], now
        )
        entry.amount = (
            Decimal(str(entry.range_seconds)) / Decimal(3600)
            * entry.rate_snapshot
            if entry.rate_snapshot is not None else None
        )
        entries.append(entry)
    return entries


def _share(seconds, total):
    return round(100.0 * seconds / total, 1) if total else 0.0


def team_context(request, employee, filters):
    entries = filtered_entries(filters)
    total = sum(e.range_seconds for e in entries)
    now = timezone.now()

    # Per-task progress.
    task_rows = {}
    for e in entries:
        key = e.task_id
        row = task_rows.setdefault(key, {
            "task_id": e.task_id if e.task_id else "none",
            "task_name": e.task.name if e.task else _("(no task)"),
            "project_name": e.project.name,
            "seconds": 0, "entries": 0, "last_activity": None,
            "members": defaultdict(int), "amount": Decimal(0),
        })
        row["seconds"] += e.range_seconds
        row["entries"] += 1
        row["members"][e.employee.name] += e.range_seconds
        if e.amount is not None:
            row["amount"] += e.amount
        activity = e.ended_at or now
        if row["last_activity"] is None or activity > row["last_activity"]:
            row["last_activity"] = activity
    tasks = sorted(
        task_rows.values(),
        key=lambda r: r["last_activity"], reverse=True,
    )
    for row in tasks:
        row["share"] = _share(row["seconds"], total)
        row["member_breakdown"] = sorted(
            row["members"].items(), key=lambda kv: -kv[1]
        )
    # Schedule/status from all-time actuals (not just the range).
    from projects import task_progress

    task_objs = {
        t.pk: t
        for t in task_progress.enrich_tasks(
            Task.objects.filter(
                pk__in=[r["task_id"] for r in tasks
                        if r["task_id"] != "none"]
            ).select_related("project").prefetch_related("assignees")
        )
    }
    for row in tasks:
        task = task_objs.get(row["task_id"])
        row["task"] = task
        if task is not None:
            task.can_complete = task_progress.can_complete(
                task, request.user, employee
            )
            task.can_reopen = task_progress.can_reopen(
                task, request.user, employee
            )

    # Per-member (all scoped members, even with zero hours).
    monday = services.week_start(timezone.localdate())
    submissions = {
        s.employee_id: s
        for s in WeeklySubmission.objects.filter(
            employee__in=filters["employees"], week_start=monday
        )
    }
    member_rows = []
    for emp in filters["employees"]:
        own = [e for e in entries if e.employee_id == emp.pk]
        if filters["member"] is not None and emp.pk != filters["member"].pk:
            continue
        sub = submissions.get(emp.pk)
        status = sub.status if sub else WeeklySubmission.Status.DRAFT
        member_rows.append({
            "employee": emp,
            "seconds": sum(e.range_seconds for e in own),
            "tasks_touched": len({e.task_id for e in own}),
            "last_entry": max(
                (e.ended_at or now for e in own), default=None
            ),
            "week_status": status,
            "week_status_label": dict(
                WeeklySubmission.Status.choices
            )[status],
        })

    # Project progress vs estimate (hours in range).
    project_seconds = defaultdict(int)
    project_objs = {}
    for e in entries:
        project_seconds[e.project_id] += e.range_seconds
        project_objs[e.project_id] = e.project
    if filters["project"] is not None:
        project_objs.setdefault(
            filters["project"].pk, filters["project"]
        )
    # Whole-project task completion for the shown projects: one
    # bulk query + enrich pass, grouped in memory (no per-project
    # queries). Archived tasks excluded, like the other views.
    from projects import project_summary

    shown_ids = [
        pk for pk, project in project_objs.items()
        if project.estimated_hours
    ]
    tasks_by_project = defaultdict(list)
    for task in task_progress.enrich_tasks(
        Task.objects.filter(project_id__in=shown_ids, archived=False)
    ):
        tasks_by_project[task.project_id].append(task)
    project_progress = []
    for pk, project in project_objs.items():
        if not project.estimated_hours:
            continue
        seconds = project_seconds.get(pk, 0)
        hours = Decimal(str(seconds)) / Decimal(3600)
        percent = float(hours / project.estimated_hours * 100)
        counts, _overdue, _overrun = project_summary.summarize_tasks(
            tasks_by_project.get(pk, [])
        )
        project_progress.append({
            "project": project,
            "seconds": seconds,
            "estimated_hours": project.estimated_hours,
            "percent": round(percent, 1),
            "bar_percent": min(round(percent, 1), 100),
            "task_count": sum(counts.values()),
            "tasks_complete": counts[Task.DerivedStatus.COMPLETE],
            "tasks_percent": project_summary.tasks_percent(counts),
        })
    project_progress.sort(key=lambda r: r["project"].name)

    running = list(
        TimeEntry.objects.filter(
            employee__in=filters["employees"], ended_at__isnull=True
        )
        .select_related("employee", "project", "task")
        .order_by("started_at")
    )
    if filters["member"] is not None:
        running = [
            e for e in running if e.employee_id == filters["member"].pk
        ]
    if filters["project"] is not None:
        running = [
            e for e in running if e.project_id == filters["project"].pk
        ]
    for e in running:
        e.elapsed_seconds = (now - e.started_at).total_seconds()

    recent = sorted(
        entries, key=lambda e: e.started_at, reverse=True
    )[:50]
    return {
        "total_seconds": total,
        "active_members": len({e.employee_id for e in entries}),
        "tasks_worked": len(task_rows),
        "running": running,
        "task_rows": tasks,
        "member_rows": member_rows,
        "project_progress": project_progress,
        "recent_entries": recent,
        "entry_count": len(entries),
    }


def summary_rows(entries, group):
    total = sum(e.range_seconds for e in entries)
    groups = {}
    for e in entries:
        if group == "task":
            name = (
                f"{e.project.name} / {e.task.name}" if e.task
                else f"{e.project.name} / {_('(no task)')}"
            )
            key = ("task", e.task_id, e.project_id)
        elif group == "member":
            name = e.employee.name
            key = ("member", e.employee_id)
        else:
            name = e.project.name
            key = ("project", e.project_id)
        row = groups.setdefault(key, {
            "name": name, "seconds": 0, "entries": 0,
            "amount": Decimal(0),
            "task_id": e.task_id if group == "task" else None,
        })
        row["seconds"] += e.range_seconds
        row["entries"] += 1
        if e.amount is not None:
            row["amount"] += e.amount
    rows = sorted(groups.values(), key=lambda r: -r["seconds"])
    for row in rows:
        row["share"] = _share(row["seconds"], total)
    if group == "task":
        from projects import task_progress

        task_objs = {
            t.pk: t
            for t in task_progress.enrich_tasks(
                Task.objects.filter(
                    pk__in=[e.task_id for e in entries if e.task_id]
                ).select_related("project").prefetch_related("assignees")
            )
        }
        for row in rows:
            row["task"] = task_objs.get(row.get("task_id"))
    return rows, total


def weekly_rows(entries, filters):
    """Member x Mon-Sun grid, one row per member per week in range."""
    first_monday = services.week_start(filters["date_from"])
    last_monday = services.week_start(filters["date_to"])
    mondays = []
    monday = first_monday
    while monday <= last_monday:
        mondays.append(monday)
        monday += timedelta(days=7)
    now = timezone.now()
    rows = []
    members = (
        [filters["member"]] if filters["member"] is not None
        else list(filters["employees"])
    )
    for emp in members:
        own = [e for e in entries if e.employee_id == emp.pk]
        for monday in mondays:
            days = []
            for offset in range(7):
                day_start, day_end = services.day_range(
                    monday + timedelta(days=offset)
                )
                start = max(day_start, filters["range_start"])
                end = min(day_end, filters["range_end"])
                days.append(
                    sum(
                        services.overlap_seconds(e, start, end, now)
                        for e in own
                    ) if end > start else 0
                )
            rows.append({
                "employee": emp, "week_start": monday,
                "days": days, "seconds": sum(days),
            })
    return rows


# ------------------------------------------------------------------ export

def _decimal_hours(seconds):
    return round(float(seconds) / 3600, 2)


def export_table(report_type, group, entries, filters, amounts):
    """(headers, rows) shared by CSV and Excel so export = screen."""
    if report_type == "detailed":
        headers = [
            _("Member"), _("Description"), _("Project"), _("Task"),
            _("Start"), _("End"), _("Duration"), _("Hours"),
            _("Billable"),
        ]
        if amounts:
            headers += [_("Rate"), _("Amount")]
        rows = []
        for e in entries:
            row = [
                e.employee.name, e.description, e.project.name,
                e.task.name if e.task else "",
                timezone.localtime(e.started_at).strftime("%Y-%m-%d %H:%M"),
                timezone.localtime(e.ended_at).strftime("%Y-%m-%d %H:%M")
                if e.ended_at else _("Running"),
                services.format_duration(e.range_seconds),
                _decimal_hours(e.range_seconds),
                _("Yes") if e.billable else _("No"),
            ]
            if amounts:
                row += [
                    float(e.rate_snapshot)
                    if e.rate_snapshot is not None else "",
                    round(float(e.amount), 2)
                    if e.amount is not None else "",
                ]
            rows.append(row)
        return headers, rows
    if report_type == "weekly":
        headers = [_("Member"), _("Week starting")] + [
            _("Mon"), _("Tue"), _("Wed"), _("Thu"), _("Fri"),
            _("Sat"), _("Sun"),
        ] + [_("Total"), _("Hours")]
        rows = []
        for r in weekly_rows(entries, filters):
            rows.append(
                [r["employee"].name, r["week_start"].isoformat()]
                + [services.format_duration(s) for s in r["days"]]
                + [services.format_duration(r["seconds"]),
                   _decimal_hours(r["seconds"])]
            )
        return headers, rows
    # summary
    group_label = {
        "project": _("Project"), "task": _("Task"),
        "member": _("Member"),
    }[group]
    headers = [
        group_label, _("Duration"), _("Hours"), _("Share %"),
        _("Entries"),
    ]
    if group == "task":
        headers += [
            _("Status"), _("Schedule"), _("Start date"),
            _("Due date"), _("Estimated hours"),
            _("Actual hours (all time)"),
        ]
    if amounts:
        headers.append(_("Amount"))
    rows_data, total = summary_rows(entries, group)
    rows = []
    for r in rows_data:
        row = [
            r["name"], services.format_duration(r["seconds"]),
            _decimal_hours(r["seconds"]), r["share"], r["entries"],
        ]
        if group == "task":
            task = r.get("task")
            if task is not None:
                row += [
                    str(task.derived_status_label),
                    ", ".join(
                        str(label)
                        for label in task.schedule_status_labels
                    ),
                    task.start_date.isoformat()
                    if task.start_date else "",
                    task.due_date.isoformat() if task.due_date else "",
                    float(task.estimated_hours)
                    if task.estimated_hours else "",
                    _decimal_hours(task.actual_seconds),
                ]
            else:
                row += ["", "", "", "", "", ""]
        if amounts:
            row.append(round(float(r["amount"]), 2))
        rows.append(row)
    total_row = [
        _("Total"), services.format_duration(total),
        _decimal_hours(total), 100.0 if total else 0.0, len(entries),
    ]
    if group == "task":
        total_row += ["", "", "", "", "", ""]
    if amounts:
        total_row.append(round(float(sum(
            (e.amount for e in entries if e.amount is not None),
            Decimal(0),
        )), 2))
    rows.append(total_row)
    return headers, rows


def export_response(report_type, group, entries, filters, amounts, fmt):
    headers, rows = export_table(
        report_type, group, entries, filters, amounts
    )
    filename = (
        f"timevent-{report_type}-"
        f"{filters['date_from'].isoformat()}_"
        f"{filters['date_to'].isoformat()}.{fmt}"
    )
    if fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font

        wb = Workbook()
        ws = wb.active
        ws.title = report_type.capitalize()
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append(row)
        ws.freeze_panes = "A2"
        for column in ws.columns:
            width = max(
                len(str(cell.value or "")) for cell in column
            )
            ws.column_dimensions[column[0].column_letter].width = min(
                max(width + 2, 10), 50
            )
        buffer = io.BytesIO()
        wb.save(buffer)
        response = HttpResponse(
            buffer.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument"
                ".spreadsheetml.sheet"
            ),
        )
    else:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(headers)
        writer.writerows(rows)
        # BOM so Excel opens UTF-8 correctly.
        response = HttpResponse(
            "\ufeff" + buffer.getvalue(),
            content_type="text/csv; charset=utf-8",
        )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def dashboard_cards(user, employee):
    """Manager dashboard cards: one per direct report (admin: all
    active employees except self) + project cards. None for members."""
    if not is_managerish(user, employee):
        return None
    from projects import project_summary, task_progress
    from projects.models import ProjectMember

    employees = list(team_employees(user, employee))
    if is_admin(user) and employee is not None:
        employees = [e for e in employees if e.pk != employee.pk]
    employee_ids = [e.pk for e in employees]

    if is_admin(user):
        projects = list(
            Project.objects.active().select_related("client")
            .order_by("name")
        )
    else:
        projects = list(
            Project.objects.active().select_related("client").filter(
                Q(memberships__employee=employee)
                | Q(memberships__employee_id__in=employee_ids)
            ).distinct().order_by("name")
        )
    project_ids = [p.pk for p in projects]

    assigned_tasks = list(
        Task.objects.filter(assignees__id__in=employee_ids, archived=False)
        .select_related("project").prefetch_related("assignees")
        .distinct()
    )
    project_tasks = list(
        Task.objects.filter(project_id__in=project_ids, archived=False)
        .select_related("project").prefetch_related("assignees")
    )
    all_tasks = {t.pk: t for t in assigned_tasks + project_tasks}
    # One object per task everywhere below, so enrichment and
    # can_complete/can_reopen land on the objects actually rendered
    # (employee cards use assigned_tasks, project cards the other).
    assigned_tasks = [all_tasks[t.pk] for t in assigned_tasks]
    project_tasks = [all_tasks[t.pk] for t in project_tasks]
    task_progress.enrich_tasks(all_tasks.values())
    for task in all_tasks.values():
        task.can_complete = task_progress.can_complete(
            task, user, employee
        )
        task.can_reopen = task_progress.can_reopen(task, user, employee)

    memberships = defaultdict(list)
    member_counts = defaultdict(set)
    for m in ProjectMember.objects.filter(
        Q(employee_id__in=employee_ids) | Q(project_id__in=project_ids)
    ).select_related("project"):
        if m.employee_id in employee_ids:
            memberships[m.employee_id].append(m.project)
        if m.project_id in project_ids:
            member_counts[m.project_id].add(m.employee_id)

    running = {
        e.employee_id: e
        for e in TimeEntry.objects.filter(
            employee_id__in=employee_ids, ended_at__isnull=True
        ).select_related("project", "task")
    }
    # Most recent stopped entry per employee ("last stopped HH:MM"
    # on the simple dashboard card).
    last_stopped = {}
    for employee_id, ended_at in (
        TimeEntry.objects.filter(
            employee_id__in=employee_ids, ended_at__isnull=False
        )
        .order_by("employee_id", "-ended_at")
        .values_list("employee_id", "ended_at")
    ):
        last_stopped.setdefault(employee_id, ended_at)

    def task_sort_key(task):
        problem = any(
            s in (Task.ScheduleStatus.OVERRUN,
                  Task.ScheduleStatus.OVERDUE)
            for s in task.schedule_statuses
        )
        return (
            0 if problem else 1,
            1 if task.is_complete else 0,
            task.due_date is None,
            task.due_date or date.max,
            task.name,
        )

    from team.models import EmployeeSkill

    top_skills = defaultdict(list)
    for es in EmployeeSkill.objects.filter(
        employee_id__in=employee_ids, skill__active=True
    ).select_related("skill").order_by("-score", "skill__name"):
        if len(top_skills[es.employee_id]) < 3:
            top_skills[es.employee_id].append(es)

    employee_cards = []
    for emp in employees:
        tasks = sorted(
            (t for t in assigned_tasks
             if emp.pk in {a.pk for a in t.assignees.all()}),
            key=task_sort_key,
        )
        project_names = sorted(
            {p.name for p in memberships.get(emp.pk, [])}
            | {t.project.name for t in tasks}
        )
        employee_cards.append({
            "employee": emp,
            "running": running.get(emp.pk),
            "last_stopped": last_stopped.get(emp.pk),
            "project_names": project_names,
            "project_count": len(project_names),
            "task_count": len(tasks),
            # Simple card: top 2 tasks only (problems first via
            # task_sort_key); detail lives on /team/.
            "tasks": tasks[:2],
            "more_tasks": max(len(tasks) - 2, 0),
            "top_skills": top_skills.get(emp.pk, []),
        })

    now = timezone.now()
    project_seconds = defaultdict(float)
    for project_id, started, ended in TimeEntry.objects.filter(
        project_id__in=project_ids
    ).values_list("project_id", "started_at", "ended_at"):
        project_seconds[project_id] += max(
            ((ended or now) - started).total_seconds(), 0
        )

    project_cards = []
    for project in projects:
        tasks = [t for t in project_tasks if t.project_id == project.pk]
        counts, overdue, overrun = project_summary.summarize_tasks(tasks)
        seconds = project_seconds.get(project.pk, 0)
        percent = None
        if project.estimated_hours:
            percent = round(
                float(Decimal(str(seconds)) / Decimal(3600)
                      / project.estimated_hours * 100), 1
            )
        project_cards.append({
            "project": project,
            "member_count": len(member_counts.get(project.pk, set())),
            "counts": counts,
            "task_count": sum(counts.values()),
            "tasks_complete": counts[Task.DerivedStatus.COMPLETE],
            "tasks_percent": project_summary.tasks_percent(counts),
            "overdue": overdue,
            "overrun": overrun,
            "seconds": seconds,
            "percent": percent,
            "bar_percent": min(percent, 100) if percent is not None else None,
        })
    return {
        "employee_cards": employee_cards,
        "project_cards": project_cards,
    }
