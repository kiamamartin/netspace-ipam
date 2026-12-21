"""Site-scoped VLAN registry (M12-AC-002).

VLAN numbers are unique per site, never globally: two sites may both use VLAN
10. ``subnets.vlan_id`` remains the writable legacy field and is dual-written
with ``subnets.vlan_ref_id`` during the compatibility window.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Vlan(Base, TimestampMixin):
    __tablename__ = "vlans"
    __table_args__ = (
        UniqueConstraint("site_id", "vlan_id", name="uq_vlan_site_number"),
        CheckConstraint("vlan_id >= 1 AND vlan_id <= 4094", name="ck_vlan_number"),
        CheckConstraint(
            "status IN ('active', 'reserved', 'deprecated')", name="ck_vlan_status"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(
        ForeignKey("sites.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    vlan_id: Mapped[int] = mapped_column(nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
