"""Machine token issue/revoke flow (M12-AC-006).

Tokens are returned exactly once at issue time; list/read responses expose only
the non-secret prefix and scope metadata.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.db.session import get_db
from app.schemas.automation import MachineTokenCreate, MachineTokenIssued, MachineTokenRead
from app.services import automation_service

router = APIRouter()


@router.get("", response_model=list[MachineTokenRead], summary="List machine tokens (no secrets)")
def list_machine_tokens(actor: object = Depends(require_admin), db: Session = Depends(get_db)) -> list[dict]:
    return automation_service.list_machine_tokens(db)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=MachineTokenIssued,
    summary="Issue a scoped machine token (plaintext shown once)",
)
def issue_machine_token(
    payload: MachineTokenCreate,
    actor: object = Depends(require_admin),
    db: Session = Depends(get_db),
) -> MachineTokenIssued:
    token, raw = automation_service.issue_machine_token(
        db, payload.model_dump(), actor=getattr(actor, "username", None)
    )
    return MachineTokenIssued(
        id=token.id,
        name=token.name,
        subject=token.subject,
        kind=token.kind,
        scopes=sorted(token.scope_set()),
        expires_at=token.expires_at,
        token=raw,
    )


@router.delete(
    "/{token_id}",
    response_model=MachineTokenRead,
    summary="Revoke a machine token",
)
def revoke_machine_token(
    token_id: int,
    actor: object = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    token = automation_service.revoke_machine_token(
        db, token_id, actor=getattr(actor, "username", None)
    )
    return {
        "id": token.id,
        "name": token.name,
        "subject": token.subject,
        "kind": token.kind,
        "token_prefix": token.token_prefix,
        "scopes": sorted(token.scope_set()),
        "expires_at": token.expires_at,
        "revoked_at": token.revoked_at,
        "last_used_at": token.last_used_at,
        "created_by": token.created_by,
        "created_at": token.created_at,
    }
