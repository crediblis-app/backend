"""Imports every ORM model so `Base.metadata` is complete (used by Alembic and tests).

Add each new module's models here.
"""

from app.core.database import Base
from app.modules.access.models import AdminStateAccess
from app.modules.audit.models import AuditLog
from app.modules.bookings.models import Booking, Referral
from app.modules.catalog.models import Service
from app.modules.enquiries.models import Enquiry
from app.modules.health_hub.models import Article, ArticleCategory
from app.modules.locations.models import LGA, State
from app.modules.media.models import MediaFile
from app.modules.professionals.models import ProfessionalDocument, ProfessionalProfile
from app.modules.users.models import User

__all__ = [
    "LGA",
    "AdminStateAccess",
    "Article",
    "ArticleCategory",
    "AuditLog",
    "Base",
    "Booking",
    "Enquiry",
    "MediaFile",
    "ProfessionalDocument",
    "ProfessionalProfile",
    "Referral",
    "Service",
    "State",
    "User",
]
