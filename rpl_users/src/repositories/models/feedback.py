from typing import Optional

from sqlalchemy import ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base_model import Base, AutoDateTime, BigInt, IntPK, SmallStr, Str


class Feedback(Base):
    """A problem, question or suggestion sent from the web app's feedback button."""

    __tablename__ = "feedback"

    id: Mapped[IntPK]
    # Kept without its author if the user is deleted.
    user_id: Mapped[Optional[BigInt]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    category: Mapped[SmallStr]
    message: Mapped[str] = mapped_column(Text)
    page: Mapped[Str]  # path the user was on
    user_agent: Mapped[Str]
    date_created: Mapped[AutoDateTime]
