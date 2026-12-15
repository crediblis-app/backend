"""Imports every ORM model so `Base.metadata` is complete (used by Alembic and tests).

Add each new module's models here.
"""

from app.core.database import Base
from app.modules.access.models import AdminStateAccess
from app.modules.audit.models import AuditLog
from app.modules.locations.models import LGA, State
from app.modules.users.models import User

__all__ = ["LGA", "AdminStateAccess", "AuditLog", "Base", "State", "User"]
