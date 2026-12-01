from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db import Base

if TYPE_CHECKING:
    from .User import User


class UserSiteAccess(Base):
    """Whether a limited user may use one Site. A Site without a row follows the user's ``other_sites``."""

    __tablename__ = "user_site_access"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    site_key: Mapped[str] = mapped_column(primary_key=True, comment="Key of the Site")
    allowed: Mapped[bool] = mapped_column(comment="Whether the user may use the Site")

    user: Mapped["User"] = relationship(back_populates="site_access")
