from fastapi import APIRouter, Depends, HTTPException

from backend.core.security import UserClaims, get_current_user
from backend.schemas import PacketCreate
from backend.services import packet_service
from backend.services.db_service import db

router = APIRouter()


@router.post("/api/packets")
async def create_packet(
    payload: PacketCreate,
    current_user: UserClaims = Depends(get_current_user),
):
    """Create a public shareable hiring manager packet (max 3 candidates)."""
    job = await db.get_job(payload.job_id, org_id=current_user.org_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    return await packet_service.create_hiring_packet(
        payload.job_id,
        payload.candidate_ids,
        current_user.org_id,
        expires_in_days=payload.expires_in_days,
    )


@router.get("/api/packets/{share_token}")
async def get_packet(share_token: str):
    """Public read-only endpoint for a hiring manager packet."""
    packet = await db.get_hiring_packet_by_token(share_token)
    if not packet:
        raise HTTPException(status_code=404, detail="Packet not found or expired")
    return packet
