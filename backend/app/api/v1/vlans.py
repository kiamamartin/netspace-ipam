"""Site-scoped VLAN registry endpoints (M12-AC-002)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_operator
from app.db.session import get_db
from app.schemas.automation import VlanCreate, VlanRead, VlanUpdate
from app.services import automation_service

router = APIRouter()


@router.get("", summary="List VLANs (filter by site)")
def list_vlans(
    db: Session = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    q: str | None = Query(None),
    site_id: int | None = Query(None),
    vlan_id: int | None = Query(None, ge=1, le=4094),
    status_filter: str | None = Query(None, alias="status"),
) -> dict:
    return automation_service.list_vlans(
        db,
        page=page,
        page_size=page_size,
        q=q,
        site_id=site_id,
        vlan_id=vlan_id,
        status=status_filter,
    )


@router.post("", status_code=status.HTTP_201_CREATED, response_model=VlanRead, summary="Create a VLAN")
def create_vlan(
    payload: VlanCreate,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> VlanRead:
    obj = automation_service.create_vlan(
        db, payload.model_dump(), actor=getattr(actor, "username", None)
    )
    return automation_service.vlan_data(db, obj)


@router.get("/{vlan_pk}", response_model=VlanRead, summary="Get a VLAN")
def get_vlan(vlan_pk: int, db: Session = Depends(get_db)) -> VlanRead:
    return automation_service.vlan_data(db, automation_service.get_vlan(db, vlan_pk))


@router.patch("/{vlan_pk}", response_model=VlanRead, summary="Update a VLAN")
def update_vlan(
    vlan_pk: int,
    payload: VlanUpdate,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> VlanRead:
    obj = automation_service.update_vlan(
        db,
        vlan_pk,
        payload.model_dump(exclude_unset=True),
        actor=getattr(actor, "username", None),
    )
    return automation_service.vlan_data(db, obj)


@router.delete("/{vlan_pk}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete an unreferenced VLAN")
def delete_vlan(
    vlan_pk: int,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> Response:
    automation_service.delete_vlan(db, vlan_pk, actor=getattr(actor, "username", None))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
