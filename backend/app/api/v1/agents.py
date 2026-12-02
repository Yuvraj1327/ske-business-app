"""Delivery agents: shortage account, recoveries and live location."""
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import require_any_permission, require_permission
from app.core.security import CurrentUser, get_current_user
from app.db.session import get_db
from app.schemas.picklist import (
    AgentAccountResponse,
    AgentLocationRequest,
    AgentLocationResponse,
    AgentRecoveryRequest,
)
from app.services.delivery_service import DeliveryService

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("", response_model=list[AgentAccountResponse])
async def list_agent_accounts(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(require_any_permission("picklists.settle", "picklists.manage", "salesmen.manage")),
) -> list[AgentAccountResponse]:
    return await DeliveryService(db).agent_accounts(current_user)


@router.get("/locations", response_model=list[AgentLocationResponse])
async def agent_locations(
    db: AsyncSession = Depends(get_db),
    _: CurrentUser = Depends(require_permission("agents.track")),
) -> list[AgentLocationResponse]:
    """Where are my agents: last shared position per delivery agent."""
    return await DeliveryService(db).locations()


@router.post("/me/location", status_code=204)
async def share_my_location(
    payload: AgentLocationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> None:
    await DeliveryService(db).update_location(payload, current_user)


@router.delete("/me/location", status_code=204)
async def stop_sharing_location(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> None:
    await DeliveryService(db).stop_sharing(current_user)


@router.get("/me/account", response_model=AgentAccountResponse)
async def my_account(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> AgentAccountResponse:
    return await DeliveryService(db).agent_ledger(current_user.id, current_user)


@router.get("/{agent_id}/ledger", response_model=AgentAccountResponse)
async def agent_ledger(
    agent_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> AgentAccountResponse:
    return await DeliveryService(db).agent_ledger(agent_id, current_user)


@router.post("/{agent_id}/recovery", response_model=AgentAccountResponse, status_code=201)
async def record_recovery(
    agent_id: uuid.UUID,
    payload: AgentRecoveryRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
) -> AgentAccountResponse:
    return await DeliveryService(db).record_recovery(agent_id, payload, current_user)
