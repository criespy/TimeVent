# Vendored Tabler Icons (subset)

Version: @tabler/icons 3.62.0 (https://tabler.io/icons, MIT licence —
see LICENSE in this directory).
Only the outline icons used by the sidebar are vendored, as an inline
SVG sprite in templates/_icons.html (symbol per icon, referenced with
<use href="#icon-<name>">). No icon font, no CDN at runtime.
Icons: layout-dashboard, clock, calendar-week, folder, users, chart-bar, checks, home, id-badge, user-cog, building, folder-cog, list-check, tags, settings, history, language, moon, sun, logout, terminal-2.
To update: `npm pack @tabler/icons`, extract, and regenerate the
symbols in templates/_icons.html from package/icons/outline/<name>.svg
(inner path data only; stroke styling is applied in base.html CSS).
