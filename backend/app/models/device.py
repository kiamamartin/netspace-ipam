"""Device and interface inventory plus IP-to-interface assignments (M12-AC-003/004).

Inventory is credential-free by design: a device stores only ``credential_ref``
(a pointer resolved at runtime by the execution plane). No password, key,
community string, or webhook secret column exists in this schema (M12-AC-005).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.ip_address import IPAddress
    from app.models.site import Site
    from app.models.vlan import Vlan

#: config_managed / audit_enabled are only meaningful with a site and a
#: credential reference (M12-AC-003: inventory-first device model).
_MANAGED_REQUIRES_SITE_AND_CREDENTIAL = (
    "(config_managed = false AND audit_enabled = false) "
    "OR (site_id IS NOT NULL AND credential_ref IS NOT NULL)"
)


class Device(Base, TimestampMixin):
    __tablename__ = "devices"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'planned', 'retired')", name="ck_device_status"
        ),
        CheckConstraint(
            "compliance_status IN ('disabled', 'unknown', 'compliant', 'drift', 'error')",
            name="ck_device_compliance",
        ),
        CheckConstraint(_MANAGED_REQUIRES_SITE_AND_CREDENTIAL, name="ck_device_managed_scope"),
        Index("ix_devices_site_platform", "site_id", "platform"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # canonical form is lower-case; uniqueness is enforced case-insensitively
    hostname: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(String(255))
    site_id: Mapped[int | None] = mapped_column(
        ForeignKey("sites.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    platform: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model: Mapped[str | None] = mapped_column(String(120))
    serial_number: Mapped[str | None] = mapped_column(String(120))
    management_ip: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    config_managed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    audit_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: pointer only — resolved by the worker, never the secret itself
    credential_ref: Mapped[str | None] = mapped_column(String(255))
    #: pinned Git template release; a moving branch must never define intent
    template_release: Mapped[str | None] = mapped_column(String(64))
    template_path: Mapped[str | None] = mapped_column(String(255))
    compliance_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="disabled", index=True
    )
    last_audited_at: Mapped[datetime | None] = mapped_column(DateTime)

    site: Mapped["Site | None"] = relationship(lazy="selectin")
    interfaces: Mapped[list["Interface"]] = relationship(
        back_populates="device", cascade="all, delete-orphan", lazy="selectin"
    )


class Interface(Base, TimestampMixin):
    __tablename__ = "device_interfaces"
    __table_args__ = (
        UniqueConstraint("device_id", "name", name="uq_interface_device_name"),
        CheckConstraint("mode IN ('access', 'trunk', 'routed')", name="ck_interface_mode"),
        CheckConstraint(
            "status IN ('up', 'down', 'admin_down')", name="ck_interface_status"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="access")
    access_vlan_ref_id: Mapped[int | None] = mapped_column(
        ForeignKey("vlans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="up")

    device: Mapped["Device"] = relationship(back_populates="interfaces")
    access_vlan: Mapped["Vlan | None"] = relationship(lazy="selectin")
    ip_assignments: Mapped[list["IPInterfaceAssignment"]] = relationship(
        back_populates="interface", cascade="all, delete-orphan", lazy="selectin"
    )


class IPInterfaceAssignment(Base, TimestampMixin):
    __tablename__ = "ip_interface_assignments"
    __table_args__ = (
        UniqueConstraint("ip_address_id", name="uq_assignment_ip"),
        Index("ix_assignment_interface", "interface_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ip_address_id: Mapped[int] = mapped_column(
        ForeignKey("ip_addresses.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    interface_id: Mapped[int] = mapped_column(
        ForeignKey("device_interfaces.id", ondelete="RESTRICT"), nullable=False
    )

    ip_address: Mapped["IPAddress"] = relationship(
        back_populates="interface_assignment", lazy="selectin"
    )
    interface: Mapped["Interface"] = relationship(back_populates="ip_assignments", lazy="selectin")
