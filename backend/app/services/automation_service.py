"""Automation inventory and identity foundation (M12).

Owns the site/VLAN/device/interface registries, IP-to-interface assignments and
scoped machine identities. Legacy v1 fields stay authoritative for old clients
and are dual-written:

- ``networks.site`` / ``departments.site`` text <-> ``site_id``
- ``subnets.vlan_id`` <-> ``vlans`` registry (``subnets.vlan_ref_id``)
- ``ip_addresses.device`` <-> ``ip_interface_assignments``

Every mutation emits an audit event with the actor (username or
``token:<name>``) so automation changes are attributable (M12-AC-010).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Department,
    Device,
    Interface,
    IPAddress,
    IPInterfaceAssignment,
    MachineToken,
    Network,
    Site,
    Subnet,
    Vlan,
)
from app.models.audit import AuditEvent

PLATFORMS = ("cisco_ios_xe", "arista_eos", "cisco_nxos", "linux", "windows", "other")
MACHINE_SCOPES = ("inventory:read", "desired-state:read", "compliance:write", "jobs:create")
KIND_SCOPES: dict[str, tuple[str, ...]] = {
    # read inventory + report findings, no inventory writes, no job creation
    "auditor": ("inventory:read", "desired-state:read", "compliance:write"),
    "provisioner": ("inventory:read", "desired-state:read", "jobs:create"),
    "worker": ("inventory:read", "desired-state:read", "compliance:write", "jobs:create"),
}
HOSTNAME_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,254}$")
CREDENTIAL_REF_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,255}$")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _audit(
    db: Session,
    resource_type: str,
    resource_id: int,
    action: str,
    summary: str,
    actor: str | None,
) -> None:
    db.add(
        AuditEvent(
            actor=actor,
            resource_type=resource_type,
            resource_id=str(resource_id),
            action=action,
            summary=summary,
        )
    )


def _paged(items: list[dict[str, Any]], page: int, page_size: int) -> dict[str, Any]:
    start = (page - 1) * page_size
    total = len(items)
    return {
        "items": items[start : start + page_size],
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": max(1, -(-total // page_size)),
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# ---------------------------------------------------------------------------
# Sites
# ---------------------------------------------------------------------------


def site_data(site: Site) -> dict[str, Any]:
    return {
        "id": site.id,
        "code": site.code,
        "name": site.name,
        "description": site.description,
        "address": site.address,
        "timezone": site.timezone,
        "status": site.status,
        "created_at": _iso(site.created_at),
        "updated_at": _iso(site.updated_at),
    }


def get_site(db: Session, site_id: int) -> Site:
    site = db.get(Site, site_id)
    if site is None:
        raise ValueError("not_found")
    return site


def create_site(db: Session, data: dict[str, Any], actor: str | None = None) -> Site:
    code = data["code"].strip().upper()
    name = data["name"].strip()
    if db.scalar(select(Site).where(func.lower(Site.code) == code.lower())):
        raise ValueError("duplicate_code")
    if db.scalar(select(Site).where(func.lower(Site.name) == name.lower())):
        raise ValueError("duplicate_name")
    obj = Site(
        code=code,
        name=name,
        description=data.get("description"),
        address=data.get("address"),
        timezone=data.get("timezone"),
        status=data.get("status", "active"),
    )
    db.add(obj)
    db.flush()
    _audit(db, "site", obj.id, "create", f"Created site {obj.code} ({obj.name})", actor)
    db.commit()
    db.refresh(obj)
    return obj


def list_sites(
    db: Session, *, page: int = 1, page_size: int = 50, q: str | None = None, status: str | None = None
) -> dict[str, Any]:
    stmt = select(Site)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Site.code.ilike(like), Site.name.ilike(like), Site.address.ilike(like)))
    if status:
        stmt = stmt.where(Site.status == status)
    rows = list(db.scalars(stmt.order_by(Site.name)).all())
    return _paged([site_data(s) for s in rows], page, page_size)


def update_site(db: Session, site_id: int, data: dict[str, Any], actor: str | None = None) -> Site:
    obj = get_site(db, site_id)
    if data.get("code") is not None:
        code = data["code"].strip().upper()
        dup = db.scalar(
            select(Site).where(Site.id != site_id, func.lower(Site.code) == code.lower())
        )
        if dup:
            raise ValueError("duplicate_code")
        obj.code = code
    if data.get("name") is not None:
        name = data["name"].strip()
        dup = db.scalar(
            select(Site).where(Site.id != site_id, func.lower(Site.name) == name.lower())
        )
        if dup:
            raise ValueError("duplicate_name")
        obj.name = name
    for field in ("description", "address", "timezone", "status"):
        if field in data:
            setattr(obj, field, data[field])
    db.flush()
    _audit(db, "site", obj.id, "update", f"Updated site {obj.code}", actor)
    db.commit()
    db.refresh(obj)
    return obj


def delete_site(db: Session, site_id: int, actor: str | None = None) -> None:
    obj = get_site(db, site_id)
    references = {
        "networks": db.scalar(select(func.count()).select_from(Network).where(Network.site_id == site_id)),
        "departments": db.scalar(
            select(func.count()).select_from(Department).where(Department.site_id == site_id)
        ),
        "vlans": db.scalar(select(func.count()).select_from(Vlan).where(Vlan.site_id == site_id)),
        "devices": db.scalar(select(func.count()).select_from(Device).where(Device.site_id == site_id)),
    }
    if any(references.values()):
        raise ValueError("site_in_use")
    _audit(db, "site", obj.id, "delete", f"Deleted site {obj.code}", actor)
    db.delete(obj)
    db.commit()


# ---------------------------------------------------------------------------
# VLANs
# ---------------------------------------------------------------------------


def vlan_data(db: Session, vlan: Vlan) -> dict[str, Any]:
    site = db.get(Site, vlan.site_id)
    subnet_count = db.scalar(
        select(func.count()).select_from(Subnet).where(Subnet.vlan_ref_id == vlan.id)
    )
    return {
        "id": vlan.id,
        "site_id": vlan.site_id,
        "site_code": site.code if site else None,
        "site_name": site.name if site else None,
        "vlan_id": vlan.vlan_id,
        "name": vlan.name,
        "description": vlan.description,
        "status": vlan.status,
        "subnet_count": subnet_count or 0,
        "created_at": _iso(vlan.created_at),
        "updated_at": _iso(vlan.updated_at),
    }


def get_vlan(db: Session, vlan_id: int) -> Vlan:
    obj = db.get(Vlan, vlan_id)
    if obj is None:
        raise ValueError("not_found")
    return obj


def _link_legacy_subnets(db: Session, vlan: Vlan) -> None:
    """Dual-write: attach legacy (network site, vlan_id) subnets to the registry."""
    rows = db.scalars(
        select(Subnet)
        .join(Network, Subnet.network_id == Network.id)
        .where(Network.site_id == vlan.site_id, Subnet.vlan_id == vlan.vlan_id)
    ).all()
    for subnet in rows:
        subnet.vlan_ref_id = vlan.id


def create_vlan(db: Session, data: dict[str, Any], actor: str | None = None) -> Vlan:
    get_site(db, data["site_id"])
    number = int(data["vlan_id"])
    dup = db.scalar(
        select(Vlan).where(Vlan.site_id == data["site_id"], Vlan.vlan_id == number)
    )
    if dup:
        # conflicts are reported, never silently deduplicated (M12-AC-002)
        raise ValueError("duplicate_vlan")
    obj = Vlan(
        site_id=data["site_id"],
        vlan_id=number,
        name=data["name"].strip(),
        description=data.get("description"),
        status=data.get("status", "active"),
    )
    db.add(obj)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ValueError("duplicate_vlan") from None
    _link_legacy_subnets(db, obj)
    _audit(db, "vlan", obj.id, "create", f"Created VLAN {obj.vlan_id} ({obj.name})", actor)
    db.commit()
    db.refresh(obj)
    return obj


def list_vlans(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 50,
    q: str | None = None,
    site_id: int | None = None,
    vlan_id: int | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    stmt = select(Vlan)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Vlan.name.ilike(like), Vlan.description.ilike(like)))
    if site_id:
        stmt = stmt.where(Vlan.site_id == site_id)
    if vlan_id is not None:
        stmt = stmt.where(Vlan.vlan_id == vlan_id)
    if status:
        stmt = stmt.where(Vlan.status == status)
    rows = list(db.scalars(stmt.order_by(Vlan.site_id, Vlan.vlan_id)).all())
    return _paged([vlan_data(db, v) for v in rows], page, page_size)


def update_vlan(
    db: Session, vlan_id: int, data: dict[str, Any], actor: str | None = None
) -> Vlan:
    obj = get_vlan(db, vlan_id)
    if data.get("vlan_id") is not None and data["vlan_id"] != obj.vlan_id:
        number = int(data["vlan_id"])
        dup = db.scalar(
            select(Vlan).where(
                Vlan.id != vlan_id, Vlan.site_id == obj.site_id, Vlan.vlan_id == number
            )
        )
        if dup:
            raise ValueError("duplicate_vlan")
        obj.vlan_id = number
    if data.get("name") is not None:
        obj.name = data["name"].strip()
    for field in ("description", "status"):
        if field in data:
            setattr(obj, field, data[field])
    db.flush()
    _link_legacy_subnets(db, obj)
    _audit(db, "vlan", obj.id, "update", f"Updated VLAN {obj.vlan_id} ({obj.name})", actor)
    db.commit()
    db.refresh(obj)
    return obj


def delete_vlan(db: Session, vlan_id: int, actor: str | None = None) -> None:
    obj = get_vlan(db, vlan_id)
    if db.scalar(select(func.count()).select_from(Subnet).where(Subnet.vlan_ref_id == vlan_id)):
        raise ValueError("vlan_in_use")
    if db.scalar(
        select(func.count()).select_from(Interface).where(Interface.access_vlan_ref_id == vlan_id)
    ):
        raise ValueError("vlan_in_use")
    _audit(db, "vlan", obj.id, "delete", f"Deleted VLAN {obj.vlan_id} ({obj.name})", actor)
    db.delete(obj)
    db.commit()


def sync_subnet_vlan(db: Session, subnet: Subnet) -> None:
    """Dual-write the legacy ``subnets.vlan_id`` into the VLAN registry."""
    if subnet.vlan_id is None:
        subnet.vlan_ref_id = None
        return
    parent = subnet.network
    if parent is None or parent.site_id is None:
        return
    vlan = db.scalar(
        select(Vlan).where(Vlan.site_id == parent.site_id, Vlan.vlan_id == subnet.vlan_id)
    )
    if vlan is None:
        vlan = Vlan(
            site_id=parent.site_id,
            vlan_id=subnet.vlan_id,
            name=subnet.name[:200],
            description=f"Auto-registered from subnet {subnet.cidr}",
            status="active",
        )
        db.add(vlan)
        db.flush()
    subnet.vlan_ref_id = vlan.id


# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------


def _canonical_hostname(value: str) -> str:
    hostname = value.strip().lower()
    if not HOSTNAME_RE.match(hostname):
        raise ValueError("hostname_invalid")
    return hostname


def _normalize_management_ip(value: str | None) -> str | None:
    if value is None or not str(value).strip():
        return None
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError as exc:
        raise ValueError("invalid_address") from exc


def _validate_device_fields(db: Session, fields: dict[str, Any], exclude_id: int | None = None) -> None:
    if "hostname" in fields and fields["hostname"] is not None:
        hostname = _canonical_hostname(fields["hostname"])
        dup = db.scalar(
            select(Device).where(
                Device.id != exclude_id if exclude_id else Device.id.is_not(None),
                Device.hostname == hostname,
            )
        )
        if dup:
            raise ValueError("duplicate_hostname")
        fields["hostname"] = hostname
    if "management_ip" in fields:
        address = _normalize_management_ip(fields["management_ip"])
        if address is not None:
            dup = db.scalar(
                select(Device).where(
                    Device.id != exclude_id if exclude_id else Device.id.is_not(None),
                    Device.management_ip == address,
                )
            )
            if dup:
                raise ValueError("duplicate_management_ip")
        fields["management_ip"] = address
    if fields.get("platform") is not None and fields["platform"] not in PLATFORMS:
        raise ValueError("invalid_platform")
    credential_ref = fields.get("credential_ref")
    if credential_ref is not None and credential_ref != "":
        if not CREDENTIAL_REF_RE.match(credential_ref):
            raise ValueError("invalid_credential_ref")
    if "site_id" in fields and fields["site_id"] is not None:
        get_site(db, fields["site_id"])


def device_data(db: Session, device: Device) -> dict[str, Any]:
    site = db.get(Site, device.site_id) if device.site_id else None
    interface_count = db.scalar(
        select(func.count()).select_from(Interface).where(Interface.device_id == device.id)
    )
    return {
        "id": device.id,
        "hostname": device.hostname,
        "display_name": device.display_name,
        "site_id": device.site_id,
        "site_code": site.code if site else None,
        "site_name": site.name if site else None,
        "platform": device.platform,
        "model": device.model,
        "serial_number": device.serial_number,
        "management_ip": device.management_ip,
        "status": device.status,
        "config_managed": device.config_managed,
        "audit_enabled": device.audit_enabled,
        "credential_ref": device.credential_ref,
        "template_release": device.template_release,
        "template_path": device.template_path,
        "compliance_status": device.compliance_status,
        "last_audited_at": _iso(device.last_audited_at),
        "interface_count": interface_count or 0,
        "created_at": _iso(device.created_at),
        "updated_at": _iso(device.updated_at),
    }


def get_device(db: Session, device_id: int) -> Device:
    obj = db.get(Device, device_id)
    if obj is None:
        raise ValueError("not_found")
    return obj


def create_device(db: Session, data: dict[str, Any], actor: str | None = None) -> Device:
    fields = dict(data)
    _validate_device_fields(db, fields)
    managed = bool(fields.get("config_managed")) or bool(fields.get("audit_enabled"))
    if managed and (fields.get("site_id") is None or not fields.get("credential_ref")):
        # inventory-first: managed/audited devices need a site and a credential ref
        raise ValueError("managed_device_requires_site")
    obj = Device(
        hostname=fields["hostname"],
        display_name=fields.get("display_name"),
        site_id=fields.get("site_id"),
        platform=fields["platform"],
        model=fields.get("model"),
        serial_number=fields.get("serial_number"),
        management_ip=fields.get("management_ip"),
        status=fields.get("status", "active"),
        config_managed=bool(fields.get("config_managed")),
        audit_enabled=bool(fields.get("audit_enabled")),
        credential_ref=fields.get("credential_ref") or None,
        template_release=fields.get("template_release"),
        template_path=fields.get("template_path"),
        compliance_status="unknown" if managed else "disabled",
    )
    db.add(obj)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ValueError("duplicate_hostname") from None
    _audit(db, "device", obj.id, "create", f"Created device {obj.hostname}", actor)
    db.commit()
    db.refresh(obj)
    return obj


def list_devices(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 50,
    q: str | None = None,
    site_id: int | None = None,
    platform: str | None = None,
    compliance_status: str | None = None,
    config_managed: bool | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    stmt = select(Device)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Device.hostname.ilike(like),
                Device.display_name.ilike(like),
                Device.management_ip.ilike(like),
                Device.model.ilike(like),
            )
        )
    if site_id:
        stmt = stmt.where(Device.site_id == site_id)
    if platform:
        stmt = stmt.where(Device.platform == platform)
    if compliance_status:
        stmt = stmt.where(Device.compliance_status == compliance_status)
    if config_managed is not None:
        stmt = stmt.where(Device.config_managed == config_managed)
    if status:
        stmt = stmt.where(Device.status == status)
    rows = list(db.scalars(stmt.order_by(Device.hostname)).all())
    return _paged([device_data(db, d) for d in rows], page, page_size)


def update_device(
    db: Session, device_id: int, data: dict[str, Any], actor: str | None = None
) -> Device:
    obj = get_device(db, device_id)
    fields = {k: v for k, v in data.items()}
    _validate_device_fields(db, fields, exclude_id=device_id)
    managed = bool(fields.get("config_managed", obj.config_managed)) or bool(
        fields.get("audit_enabled", obj.audit_enabled)
    )
    site_id = fields.get("site_id", obj.site_id)
    credential_ref = fields.get("credential_ref", obj.credential_ref)
    if managed and (site_id is None or not credential_ref):
        raise ValueError("managed_device_requires_site")
    for field in (
        "hostname",
        "display_name",
        "site_id",
        "platform",
        "model",
        "serial_number",
        "management_ip",
        "status",
        "config_managed",
        "audit_enabled",
        "credential_ref",
        "template_release",
        "template_path",
    ):
        if field in fields:
            setattr(obj, field, fields[field])
    if "compliance_status" in fields and fields["compliance_status"]:
        obj.compliance_status = fields["compliance_status"]
    elif not managed:
        obj.compliance_status = "disabled"
    elif obj.compliance_status == "disabled":
        obj.compliance_status = "unknown"
    db.flush()
    _audit(db, "device", obj.id, "update", f"Updated device {obj.hostname}", actor)
    db.commit()
    db.refresh(obj)
    return obj


def delete_device(db: Session, device_id: int, actor: str | None = None) -> None:
    obj = get_device(db, device_id)
    assigned = db.scalar(
        select(func.count())
        .select_from(IPInterfaceAssignment)
        .join(Interface, IPInterfaceAssignment.interface_id == Interface.id)
        .where(Interface.device_id == device_id)
    )
    if assigned:
        raise ValueError("device_in_use")
    _audit(db, "device", obj.id, "delete", f"Deleted device {obj.hostname}", actor)
    db.delete(obj)
    db.commit()


# ---------------------------------------------------------------------------
# Interfaces and assignments
# ---------------------------------------------------------------------------


def assignment_data(db: Session, assignment: IPInterfaceAssignment) -> dict[str, Any]:
    interface = db.get(Interface, assignment.interface_id)
    device = db.get(Device, interface.device_id) if interface else None
    ip = db.get(IPAddress, assignment.ip_address_id)
    return {
        "id": assignment.id,
        "ip_address_id": assignment.ip_address_id,
        "address": ip.address if ip else "",
        "interface_id": assignment.interface_id,
        "interface_name": interface.name if interface else "",
        "device_id": interface.device_id if interface else 0,
        "device_hostname": device.hostname if device else "",
        "created_at": _iso(assignment.created_at),
    }


def interface_data(db: Session, interface: Interface) -> dict[str, Any]:
    vlan = db.get(Vlan, interface.access_vlan_ref_id) if interface.access_vlan_ref_id else None
    assignments = list(
        db.scalars(
            select(IPInterfaceAssignment)
            .where(IPInterfaceAssignment.interface_id == interface.id)
            .order_by(IPInterfaceAssignment.id)
        ).all()
    )
    return {
        "id": interface.id,
        "device_id": interface.device_id,
        "name": interface.name,
        "description": interface.description,
        "mode": interface.mode,
        "access_vlan_ref_id": interface.access_vlan_ref_id,
        "access_vlan_number": vlan.vlan_id if vlan else None,
        "access_vlan_name": vlan.name if vlan else None,
        "status": interface.status,
        "ip_assignments": [assignment_data(db, a) for a in assignments],
        "created_at": _iso(interface.created_at),
        "updated_at": _iso(interface.updated_at),
    }


def get_interface(db: Session, interface_id: int) -> Interface:
    obj = db.get(Interface, interface_id)
    if obj is None:
        raise ValueError("not_found")
    return obj


def _validate_vlan_for_device(db: Session, device: Device, vlan_ref_id: int | None) -> None:
    if vlan_ref_id is None:
        return
    vlan = get_vlan(db, vlan_ref_id)
    if device.site_id is None or vlan.site_id != device.site_id:
        # a VLAN from another site must never be assigned to this device
        raise ValueError("vlan_site_mismatch")


def create_interface(
    db: Session, device_id: int, data: dict[str, Any], actor: str | None = None
) -> Interface:
    device = get_device(db, device_id)
    name = data["name"].strip()
    if db.scalar(
        select(Interface).where(Interface.device_id == device_id, Interface.name == name)
    ):
        raise ValueError("duplicate_interface")
    _validate_vlan_for_device(db, device, data.get("access_vlan_ref_id"))
    obj = Interface(
        device_id=device_id,
        name=name,
        description=data.get("description"),
        mode=data.get("mode", "access"),
        access_vlan_ref_id=data.get("access_vlan_ref_id"),
        status=data.get("status", "up"),
    )
    db.add(obj)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ValueError("duplicate_interface") from None
    _audit(db, "interface", obj.id, "create", f"Created interface {device.hostname}:{obj.name}", actor)
    db.commit()
    db.refresh(obj)
    return obj


def update_interface(
    db: Session, interface_id: int, data: dict[str, Any], actor: str | None = None
) -> Interface:
    obj = get_interface(db, interface_id)
    device = get_device(db, obj.device_id)
    if data.get("name") is not None and data["name"].strip() != obj.name:
        name = data["name"].strip()
        dup = db.scalar(
            select(Interface).where(
                Interface.id != interface_id, Interface.device_id == obj.device_id, Interface.name == name
            )
        )
        if dup:
            raise ValueError("duplicate_interface")
        obj.name = name
    if "access_vlan_ref_id" in data:
        _validate_vlan_for_device(db, device, data["access_vlan_ref_id"])
        obj.access_vlan_ref_id = data["access_vlan_ref_id"]
    for field in ("description", "mode", "status"):
        if field in data:
            setattr(obj, field, data[field])
    db.flush()
    _audit(db, "interface", obj.id, "update", f"Updated interface {device.hostname}:{obj.name}", actor)
    db.commit()
    db.refresh(obj)
    return obj


def delete_interface(db: Session, interface_id: int, actor: str | None = None) -> None:
    obj = get_interface(db, interface_id)
    if db.scalar(
        select(func.count())
        .select_from(IPInterfaceAssignment)
        .where(IPInterfaceAssignment.interface_id == interface_id)
    ):
        raise ValueError("interface_in_use")
    device = get_device(db, obj.device_id)
    _audit(db, "interface", obj.id, "delete", f"Deleted interface {device.hostname}:{obj.name}", actor)
    db.delete(obj)
    db.commit()


def create_assignment(
    db: Session, interface_id: int, ip_address_id: int, actor: str | None = None
) -> IPInterfaceAssignment:
    interface = get_interface(db, interface_id)
    device = get_device(db, interface.device_id)
    ip = db.get(IPAddress, ip_address_id)
    if ip is None:
        raise ValueError("not_found")
    if db.scalar(
        select(IPInterfaceAssignment).where(IPInterfaceAssignment.ip_address_id == ip_address_id)
    ):
        raise ValueError("duplicate_assignment")
    if ip.status != "assigned":
        raise ValueError("invalid_transition")
    subnet = db.get(Subnet, ip.subnet_id)
    if subnet is not None and device.site_id is not None:
        parent = db.get(Network, subnet.network_id)
        if parent is not None and parent.site_id is not None and parent.site_id != device.site_id:
            # an address from another site is not a valid interface assignment
            raise ValueError("site_mismatch")
    obj = IPInterfaceAssignment(ip_address_id=ip_address_id, interface_id=interface_id)
    db.add(obj)
    # dual-write the legacy device column during the compatibility window
    ip.device = device.hostname
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ValueError("duplicate_assignment") from None
    _audit(
        db,
        "ip_interface_assignment",
        obj.id,
        "assign",
        f"Assigned {ip.address} to {device.hostname}:{interface.name}",
        actor,
    )
    _audit(
        db,
        "ip_address",
        ip.id,
        "assign",
        f"Assigned {ip.address} to interface {device.hostname}:{interface.name}",
        actor,
    )
    db.commit()
    db.refresh(obj)
    return obj


def delete_assignment(db: Session, assignment_id: int, actor: str | None = None) -> None:
    obj = db.get(IPInterfaceAssignment, assignment_id)
    if obj is None:
        raise ValueError("not_found")
    interface = db.get(Interface, obj.interface_id)
    device = db.get(Device, interface.device_id) if interface else None
    ip = db.get(IPAddress, obj.ip_address_id)
    db.delete(obj)
    if ip is not None and device is not None and ip.device == device.hostname:
        ip.device = None
    if ip is not None:
        _audit(
            db,
            "ip_address",
            ip.id,
            "unassign",
            f"Released {ip.address} from {device.hostname if device else 'interface'}",
            actor,
        )
    db.commit()


# ---------------------------------------------------------------------------
# Machine tokens
# ---------------------------------------------------------------------------


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _token_data(token: MachineToken) -> dict[str, Any]:
    return {
        "id": token.id,
        "name": token.name,
        "subject": token.subject,
        "kind": token.kind,
        "token_prefix": token.token_prefix,
        "scopes": sorted(token.scope_set()),
        "expires_at": _iso(token.expires_at),
        "revoked_at": _iso(token.revoked_at),
        "last_used_at": _iso(token.last_used_at),
        "created_by": token.created_by,
        "created_at": _iso(token.created_at),
    }


def issue_machine_token(
    db: Session, data: dict[str, Any], actor: str | None = None
) -> tuple[MachineToken, str]:
    if db.scalar(select(MachineToken).where(MachineToken.name == data["name"])):
        raise ValueError("duplicate_token_name")
    scopes = data.get("scopes") or list(KIND_SCOPES[data["kind"]])
    # explicit scopes may narrow a kind's ceiling, never widen it: an auditor
    # token can never carry jobs:create (M12-AC-006)
    if set(scopes) - set(KIND_SCOPES[data["kind"]]):
        raise ValueError("invalid_scope")
    raw = "nsp_" + secrets.token_urlsafe(32)
    token = MachineToken(
        name=data["name"].strip(),
        subject=data["subject"].strip(),
        kind=data["kind"],
        token_prefix=raw[:12],
        token_hash=hash_token(raw),
        scopes=",".join(sorted(set(scopes))),
        expires_at=_now() + timedelta(minutes=int(data.get("expires_in_minutes", 1440))),
        created_by=actor,
    )
    db.add(token)
    db.flush()
    _audit(db, "machine_token", token.id, "issue", f"Issued {token.kind} token '{token.name}'", actor)
    db.commit()
    db.refresh(token)
    return token, raw


def list_machine_tokens(db: Session) -> list[dict[str, Any]]:
    rows = list(db.scalars(select(MachineToken).order_by(MachineToken.name)).all())
    return [_token_data(t) for t in rows]


def revoke_machine_token(db: Session, token_id: int, actor: str | None = None) -> MachineToken:
    token = db.get(MachineToken, token_id)
    if token is None:
        raise ValueError("not_found")
    if token.revoked_at is None:
        token.revoked_at = _now()
        _audit(db, "machine_token", token.id, "revoke", f"Revoked token '{token.name}'", actor)
        db.commit()
        db.refresh(token)
    return token


def authenticate_machine_token(db: Session, raw: str) -> MachineToken | None:
    if not raw or len(raw) < 12:
        return None
    digest = hash_token(raw)
    candidates = db.scalars(
        select(MachineToken).where(MachineToken.token_prefix == raw[:12])
    ).all()
    for token in candidates:
        if hmac.compare_digest(token.token_hash, digest):
            if token.revoked_at is not None or token.expires_at < _now():
                return None
            token.last_used_at = _now()
            db.commit()
            return token
    return None


# ---------------------------------------------------------------------------
# Desired state and compliance (worker read/verify contract, M12-AC-007)
# ---------------------------------------------------------------------------


def desired_state(db: Session, device_id: int) -> dict[str, Any]:
    device = get_device(db, device_id)
    site = db.get(Site, device.site_id) if device.site_id else None
    interfaces = list(
        db.scalars(
            select(Interface).where(Interface.device_id == device.id).order_by(Interface.name)
        ).all()
    )
    rendered_interfaces = []
    for interface in interfaces:
        vlan = db.get(Vlan, interface.access_vlan_ref_id) if interface.access_vlan_ref_id else None
        assignments = list(
            db.scalars(
                select(IPInterfaceAssignment)
                .where(IPInterfaceAssignment.interface_id == interface.id)
                .order_by(IPInterfaceAssignment.id)
            ).all()
        )
        addresses = []
        for assignment in assignments:
            ip = db.get(IPAddress, assignment.ip_address_id)
            if ip is None:
                continue
            subnet = db.get(Subnet, ip.subnet_id)
            addresses.append(
                {
                    "address": ip.address,
                    "family": ip.family,
                    "subnet": None
                    if subnet is None
                    else {"id": subnet.id, "cidr": subnet.cidr, "name": subnet.name},
                }
            )
        rendered_interfaces.append(
            {
                "id": interface.id,
                "name": interface.name,
                "description": interface.description,
                "mode": interface.mode,
                "status": interface.status,
                "access_vlan": None
                if vlan is None
                else {"id": vlan.id, "vlan_id": vlan.vlan_id, "name": vlan.name},
                "ip_addresses": addresses,
            }
        )
    # Deliberately omits credential_ref and any rendered secret-bearing config.
    return {
        "device": {
            "id": device.id,
            "hostname": device.hostname,
            "platform": device.platform,
            "site": None
            if site is None
            else {"id": site.id, "code": site.code, "name": site.name},
            "status": device.status,
            "config_managed": device.config_managed,
            "audit_enabled": device.audit_enabled,
            "compliance_status": device.compliance_status,
        },
        "template": {
            "release": device.template_release,
            "path": device.template_path,
            "pinned": bool(device.template_release),
        },
        "interfaces": rendered_interfaces,
        "generated_at": _now().isoformat(),
        "schema_version": "desired-state-1.0",
    }


def record_compliance(
    db: Session,
    device_id: int,
    status: str,
    *,
    summary: str | None = None,
    actor: str | None = None,
) -> Device:
    device = get_device(db, device_id)
    if status not in ("compliant", "drift", "error"):
        raise ValueError("invalid_compliance_status")
    device.compliance_status = status
    device.last_audited_at = _now()
    _audit(
        db,
        "device",
        device.id,
        "compliance",
        f"Recorded compliance '{status}' for {device.hostname}" + (f": {summary}" if summary else ""),
        actor,
    )
    db.commit()
    db.refresh(device)
    return device


def inventory_devices(db: Session) -> list[dict[str, Any]]:
    rows = list(db.scalars(select(Device).order_by(Device.hostname)).all())
    items = []
    for device in rows:
        site = db.get(Site, device.site_id) if device.site_id else None
        items.append(
            {
                "id": device.id,
                "hostname": device.hostname,
                "platform": device.platform,
                "site_id": device.site_id,
                "site_code": site.code if site else None,
                "management_ip": device.management_ip,
                "status": device.status,
                "config_managed": device.config_managed,
                "audit_enabled": device.audit_enabled,
                "compliance_status": device.compliance_status,
                "template_release": device.template_release,
            }
        )
    return items
