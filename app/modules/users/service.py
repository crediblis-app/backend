"""User persistence and business rules. Raises AppException subclasses; never builds responses."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.core.security import hash_password
from app.modules.audit import service as audit
from app.modules.audit.models import AuditAction
from app.modules.users.models import User, UserRole
from app.modules.users.schemas import UserCreate, UserUpdate


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def get_by_id(db: AsyncSession, user_id: uuid.UUID) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found")
    return user


async def get_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(select(User).where(User.email == normalize_email(email)))
    return result.scalar_one_or_none()


async def _ensure_unique(
    db: AsyncSession,
    *,
    email: str | None = None,
    phone_number: str | None = None,
    exclude_id: uuid.UUID | None = None,
) -> None:
    checks = [
        ("email", User.email, email and normalize_email(email)),
        ("phone_number", User.phone_number, phone_number),
    ]
    for field, column, value in checks:
        if value is None:
            continue
        query = select(User.id).where(column == value)
        if exclude_id is not None:
            query = query.where(User.id != exclude_id)
        if await db.scalar(query) is not None:
            raise ConflictError(
                f"A user with this {field.replace('_', ' ')} already exists",
                data=[{"field": field, "message": "Already in use"}],
            )


async def create_user(
    db: AsyncSession,
    data: UserCreate,
    role: UserRole,
    *,
    actor_id: uuid.UUID | None = None,
    commit: bool = True,
) -> User:
    """Create a user. Pass `actor_id` when someone else creates the account (it is audited).

    With `commit=False` the user is only flushed, so the caller can save related rows (such as
    a professional profile) in the same transaction.
    """
    await _ensure_unique(db, email=data.email, phone_number=data.phone_number)
    user = User(
        email=normalize_email(data.email),
        phone_number=data.phone_number,
        first_name=data.first_name,
        last_name=data.last_name,
        password_hash=hash_password(data.password),
        role=role,
    )
    db.add(user)
    await db.flush()
    if actor_id is not None:
        audit.record(
            db,
            actor_id=actor_id,
            action=AuditAction.USER_CREATED,
            entity_type="user",
            entity_id=user.id,
            details={"role": role.value},
        )
    if commit:
        await db.commit()
        await db.refresh(user)
    return user


async def update_user(db: AsyncSession, user: User, data: UserUpdate) -> User:
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    await _ensure_unique(db, phone_number=changes.get("phone_number"), exclude_id=user.id)
    for field, value in changes.items():
        setattr(user, field, value)
    await db.commit()
    await db.refresh(user)
    return user


async def list_by_role(db: AsyncSession, role: UserRole) -> list[User]:
    result = await db.execute(select(User).where(User.role == role).order_by(User.created_at))
    return list(result.scalars())


async def get_admin(db: AsyncSession, admin_id: uuid.UUID) -> User:
    user = await db.get(User, admin_id)
    if user is None or user.role is not UserRole.ADMIN:
        raise NotFoundError("Admin not found")
    return user


async def set_active(db: AsyncSession, user: User, *, is_active: bool, actor_id: uuid.UUID) -> User:
    """Activate or deactivate an account. Deactivating revokes all of its tokens immediately."""
    if user.is_active == is_active:
        return user
    user.is_active = is_active
    if not is_active:
        user.token_version += 1
    audit.record(
        db,
        actor_id=actor_id,
        action=AuditAction.USER_ACTIVATED if is_active else AuditAction.USER_DEACTIVATED,
        entity_type="user",
        entity_id=user.id,
    )
    await db.commit()
    await db.refresh(user)
    return user
