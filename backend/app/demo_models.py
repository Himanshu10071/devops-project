"""Guest tables intentionally have no foreign keys to staff data."""
from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, Date, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import utcnow


class DemoIP(Base):
    __tablename__ = "demo_ips"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)
    actions: Mapped[list[int]] = mapped_column(JSON)
    starts: Mapped[list[int]] = mapped_column(JSON)
    request_minute: Mapped[int] = mapped_column(BigInteger)
    requests: Mapped[int] = mapped_column(Integer)


class DemoSession(Base):
    __tablename__ = "demo_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    ip_key: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)


class DemoMember(Base):
    __tablename__ = "demo_members"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_key: Mapped[str] = mapped_column(ForeignKey("demo_sessions.token_hash", ondelete="CASCADE"), index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    gender: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20))
    plan_id: Mapped[int]
    trainer_id: Mapped[int | None]
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DemoCheckIn(Base):
    __tablename__ = "demo_checkins"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("demo_members.id", ondelete="CASCADE"), index=True)
    checked_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
