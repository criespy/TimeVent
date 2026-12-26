# TimeVent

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
- [ ] Slice 2 — Timer, manual entries, weekly timesheet grid.
- [ ] Slice 3 — Submit/approve/reject, locking, reminders.
- [ ] Slice 4 — Dashboard, reports, CSV/Excel export.
- [ ] Slice 5 — Deploy (Docker + reverse proxy).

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

## Layout

- `core/` — employees, user profiles, workspace settings, audit log,
  console home, auth glue, language/theme switching.
- `projects/` — clients, projects (+ member assignment), tasks, tags,
  assigned-only visibility helpers (`Project.objects.visible_to(...)`).
- Two apps instead of one so Slice 2's time entries can land in their own
  app without tangling identity/settings code; more apps than that would
  be ceremony at this size.
- `locale/id/` — Bahasa Indonesia catalogue. After editing the `.po`,
  run `python tools/compile_messages.py` (no GNU gettext needed).
- `static/tabler/` — vendored Tabler 1.8.1 (MIT, see file headers).

There is no Django admin; the custom console at `/console/` is admin-only
(superusers bypass the profile check).

## License

MIT — see `LICENSE`.
