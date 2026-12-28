<p align="center">
  <img src="static/img/timevent-icon.svg" alt="expertpath.id TimeVent icon" width="128" height="128">
</p>

# expertpath.id TimeVent

A self-hosted time tracker for internal teams: working hours per task and
project, with weekly manager approval (toggleable), assigned-only project
visibility, and hourly rates that stay hidden unless enabled.

English by default, Bahasa Indonesia per user. Built with Django 5.2,
PostgreSQL, and Tabler (vendored, no CDN at runtime).

## Status

Built in slices:

- [x] **Slice 1 — Skeleton**: auth (no public registration), employees and
  users (add/link accounts), clients/projects/tasks/tags with member
  assignment, workspace settings (branding, approval/rates toggles),
  audit log, en/id i18n, Tabler shell with dark/light theme.
- [x] **Slice 2 — Tracking**: running-timer bar on every page
  (start/stop/switch/continue), manual entries, overlap and
  one-running-timer rules, assigned-only enforcement, my-entries page
  with daily totals, weekly timesheet grid, long-timer (>12 h) flag,
  dashboard with today/week totals.
- [x] **Slice 3 — Approval**: weekly submit/withdraw, manager queue
  (approve/reject with note), week locking, admin unlock, approval
  on/off toggle with grandfathering, bulk-close, in-app reminders,
  copy-last-week rows.
- [x] **Slice 4 — Team + reports**: manager team-monitoring page
  (task progress across direct reports, running timers, project
  progress vs estimate), summary/detailed/weekly reports with
  filters, CSV (UTF-8 BOM) and Excel (.xlsx) export.
- [x] **Task schedule + manager dashboard**: task start/due dates and
  estimated hours, derived status (New / Assigned / On Progress /
  Complete) and schedule badges (On-track / Overrun / Overdue),
  mark-complete/reopen, employee + project cards on the manager
  dashboard.
- [x] **Project view + header filters**: `/projects/` accordion
  (expand a project to see its tasks with status badges, header
  filters, and an inline add-task form for managers/admins) and
  `/projects/<id>/` detail for everyone (assigned-only; managers
  also see direct reports' projects) with task table, members panel
  and recent entries; lightweight client-side table header filters
  (no library) on the project pages, console task list and Team
  task table. Managers can add tasks scoped to their visible
  projects.
- [x] **Email validation + reset**: per-user Verified/Not verified
  status (verification link emailed on account creation and on
  employee email change, resend from user menu/banner and Console →
  Users), password reset by email to verified addresses only
  (1-hour single-use link), SMTP server settings under Console →
  Email settings (password stored encrypted, blank-means-keep,
  test-send button). Login stays allowed while unverified.
- [x] Slice 5 — Deploy (Docker + reverse proxy).

## Tracking rules

- One running timer per employee, enforced by a database constraint.
  Starting a timer while one runs stops the old one atomically
  (switching projects).
- Description, project, and task are all required to start a timer
  (including switch and continue) and for manual entries (create and
  edit). Continuing an old entry that lacks a description or task is
  refused until the entry is edited to fill them in; such old entries
  otherwise remain viewable and reportable.
- Entries of one employee never overlap; the error names the
  conflicting entry. Adjacent entries (end = next start) are fine.
- Only assigned, active projects can be tracked; a task with
  assignees can only be tracked by them (admins: any active project).
- Manual entries take start + end, or start + duration (`1.5` or
  `1:30`). They may not end in the future (5-minute clock-skew
  tolerance) and may not exceed 24 hours.
- Entries crossing midnight or the week boundary are split across
  days by actual overlap (Asia/Jakarta, Monday–Sunday weeks) in
  daily/weekly totals and the timesheet grid.
- A timer running over 12 hours is flagged, never auto-stopped.
- Each entry snapshots the project hourly rate at creation, even
  while rates are disabled, so enabling rates later is correct for
  history. Rates are never displayed while disabled.

## Approval rules

- With approval enabled, a member submits a week from the timesheet
  (confirm step shows the week total; empty days warn, never block).
  The current week may be submitted; future and empty weeks cannot.
  Submitted/approved weeks lock: no edit/delete/manual-create, and no
  timer start/switch/continue inside the locked week. Stopping a
  timer that started before the lock always works. A member may
  withdraw a submitted week before a decision; rejection (note
  required) reopens the week for fixing and resubmitting.
- The direct manager decides; employees without a manager go to the
  admin pool. Nobody approves their own week — except an admin with
  no manager, whose self-approval is audited like every decision.
  First decision wins; deciding twice errors cleanly.
- An admin may edit/delete locked entries and unlock an approved
  week back to draft (note required); both are audited. Managers
  cannot edit other people's entries.
- Approval can be disabled in workspace settings: no submit button,
  no queue, no status, entries stay editable. Submissions made
  before disabling stay decidable, and an admin can bulk-close them
  as approved. Toggling approval back on takes effect from the next
  Monday (`approval_effective_from`, shown on the settings page):
  weeks before the current week become read-only history, the
  current week stays editable but needs no submission, and approval
  applies from the effective Monday. A fresh install has approval on
  with no effective date, so it applies to all weeks.
- Reminders are in-app only: unsubmitted last week and rejected
  weeks on the member dashboard, pending count for managers.
- "Copy last week's rows" on the timesheet shows last week's
  project/task rows with zero hours; it creates no entries.

## Team monitoring and reports

- `/team/` (manager/admin only; members get 403): a manager sees
  direct reports only, an admin sees everyone. Date presets (this
  week default / last week / this month / custom), project and
  member filters; cards for total hours, active members, tasks
  worked on and running timers; per-task progress (hours, member
  breakdown, entries, last activity, share), per-member totals with
  current-week submission status, project hours vs estimate, and a
  recent-entries list that drills down by clicking a task or member.
- `/reports/` for everyone, scoped: members see only their own data,
  managers their own plus direct reports, admins everything. Summary
  (group by project/task/member), Detailed (paginated entries) and
  Weekly (member × Mon–Sun) share filters: period, project, member,
  task, billable. Totals clip entries to the selected Asia/Jakarta
  date range, so report totals equal the detailed rows.
- CSV and Excel export for every report type with the current
  filters (filenames carry report type and date range). Amount
  columns (hours × rate snapshot) appear only when rates are enabled
  and only for managers/admins — never for members, never in exports
  while rates are off. Excel export uses `openpyxl` (in
  `requirements.txt`; rebuild the Docker image to pick it up).

## Task schedule and status

- Every regular task has a schedule: start date, due date and
  estimated hours (required in the console, optional for
  operational categories — see below; tasks created before this feature
  keep working with an empty schedule and show no schedule badge
  until edited). Due date may not precede start date; the estimate
  must be positive.
- Task status is derived, never stored: **New** (no assignees, no
  entries), **Assigned** (has assignees), **On Progress** (any entry
  exists, timer or manual), **Complete** (marked complete, with who
  and when recorded). Assignees, their direct manager, or an admin
  can mark a task complete; only the manager or an admin can reopen
  it. Both actions are audited. A completed (or archived) task leaves
  the timer/manual pickers; reopening restores it. Completing does
  not stop a running timer on the task.
- Schedule status is derived from actual logged hours (running
  timers count to now) and the due date: **Overrun** when actual
  hours exceed the estimate, **Overdue** when today (Asia/Jakarta)
  is past the due date — both badges can show at once — otherwise
  **On-track**. Completed tasks freeze their final schedule state;
  lateness is judged by the last entry's end (when the work actually
  finished), not the mark-complete click. Status and badges appear in the
  console task list, the team page, task-grouped reports (including
  CSV/Excel export) and the dashboard cards.
- The manager dashboard (admins see everyone) adds a card per team
  member — assigned projects, assigned tasks with status/schedule
  badges, due date and actual vs estimated hours, running timer,
  problems (Overdue/Overrun) first — and a card per project with
  task counts by status, overdue/overrun counts, and hours logged
  vs the project estimate.

## Kanban board

`/projects/kanban/` shows tasks as drag-and-drop cards in derived
status columns (New / Assigned / On Progress / Complete, the last
30 days for Complete), filterable by project and only-mine. Because
status is derived, the only meaningful drags are into Complete
(mark complete) and out of Complete (reopen, manager/admin) —
other drops are rejected with an explanation. Operational
categories are excluded. Dragging uses vendored SortableJS 1.15.6
(MIT, `static/sortablejs/`) with Tabler's drag styles.

Completed tasks hide from the Projects accordion and project
detail 30 days after completion (counts still include them;
"Show completed" brings them back) — the same window as the
kanban Complete column. When every task in a project is complete,
dashboard/project surfaces offer **Archive project** (manager/
admin): archived projects leave dashboard, kanban, Projects and
pickers, stay in reports history, and can be unarchived from
Projects → Archived. Nothing is ever deleted.

## Skills

Skills are grouped by category (Console → Skills, admin-managed).
Each employee can hold many skills with an assessed **score 1-5**
(1 Beginner … 5 Expert), set by an admin or the employee's direct
manager from Employees → Skills (or the dashboard team card);
employees see their own scores read-only. Score changes are
audit-logged with assessor and date. Dashboard team cards show the
top 3 skills; the Team page has a skill finder (skill + minimum
score) for assignment decisions.

## Operational projects (IT support etc.)

Work that has no project of its own — repairing printers, helping
users, resetting passwords — is tracked as an **Operational**
project (Console → Project Setup → Type: Operational, client left
empty), e.g. one standing "IT Support" project:

- Its tasks are reusable **categories** created once ("Printer &
  hardware", "User support", "Network", "Account & access",
  "Meeting", "Admin"), assigned to the support team like any task.
- Categories need no schedule: start date, due date and estimated
  hours are optional, and they never show On-track / Overrun /
  Overdue badges, cannot be marked complete, and are excluded from
  the task-completion percentage. Archive a category in Task Setup
  when it is no longer used.
- The specific job goes in the entry **description** ("Printer
  lt.2 paper jam — Bu Sari"); timer and manual entry work as usual.
- Support hours appear next to project hours in Team and Reports
  (summary/detailed/weekly and exports), so the share of time spent
  on support is visible. The project estimate can be used as a
  monthly cap for the hours bar.
- One-off bigger jobs (migrate the mail server, install CCTV)
  still belong in a regular project with a schedule.

## Local development

Requires Python 3.12+ (3.13 in Docker).

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python tools/compile_messages.py   # build the id catalogue (.mo)
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver
```

Then open http://127.0.0.1:8000/ and log in as the superuser. Create an
employee for yourself in the console and link your login to it
(Console → Users → Add user → Link existing login user) so you appear as a
person in the system, not just a login.

Local defaults need no configuration: SQLite, `DEBUG` on, English UI,
timezone `Asia/Jakarta`.

## Tests

```bash
.venv/bin/python manage.py test
```

## Configuration (environment variables)

| Variable | Default | Meaning |
|----------|---------|---------|
| `DJANGO_SECRET_KEY` | dev-only placeholder | **Set in production** |
| `DJANGO_DEBUG` | `1` | `0` in production |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | comma-separated |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | empty | comma-separated, e.g. `https://timevent.example.com` |
| `DB_HOST` | empty (SQLite) | set to use PostgreSQL |
| `DB_NAME` / `DB_USER` / `DB_PASSWORD` / `DB_PORT` | `timevent` / `timevent` / empty / `5432` | PostgreSQL connection |

See `.env.example`.

## Docker

```bash
cp .env.example .env   # then edit secrets and hosts
docker compose up -d --build
docker compose exec app python manage.py createsuperuser
```

The app publishes no ports by default; put a reverse proxy in front of
port 8000, or uncomment the `ports:` block in `docker-compose.yml` for a
quick local test.

## Production deploy + update (archi02)

Production runs `docker-compose.prod.yml`: shared Postgres (database
and user `timevent`, reached as host `postgres` on the external
`proxy` network), Caddy in front at `timevent.expertpath.id`, no
published ports, media in a Docker volume. The image is tagged
`timevent:<git-sha>` so the previous version stays available for
rollback.

First deploy (once):

```bash
git clone https://github.com/criespy/TimeVent.git /home/myooz/timevent
cd /home/myooz/timevent
cp .env.example .env   # set DJANGO_SECRET_KEY, DJANGO_DEBUG=0,
                       # DJANGO_ALLOWED_HOSTS=timevent.expertpath.id,
                       # DJANGO_CSRF_TRUSTED_ORIGINS=https://timevent.expertpath.id,
                       # DB_NAME/DB_USER/DB_PASSWORD for shared Postgres
chmod 600 .env
chmod +x update.sh     # in case the executable bit was lost
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec app python manage.py createsuperuser
```

(The `timevent` database/user must exist in the shared Postgres
first, and the Caddy site block + certificate must be in place.)

Update after a push to GitHub — one command:

```bash
cd /home/myooz/timevent && ./update.sh
```

`update.sh` pulls (`--ff-only`), backs up the database to
`backups/timevent-<timestamp>-pre-<sha>.sql.gz` (newest 10 kept;
a failed backup aborts the update), builds `timevent:<sha>`,
restarts (migrations run on container start), and waits for
`/healthz/` — a readiness probe that returns 200 only when the
app is up and the database answers. If health never comes up, it
prints the container logs and rolls back to the previous image.

Rollback caveat: rollback restores the previous code image. If a
migration changed data irreversibly, restore the pre-update backup
from `backups/` as well. Backups live on the box next to the code;
copy them off-box for real disaster recovery.

## Layout

- `core/` — employees, user profiles, workspace settings, audit log,
  console home, auth glue, language/theme switching.
- `projects/` — clients, projects (+ member assignment), tasks, tags,
  assigned-only visibility helpers (`Project.objects.visible_to(...)`).
- `tracking/` — time entries and weekly submissions, service layer
  (`tracking/services.py`, all overlap/assignment/locking/approval
  rules), entries/timesheet/approvals pages, timer-bar context
  processor.
- `locale/id/` — Bahasa Indonesia catalogue. After editing the `.po`,
  run `python tools/compile_messages.py` (no GNU gettext needed).
- `static/tabler/` — vendored Tabler 1.8.1 (MIT, see file headers).

There is no Django admin; the custom console at `/console/` is admin-only
(superusers bypass the profile check).

## License

MIT — see `LICENSE`.
