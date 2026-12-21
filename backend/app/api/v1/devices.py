"""Device and interface inventory endpoints (M12-AC-003/004)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_operator
from app.db.session import get_db
from app.schemas.automation import (
    DeviceCreate,
    DeviceRead,
    DeviceUpdate,
    InterfaceCreate,
    InterfaceRead,
)
from app.services import automation_service

router = APIRouter()


@router.get("", summary="List devices")
def list_devices(
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    q: str | None = Query(None),
    site_id: int | None = Query(None),
    platform: str | None = Query(None),
    compliance_status: str | None = Query(None),
    config_managed: bool | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
) -> dict:
    return automation_service.list_devices(
        db,
        page=page,
        page_size=page_size,
        q=q,
        site_id=site_id,
        platform=platform,
        compliance_status=compliance_status,
        config_managed=config_managed,
        status=status_filter,
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=DeviceRead, summary="Create a device")
def create_device(
    payload: DeviceCreate,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> DeviceRead:
    obj = automation_service.create_device(
        db, payload.model_dump(), actor=getattr(actor, "username", None)
    )
    return automation_service.device_data(db, obj)


@router.get("/{device_id}", response_model=DeviceRead, summary="Get a device")
def get_device(device_id: int, db: Session = Depends(get_db)) -> DeviceRead:
    return automation_service.device_data(db, automation_service.get_device(db, device_id))


@router.patch("/{device_id}", response_model=DeviceRead, summary="Update a device")
def update_device(
    device_id: int,
    payload: DeviceUpdate,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> DeviceRead:
    obj = automation_service.update_device(
        db,
        device_id,
        payload.model_dump(exclude_unset=True),
        actor=getattr(actor, "username", None),
    )
    return automation_service.device_data(db, obj)


@router.delete("/{device_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a device")
def delete_device(
    device_id: int,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> Response:
    automation_service.delete_device(db, device_id, actor=getattr(actor, "username", None))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{device_id}/interfaces", response_model=list[InterfaceRead], summary="List device interfaces")
def list_interfaces(device_id: int, db: Session = Depends(get_db)) -> list[InterfaceRead]:
    device = automation_service.get_device(db, device_id)
    return [automation_service.interface_data(db, i) for i in device.interfaces]


@router.post(
    "/{device_id}/interfaces",
    status_code=status.HTTP_201_CREATED,
    response_model=InterfaceRead,
    summary="Create a device interface",
)
def create_interface(
    device_id: int,
    payload: InterfaceCreate,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> InterfaceRead:
    obj = automation_service.create_interface(
        db, device_id, payload.model_dump(), actor=getattr(actor, "username", None)
    )
    return automation_service.interface_data(db, obj)
