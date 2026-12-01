"""Imports every ORM model so `Base.metadata` is complete (used by Alembic and tests).

Add each new module's models here.
"""

from app.core.database import Base
from app.modules.users.models import User

__all__ = ["Base", "User"]
