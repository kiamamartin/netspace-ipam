"""Hashed, scoped machine identities for the automation plane (M12-AC-006).

A token is shown exactly once at issue time. Only a SHA-256 hash, a short
lookup prefix and the scope list are stored, so a database dump cannot be
replayed as a credential.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class MachineToken(Base, TimestampMixin):
    __tablename__ = "machine_tokens"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('auditor', 'provisioner', 'worker')", name="ck_machine_token_kind"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    #: non-secret lookup prefix so verification is one indexed query
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    #: comma-separated canonical scopes, e.g. "compliance:write,inventory:read"
    scopes: Mapped[str] = mapped_column(String(300), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[str | None] = mapped_column(String(200))

    def scope_set(self) -> set[str]:
        return {s for s in self.scopes.split(",") if s}
