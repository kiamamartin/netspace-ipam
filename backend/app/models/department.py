"""Department model: reusable organizational unit with defaults for planning."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.site import Site


class Department(Base, TimestampMixin):
    __tablename__ = "departments"
    __table_args__ = (
        CheckConstraint(
            "vlan_id IS NULL OR (vlan_id >= 1 AND vlan_id <= 4094)", name="ck_dept_vlan"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    default_host_requirement: Mapped[int] = mapped_column(nullable=False, default=10)
    vlan_id: Mapped[int | None] = mapped_column(index=True)
    site: Mapped[str | None] = mapped_column(String(200), index=True)
    #: registry link; the legacy ``site`` text stays readable (M12-AC-001)
    site_id: Mapped[int | None] = mapped_column(
        ForeignKey("sites.id", ondelete="RESTRICT"), nullable=True, index=True
    )

    site_ref: Mapped["Site | None"] = relationship(lazy="selectin")
