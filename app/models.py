"""Imports every ORM model so `Base.metadata` is complete (used by Alembic and tests).

Add each new module's models here.
"""

from app.core.database import Base
from app.modules.access.models import AdminStateAccess
from app.modules.audit.models import AuditLog
from app.modules.bookings.models import Booking, Referral
from app.modules.case_notes.models import CaseNote
from app.modules.catalog.models import Service
from app.modules.enquiries.models import Enquiry
from app.modules.follow_ups.models import FollowUp
from app.modules.health_hub.models import Article, ArticleCategory
from app.modules.locations.models import LGA, State
from app.modules.media.models import MediaFile
from app.modules.notifications.models import Notification
from app.modules.outbox.models import OutboundEmail
from app.modules.payments.models import Payment
from app.modules.payouts.models import Payout, PayoutAccount, ProfessionalEarning
from app.modules.professionals.models import ProfessionalDocument, ProfessionalProfile
from app.modules.security.models import EmailCode, RateLimitBucket
from app.modules.users.models import User

__all__ = [
    "LGA",
    "AdminStateAccess",
    "Article",
    "ArticleCategory",
    "AuditLog",
    "Base",
    "Booking",
    "CaseNote",
    "EmailCode",
    "Enquiry",
    "FollowUp",
    "MediaFile",
    "Notification",
    "OutboundEmail",
    "Payment",
    "Payout",
    "PayoutAccount",
    "ProfessionalDocument",
    "ProfessionalEarning",
    "ProfessionalProfile",
    "RateLimitBucket",
    "Referral",
    "Service",
    "State",
    "User",
]
