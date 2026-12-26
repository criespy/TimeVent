from django import template

from tracking.services import format_duration

register = template.Library()


@register.filter
def duration_hm(seconds):
    """Seconds (or a timedelta) -> 'H:MM'."""
    if hasattr(seconds, "total_seconds"):
        seconds = seconds.total_seconds()
    return format_duration(seconds or 0)
