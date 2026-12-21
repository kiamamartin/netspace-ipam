"""Schemas for the M12 automation inventory and identity foundation."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ORMModel

SiteStatus = Literal["active", "planned", "decommissioned"]
VlanStatus = Literal["active", "reserved", "deprecated"]
DeviceStatus = Literal["active", "planned", "retired"]
ComplianceStatus = Literal["disabled", "unknown", "compliant", "drift", "error"]
InterfaceMode = Literal["access", "trunk", "routed"]
InterfaceStatus = Literal["up", "down", "admin_down"]
MachineKind = Literal["auditor", "provisioner", "worker"]


# --- Sites -----------------------------------------------------------------

class SiteCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=32, pattern=r"^[A-Z][A-Z0-9-]*$")
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    address: str | None = Field(None, max_length=300)
    timezone: str | None = Field(None, max_length=64)
    status: SiteStatus = "active"


class SiteUpdate(BaseModel):
    code: str | None = Field(None, min_length=2, max_length=32, pattern=r"^[A-Z][A-Z0-9-]*$")
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    address: str | None = Field(None, max_length=300)
    timezone: str | None = Field(None, max_length=64)
    status: SiteStatus | None = None


class SiteRead(ORMModel):
    id: int
    code: str
    name: str
    description: str | None = None
    address: str | None = None
    timezone: str | None = None
    status: SiteStatus
    created_at: datetime
    updated_at: datetime


# --- VLANs -----------------------------------------------------------------

class VlanCreate(BaseModel):
    site_id: int
    vlan_id: int = Field(..., ge=1, le=4094)
    name: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    status: VlanStatus = "active"


class VlanUpdate(BaseModel):
    vlan_id: int | None = Field(None, ge=1, le=4094)
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    status: VlanStatus | None = None


class VlanRead(BaseModel):
    id: int
    site_id: int
    site_code: str | None = None
    site_name: str | None = None
    vlan_id: int
    name: str
    description: str | None = None
    status: VlanStatus
    subnet_count: int = 0
    created_at: datetime
    updated_at: datetime


# --- Devices ---------------------------------------------------------------

class DeviceCreate(BaseModel):
    hostname: str = Field(..., min_length=1, max_length=255)
    display_name: str | None = Field(None, max_length=255)
    site_id: int | None = None
    platform: str = Field(..., min_length=1, max_length=64)
    model: str | None = Field(None, max_length=120)
    serial_number: str | None = Field(None, max_length=120)
    management_ip: str | None = Field(None, max_length=64)
    status: DeviceStatus = "active"
    config_managed: bool = False
    audit_enabled: bool = False
    credential_ref: str | None = Field(None, max_length=255)
    template_release: str | None = Field(None, max_length=64)
    template_path: str | None = Field(None, max_length=255)


class DeviceUpdate(BaseModel):
    hostname: str | None = Field(None, min_length=1, max_length=255)
    display_name: str | None = Field(None, max_length=255)
    site_id: int | None = None
    platform: str | None = Field(None, min_length=1, max_length=64)
    model: str | None = Field(None, max_length=120)
    serial_number: str | None = Field(None, max_length=120)
    management_ip: str | None = Field(None, max_length=64)
    status: DeviceStatus | None = None
    config_managed: bool | None = None
    audit_enabled: bool | None = None
    credential_ref: str | None = Field(None, max_length=255)
    template_release: str | None = Field(None, max_length=64)
    template_path: str | None = Field(None, max_length=255)
    compliance_status: ComplianceStatus | None = None


class DeviceRead(BaseModel):
    id: int
    hostname: str
    display_name: str | None = None
    site_id: int | None = None
    site_code: str | None = None
    site_name: str | None = None
    platform: str
    model: str | None = None
    serial_number: str | None = None
    management_ip: str | None = None
    status: DeviceStatus
    config_managed: bool
    audit_enabled: bool
    credential_ref: str | None = None
    template_release: str | None = None
    template_path: str | None = None
    compliance_status: ComplianceStatus
    last_audited_at: datetime | None = None
    interface_count: int = 0
    created_at: datetime
    updated_at: datetime


class InterfaceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = None
    mode: InterfaceMode = "access"
    access_vlan_ref_id: int | None = None
    status: InterfaceStatus = "up"


class InterfaceUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = None
    mode: InterfaceMode | None = None
    access_vlan_ref_id: int | None = None
    status: InterfaceStatus | None = None


class IPAssignmentRead(BaseModel):
    id: int
    ip_address_id: int
    address: str
    interface_id: int
    interface_name: str
    device_id: int
    device_hostname: str
    created_at: datetime


class InterfaceRead(BaseModel):
    id: int
    device_id: int
    name: str
    description: str | None = None
    mode: InterfaceMode
    access_vlan_ref_id: int | None = None
    access_vlan_number: int | None = None
    access_vlan_name: str | None = None
    status: InterfaceStatus
    ip_assignments: list[IPAssignmentRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AssignmentCreate(BaseModel):
    ip_address_id: int


# --- Machine tokens --------------------------------------------------------

class MachineTokenCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    subject: str = Field(..., min_length=1, max_length=200)
    kind: MachineKind
    scopes: list[str] | None = None
    expires_in_minutes: int = Field(1440, ge=1, le=525_600)


class MachineTokenIssued(BaseModel):
    id: int
    name: str
    subject: str
    kind: MachineKind
    scopes: list[str]
    expires_at: datetime
    #: returned exactly once, at issue time; never stored or shown again
    token: str


class MachineTokenRead(BaseModel):
    id: int
    name: str
    subject: str
    kind: MachineKind
    token_prefix: str
    scopes: list[str]
    expires_at: datetime
    revoked_at: datetime | None = None
    last_used_at: datetime | None = None
    created_by: str | None = None
    created_at: datetime


# --- Desired state / compliance -------------------------------------------

class TemplateBinding(BaseModel):
    release: str | None = None
    path: str | None = None
    pinned: bool = False


class DesiredStateInterface(BaseModel):
    id: int
    name: str
    description: str | None = None
    mode: InterfaceMode
    status: InterfaceStatus
    access_vlan: dict[str, Any] | None = None
    ip_addresses: list[dict[str, Any]] = Field(default_factory=list)


class DesiredStateDevice(BaseModel):
    id: int
    hostname: str
    platform: str
    site: dict[str, Any] | None = None
    status: DeviceStatus
    config_managed: bool
    audit_enabled: bool
    compliance_status: ComplianceStatus


class DesiredStateRead(BaseModel):
    device: DesiredStateDevice
    template: TemplateBinding
    interfaces: list[DesiredStateInterface] = Field(default_factory=list)
    #: redaction guarantees: no credential_ref, secret, or rendered config
    generated_at: datetime
    schema_version: str = "desired-state-1.0"


class ComplianceSubmission(BaseModel):
    status: Literal["compliant", "drift", "error"]
    summary: str | None = Field(None, max_length=500)
    details: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


class InventoryDeviceRead(BaseModel):
    id: int
    hostname: str
    platform: str
    site_id: int | None = None
    site_code: str | None = None
    management_ip: str | None = None
    status: DeviceStatus
    config_managed: bool
    audit_enabled: bool
    compliance_status: ComplianceStatus
    template_release: str | None = None


class ComplianceResult(BaseModel):
    device_id: int
    compliance_status: ComplianceStatus
    last_audited_at: datetime


# Pydantic needs the config for request models that accept ORM objects.
SiteRead.model_config = ConfigDict(from_attributes=True)
