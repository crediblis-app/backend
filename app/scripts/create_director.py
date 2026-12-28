"""Bootstrap the Director (superior admin) account.

Usage:
    uv run python -m app.scripts.create_director --email d@example.com --phone 08012345678 \
        --first-name Ada --last-name Obi

The password is prompted for, never passed on the command line. The email is marked verified.
"""

import argparse
import asyncio
import getpass
import sys
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import SessionLocal
from app.core.exceptions import AppException
from app.modules.users import service
from app.modules.users.models import User, UserRole
from app.modules.users.schemas import UserCreate


async def create_director(db: AsyncSession, data: UserCreate) -> User:
    """Create the Director with the email already verified. Whoever runs this script is setting
    up the platform, and an unverified Director would silently get no notification emails."""
    user = await service.create_user(db, data, UserRole.DIRECTOR, commit=False)
    user.email_verified_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(user)
    return user


async def _create(data: UserCreate) -> None:
    async with SessionLocal() as db:
        user = await create_director(db, data)
        print(f"Director created: {user.email} ({user.id})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--phone", required=True)
    parser.add_argument("--first-name", required=True)
    parser.add_argument("--last-name", required=True)
    args = parser.parse_args()

    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Confirm password: "):
        sys.exit("Passwords do not match")

    try:
        data = UserCreate(
            email=args.email,
            phone_number=args.phone,
            first_name=args.first_name,
            last_name=args.last_name,
            password=password,
        )
        asyncio.run(_create(data))
    except ValidationError as exc:
        sys.exit(f"Invalid input:\n{exc}")
    except AppException as exc:
        sys.exit(exc.message)


if __name__ == "__main__":
    main()
