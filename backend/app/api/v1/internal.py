"""Internal execution-plane API (M12-AC-007).

Machine-token authenticated only. The desired-state contract carries intent,
inventory bindings and the pinned template reference — never credentials or a
rendered secret-bearing configuration.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import require_machine_scope
from app.db.session import get_db
from app.schemas.automation import (
    ComplianceResult,
    ComplianceSubmission,
    DesiredStateRead,
    InventoryDeviceRead,
)
from app.services import automation_service

router = APIRouter()


@router.get(
    "/desired-state/{device_id}",
    response_model=DesiredStateRead,
    summary="Desired state for a device (redacted, template-pinned)",
)
def desired_state(
    device_id: int,
    token: object = Depends(require_machine_scope("desired-state:read")),
    db: Session = Depends(get_db),
) -> DesiredStateRead:
    return automation_service.desired_state(db, device_id)


@router.get(
    "/inventory/devices",
    response_model=list[InventoryDeviceRead],
    summary="Redacted device inventory for automation identities",
)
def inventory_devices(
    token: object = Depends(require_machine_scope("inventory:read")),
    db: Session = Depends(get_db),
) -> list[dict]:
    return automation_service.inventory_devices(db)


@router.post(
    "/devices/{device_id}/compliance",
    response_model=ComplianceResult,
    summary="Submit a compliance result for a device",
)
def submit_compliance(
    device_id: int,
    payload: ComplianceSubmission,
    token: object = Depends(require_machine_scope("compliance:write")),
    db: Session = Depends(get_db),
) -> ComplianceResult:
    device = automation_service.record_compliance(
        db,
        device_id,
        payload.status,
        summary=payload.summary,
        actor=f"token:{token.name}",
    )
    return ComplianceResult(
        device_id=device.id,
        compliance_status=device.compliance_status,
        last_audited_at=device.last_audited_at,
    )
