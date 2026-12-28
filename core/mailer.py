"""Outbound email via Console-stored SMTP settings.

Password is Fernet-encrypted with a key derived from SECRET_KEY
(PTW pattern): never rendered back, never logged, scrubbed from
error messages. When email is not configured, sends return
(False, "not-configured") instead of raising, so account creation
never breaks because mail is off.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core import signing
from django.core.mail import EmailMessage, get_connection
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext as _

from .models import EmailSettings, WorkspaceSettings

VERIFY_SALT = "timevent-email-verify"
VERIFY_MAX_AGE = 3 * 24 * 3600  # 3 days


def _fernet():
    digest = hashlib.sha256(settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_password(raw):
    return _fernet().encrypt(raw.encode()).decode() if raw else ""


def decrypt_password(stored):
    if not stored:
        return ""
    try:
        return _fernet().decrypt(stored.encode()).decode()
    except InvalidToken:
        return ""


def send_app_email(subject, body, to_email):
    """Return (ok, error). error is scrubbed of the SMTP password."""
    cfg = EmailSettings.get_solo()
    if not cfg.configured:
        return False, "not-configured"
    password = decrypt_password(cfg.password_encrypted)
    connection = get_connection(
        host=cfg.host,
        port=cfg.port,
        username=cfg.username or None,
        password=password or None,
        use_tls=cfg.security == EmailSettings.Security.STARTTLS,
        use_ssl=cfg.security == EmailSettings.Security.SSL,
        timeout=15,
    )
    message = EmailMessage(
        subject=subject,
        body=body,
        from_email=cfg.from_email,
        to=[to_email],
        reply_to=[cfg.reply_to] if cfg.reply_to else None,
        connection=connection,
    )
    try:
        message.send(fail_silently=False)
    except Exception as exc:  # SMTP errors surface to the admin
        error = str(exc)
        if password:
            error = error.replace(password, "***")
        return False, error
    return True, ""


def _app_name():
    return WorkspaceSettings.get_solo().app_name


def send_verification_email(request, profile):
    token = signing.dumps(
        {"profile_id": profile.pk, "email": profile.employee.email},
        salt=VERIFY_SALT,
    )
    url = request.build_absolute_uri(
        reverse("verify_email", kwargs={"token": token})
    )
    subject = _("%(app)s: verify your email address") % {"app": _app_name()}
    body = _(
        "Hello %(name)s,\n\n"
        "Please verify this email address for your %(app)s account "
        "(%(username)s) by opening this link within 3 days:\n\n"
        "%(url)s\n\n"
        "If you did not expect this, you can ignore this email.\n"
    ) % {
        "name": profile.employee.name,
        "app": _app_name(),
        "username": profile.user.username,
        "url": url,
    }
    return send_app_email(subject, body, profile.employee.email)


def send_password_reset_email(request, profile):
    uid = urlsafe_base64_encode(force_bytes(profile.user.pk))
    token = PasswordResetTokenGenerator().make_token(profile.user)
    url = request.build_absolute_uri(
        reverse("reset_password", kwargs={"uidb64": uid, "token": token})
    )
    subject = _("%(app)s: password reset") % {"app": _app_name()}
    body = _(
        "Hello %(name)s,\n\n"
        "A password reset was requested for your %(app)s account "
        "(%(username)s). Open this link within 1 hour to set a new "
        "password:\n\n%(url)s\n\n"
        "If you did not request this, you can ignore this email; "
        "your password stays unchanged.\n"
    ) % {
        "name": profile.employee.name,
        "app": _app_name(),
        "username": profile.user.username,
        "url": url,
    }
    return send_app_email(subject, body, profile.employee.email)
