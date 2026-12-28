"""Account lifecycle: email verification, password reset and change, staff invites, and
email change.

Email addresses are verified with one-time codes (sign-up and email change). Password reset
and staff invites use signed links.

Functions that send email queue it in the outbox and return the queued rows; the router hands
them to `outbox.deliver_soon` after the commit, so the email goes out right after the response
and is retried if sending fails.
"""

import secrets
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError, ConflictError
from app.core.security import hash_password, verify_password
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.auth.schemas import AuthResult, TokenPair
from app.modules.auth.service import auth_result, issue_tokens
from app.modules.outbox import service as outbox
from app.modules.outbox.models import OutboundEmail
from app.modules.security import codes, emails, rate_limit
from app.modules.security import tokens as account_tokens
from app.modules.security.codes import CodePurpose
from app.modules.security.tokens import Purpose
from app.modules.users import service as users_service
from app.modules.users.models import User, UserRole
from app.modules.users.schemas import AdminCreate, UserCreate

INVALID_LINK = "This link is invalid or has already been used"


def _now() -> datetime:
    return datetime.now(UTC)


async def _user_for(db: AsyncSession, token: str, purpose: Purpose) -> tuple[User, str]:
    claims = account_tokens.read(token, purpose)
    user = await db.get(User, claims.sub)
    if user is None or not user.is_active:
        raise BadRequestError(INVALID_LINK)
    if claims.pwd != account_tokens.password_fingerprint(user.password_hash):  # single use
        raise BadRequestError(INVALID_LINK)
    return user, claims.email


# --------------------------------------------------------------------------- verification


async def queue_verification(db: AsyncSession, user: User) -> OutboundEmail:
    """Email a fresh verification code (replacing any earlier one). No commit."""
    code = await codes.issue(db, user, CodePurpose.VERIFY_EMAIL, user.email)
    return outbox.queue(db, "verify_email", emails.verify_email(user, code))


async def register(db: AsyncSession, data: UserCreate) -> tuple[AuthResult, list[OutboundEmail]]:
    """Patient sign-up: the verification code is emailed straight away."""
    user = await users_service.create_user(db, data, UserRole.PATIENT, commit=False)
    email = await queue_verification(db, user)
    await db.commit()
    await db.refresh(user)
    return auth_result(user), [email]


async def resend_verification(db: AsyncSession, user: User) -> list[OutboundEmail]:
    if user.email_verified:
        raise ConflictError("Your email address is already verified")
    await rate_limit.hit(db, rate_limit.RESEND_VERIFICATION, str(user.id))
    email = await queue_verification(db, user)
    await db.commit()
    return [email]


async def verify_email(db: AsyncSession, user: User, code: str) -> User:
    """Verify the signed-in user's address with the code that was emailed to it."""
    if user.email_verified:
        raise ConflictError("Your email address is already verified")
    address = await codes.redeem(db, user, CodePurpose.VERIFY_EMAIL, code)
    if address != user.email.lower():  # the address changed since the code was sent
        raise BadRequestError(
            "This code was sent to a different address. Request a new one.",
            data={"reason": "code_missing"},
        )
    user.email_verified_at = _now()
    audit.record(
        db, actor_id=user.id, action=AuditAction.USER_EMAIL_VERIFIED,
        entity_type="user", entity_id=user.id,
    )  # fmt: skip
    await db.commit()
    await db.refresh(user)
    return user


# --------------------------------------------------------------------------- passwords


async def forgot_password(db: AsyncSession, email: str) -> list[OutboundEmail]:
    """Always looks the same to the caller, whether or not the address has an account."""
    user = await users_service.get_by_email(db, email)
    if user is None or not user.is_active:
        return []
    allowed = await rate_limit.hit(
        db, rate_limit.FORGOT_PASSWORD_EMAIL, user.email, raise_on_limit=False
    )
    if not allowed:
        return []
    token = account_tokens.create(user, Purpose.RESET_PASSWORD)
    queued = outbox.queue(db, "reset_password", emails.reset_password(user, token))
    await db.commit()
    return [queued]


def _set_password(user: User, password: str) -> None:
    user.password_hash = hash_password(password)
    user.token_version += 1
    user.failed_login_count = 0
    user.locked_until = None


async def reset_password(
    db: AsyncSession, token: str, password: str
) -> tuple[User, list[OutboundEmail]]:
    user, address = await _user_for(db, token, Purpose.RESET_PASSWORD)
    _set_password(user, password)
    if not user.email_verified and address == user.email.lower():
        user.email_verified_at = _now()  # they just proved they read this inbox
    audit.record(
        db, actor_id=user.id, action=AuditAction.USER_PASSWORD_RESET,
        entity_type="user", entity_id=user.id,
    )  # fmt: skip
    alert = outbox.queue(db, "password_changed", emails.password_changed_alert(user))
    await db.commit()
    await db.refresh(user)
    return user, [alert]


async def change_password(
    db: AsyncSession, user: User, current: str, new: str
) -> tuple[TokenPair, list[OutboundEmail]]:
    if not verify_password(current, user.password_hash):
        raise BadRequestError("Your current password is incorrect")
    if current == new:
        raise BadRequestError("Choose a password different from the current one")
    _set_password(user, new)
    audit.record(
        db, actor_id=user.id, action=AuditAction.USER_PASSWORD_CHANGED,
        entity_type="user", entity_id=user.id,
    )  # fmt: skip
    alert = outbox.queue(db, "password_changed", emails.password_changed_alert(user))
    await db.commit()
    await db.refresh(user)
    return issue_tokens(user), [alert]  # this device stays signed in


# --------------------------------------------------------------------------- staff invites


async def invite_staff(
    db: AsyncSession, actor: User, data: AdminCreate, role: UserRole
) -> tuple[User, list[OutboundEmail]]:
    """Create a staff account. The person sets their own password from the emailed link,
    which also verifies their address. Until then the random password can't be used."""
    details = UserCreate.model_validate(
        data.model_dump(exclude={"password"}) | {"password": secrets.token_urlsafe(32)}
    )
    user = await users_service.create_user(db, details, role, actor_id=actor.id, commit=False)
    token = account_tokens.create(user, Purpose.INVITE)
    email = outbox.queue(db, "invite", emails.invite(user, token))
    audit.record(
        db, actor_id=actor.id, action=AuditAction.USER_INVITED,
        entity_type="user", entity_id=user.id, details={"role": role.value},
    )  # fmt: skip
    await db.commit()
    await db.refresh(user)
    return user, [email]


async def resend_invite(db: AsyncSession, actor: User, user: User) -> list[OutboundEmail]:
    if user.email_verified or user.last_login_at is not None:
        raise ConflictError("This person has already accepted their invite")
    token = account_tokens.create(user, Purpose.INVITE)
    email = outbox.queue(db, "invite", emails.invite(user, token))
    audit.record(
        db, actor_id=actor.id, action=AuditAction.USER_INVITED,
        entity_type="user", entity_id=user.id, details={"resent": True},
    )  # fmt: skip
    await db.commit()
    return [email]


async def accept_invite(db: AsyncSession, token: str, password: str) -> AuthResult:
    user, address = await _user_for(db, token, Purpose.INVITE)
    if address != user.email.lower():
        raise BadRequestError(INVALID_LINK)
    _set_password(user, password)
    user.email_verified_at = user.email_verified_at or _now()
    user.last_login_at = _now()
    audit.record(
        db, actor_id=user.id, action=AuditAction.USER_PASSWORD_RESET,
        entity_type="user", entity_id=user.id, details={"invite": True},
    )  # fmt: skip
    await db.commit()
    await db.refresh(user)
    return auth_result(user)


# --------------------------------------------------------------------------- email change


async def request_email_change(
    db: AsyncSession, user: User, new_email: str, password: str
) -> list[OutboundEmail]:
    if not verify_password(password, user.password_hash):
        raise BadRequestError("Your password is incorrect")
    new_email = users_service.normalize_email(new_email)
    if new_email == user.email:
        raise BadRequestError("That is already your email address")
    await users_service.ensure_unique(db, email=new_email, exclude_id=user.id)
    await rate_limit.hit(db, rate_limit.CHANGE_EMAIL, str(user.id))
    user.pending_email = new_email
    code = await codes.issue(db, user, CodePurpose.CHANGE_EMAIL, new_email)
    email = outbox.queue(db, "change_email", emails.confirm_new_email(user, new_email, code))
    await db.commit()
    await db.refresh(user)
    return [email]


async def confirm_email_change(
    db: AsyncSession, user: User, code: str
) -> tuple[User, list[OutboundEmail]]:
    """Switch to the pending address with the code that was emailed to it."""
    address = await codes.redeem(db, user, CodePurpose.CHANGE_EMAIL, code)
    if user.pending_email is None or address != user.pending_email.lower():
        raise BadRequestError(
            "This code is for a different address. Request a new one.",
            data={"reason": "code_missing"},
        )
    await users_service.ensure_unique(db, email=address, exclude_id=user.id)
    old = user.email
    user.email = address
    user.pending_email = None
    user.email_verified_at = _now()
    audit.record(
        db, actor_id=user.id, action=AuditAction.USER_EMAIL_CHANGED,
        entity_type="user", entity_id=user.id,
    )  # fmt: skip
    alert = outbox.queue(db, "email_changed", emails.email_changed_alert(user, old, address))
    await db.commit()
    await db.refresh(user)
    return user, [alert]
