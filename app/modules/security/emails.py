"""Account email templates. Links point at the frontend, which posts the token to the API.
Codes are typed into the app by the user."""

import html
from urllib.parse import urlencode

from app.core.config import settings
from app.core.email import EmailMessage
from app.modules.security.codes import LIFETIME
from app.modules.users.models import User

SIGN_OFF = "Crediblis"


def _link(path: str, token: str) -> str:
    return f"{settings.frontend_url.rstrip('/')}{path}?{urlencode({'token': token})}"


def _message(to: str, subject: str, name: str, paragraphs: list[str],
             action: tuple[str, str] | None = None) -> EmailMessage:  # fmt: skip
    text = [f"Hello {name},", "", *paragraphs]
    body = [f"<p>Hello {html.escape(name)},</p>", *(f"<p>{html.escape(p)}</p>" for p in paragraphs)]
    if action:
        label, url = action
        text += ["", f"{label}: {url}"]
        body.append(f'<p><a href="{html.escape(url, quote=True)}">{html.escape(label)}</a></p>')
    text += ["", SIGN_OFF]
    body.append(f"<p>{SIGN_OFF}</p>")
    return EmailMessage(to=to, subject=subject, text="\n".join(text), html="".join(body))


def _code_message(to: str, subject: str, name: str, intro: str, code: str,
                  outro: str) -> EmailMessage:  # fmt: skip
    minutes = int(LIFETIME.total_seconds() // 60)
    expiry = f"The code expires in {minutes} minutes."
    text = "\n".join(
        [f"Hello {name},", "", intro, "", f"Your code: {code}", "", expiry, outro, "", SIGN_OFF]
    )
    body = "".join(
        [
            f"<p>Hello {html.escape(name)},</p>",
            f"<p>{html.escape(intro)}</p>",
            '<p style="font-size:28px;font-weight:bold;letter-spacing:6px">'
            f"{html.escape(code)}</p>",
            f"<p>{html.escape(expiry)} {html.escape(outro)}</p>",
            f"<p>{SIGN_OFF}</p>",
        ]
    )
    return EmailMessage(to=to, subject=subject, text=text, html=body)


def verify_email(user: User, code: str) -> EmailMessage:
    return _code_message(
        user.email,
        "Your Crediblis verification code",
        user.first_name,
        "Welcome to Crediblis. Enter this code in the app to verify your email address.",
        code,
        "If you didn't create an account, ignore this email. Never share this code.",
    )


def reset_password(user: User, token: str) -> EmailMessage:
    return _message(
        user.email,
        "Reset your password",
        user.first_name,
        [
            "We received a request to reset your Crediblis password.",
            "The link expires in 1 hour and works once. If you didn't ask for this, ignore "
            "this email: your password won't change.",
        ],
        ("Choose a new password", _link("/reset-password", token)),
    )


def invite(user: User, token: str) -> EmailMessage:
    return _message(
        user.email,
        "You've been invited to Crediblis",
        user.first_name,
        [
            "An account has been created for you on Crediblis. Set your password to sign in.",
            "The link expires in 3 days.",
        ],
        ("Set my password", _link("/accept-invite", token)),
    )


def confirm_new_email(user: User, new_email: str, code: str) -> EmailMessage:
    return _code_message(
        new_email,
        "Confirm your new Crediblis email address",
        user.first_name,
        "Enter this code in the app to start using this address for your Crediblis account.",
        code,
        "If you didn't ask for this, ignore this email. Never share this code.",
    )


def email_changed_alert(user: User, old_email: str, new_email: str) -> EmailMessage:
    return _message(
        old_email,
        "Your Crediblis email address was changed",
        user.first_name,
        [
            f"Your account email was changed to {new_email}.",
            "If you didn't do this, contact Crediblis support immediately.",
        ],
    )


def password_changed_alert(user: User) -> EmailMessage:
    return _message(
        user.email,
        "Your Crediblis password was changed",
        user.first_name,
        [
            "Your password was just changed, and you've been signed out on other devices.",
            "If you didn't do this, reset your password now and contact Crediblis support.",
        ],
        ("Reset my password", f"{settings.frontend_url.rstrip('/')}/forgot-password"),
    )
