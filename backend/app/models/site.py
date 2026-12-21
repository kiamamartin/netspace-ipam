"""Site model: stable registry for physical/logical locations (M12-AC-001).

The legacy ``networks.site`` / ``departments.site`` text columns stay readable
and are the compatibility surface; ``site_id`` links them to this registry.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Site(Base, TimestampMixin):
    __tablename__ = "sites"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'planned', 'decommissioned')", name="ck_site_status"
        ),
        CheckConstraint("length(code) >= 2 AND length(code) <= 32", name="ck_site_code_length"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(String(300))
    timezone: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
