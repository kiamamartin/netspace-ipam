"""Interface lifecycle and IP assignment endpoints (M12-AC-004)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_operator
from app.db.session import get_db
from app.schemas.automation import (
    AssignmentCreate,
    InterfaceRead,
    InterfaceUpdate,
    IPAssignmentRead,
)
from app.services import automation_service

router = APIRouter()


@router.get("/{interface_id}", response_model=InterfaceRead, summary="Get an interface")
def get_interface(interface_id: int, db: Session = Depends(get_db)) -> InterfaceRead:
    return automation_service.interface_data(db, automation_service.get_interface(db, interface_id))


@router.patch("/{interface_id}", response_model=InterfaceRead, summary="Update an interface")
def update_interface(
    interface_id: int,
    payload: InterfaceUpdate,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> InterfaceRead:
    obj = automation_service.update_interface(
        db,
        interface_id,
        payload.model_dump(exclude_unset=True),
        actor=getattr(actor, "username", None),
    )
    return automation_service.interface_data(db, obj)


@router.delete(
    "/{interface_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an interface (blocked while addresses are assigned)",
)
def delete_interface(
    interface_id: int,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> Response:
    automation_service.delete_interface(db, interface_id, actor=getattr(actor, "username", None))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{interface_id}/assignments",
    status_code=status.HTTP_201_CREATED,
    response_model=IPAssignmentRead,
    summary="Assign a tracked IP address to an interface",
)
def create_assignment(
    interface_id: int,
    payload: AssignmentCreate,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> IPAssignmentRead:
    obj = automation_service.create_assignment(
        db,
        interface_id,
        payload.ip_address_id,
        actor=getattr(actor, "username", None),
    )
    return automation_service.assignment_data(db, obj)


@router.delete(
    "/{interface_id}/assignments/{assignment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Unassign an IP address from an interface",
)
def delete_assignment(
    interface_id: int,
    assignment_id: int,
    actor: object = Depends(require_operator),
    db: Session = Depends(get_db),
) -> Response:
    assignment = db.get(automation_service.IPInterfaceAssignment, assignment_id)
    if assignment is None or assignment.interface_id != interface_id:
        raise ValueError("not_found")
    automation_service.delete_assignment(
        db, assignment_id, actor=getattr(actor, "username", None)
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
