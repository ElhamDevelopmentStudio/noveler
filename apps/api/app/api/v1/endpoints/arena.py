from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import UserModel
from app.schemas.arena import (
    ArenaLeaderboardResponse,
    ArenaPacksAndModelsResponse,
    ArenaSessionCreateSchema,
    ArenaSessionResponse,
    ArenaVoteCreateSchema,
)
from app.services.arena import ArenaService
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from novelova_core.models import ApiResponse
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


@router.get("/packs", response_model=ApiResponse[ArenaPacksAndModelsResponse])
async def list_arena_packs(
    current_user: UserModel = Depends(get_current_user),
):
    """Return standardized 4-line genre evaluation packs and available TTS models."""
    return ApiResponse(
        data=ArenaService.list_packs_and_models(),
        message="Arena packs and models retrieved successfully",
    )


@router.get("/sessions", response_model=ApiResponse[list[ArenaSessionResponse]])
async def list_arena_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List recent Voice & Model A/B Arena sessions."""
    data = await ArenaService.list_sessions(current_user.id, db, limit=limit)
    return ApiResponse(data=data, message="Arena sessions retrieved successfully")


@router.post("/sessions", response_model=ApiResponse[ArenaSessionResponse], status_code=201)
async def create_arena_session(
    payload: ArenaSessionCreateSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create and dispatch a new Voice & Model A/B Arena comparison session."""
    data = await ArenaService.create_session(current_user, payload, db)
    return ApiResponse(data=data, message="Arena session created successfully")


@router.get("/sessions/{session_id}", response_model=ApiResponse[ArenaSessionResponse])
async def get_arena_session(
    session_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get Arena session status, candidates, samples, and votes (auto-syncs Colab R2 receipts)."""
    data = await ArenaService.get_session(session_id, current_user.id, db)
    return ApiResponse(data=data, message="Arena session retrieved successfully")


@router.get("/sessions/{session_id}/candidates/{candidate_id}/audio/{line_id}")
async def get_arena_candidate_audio(
    session_id: str,
    candidate_id: str,
    line_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream CORS-safe WAV bytes for one Arena candidate evaluation line."""
    data, media_type = await ArenaService.get_candidate_sample_audio_bytes(
        session_id=session_id,
        candidate_id=candidate_id,
        line_id=line_id,
        user_id=current_user.id,
        db=db,
    )
    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.post("/sessions/{session_id}/vote", response_model=ApiResponse[ArenaSessionResponse])
async def cast_arena_vote(
    session_id: str,
    payload: ArenaVoteCreateSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Submit a blind or revealed preference vote for an Arena session."""
    data = await ArenaService.cast_vote(session_id, current_user.id, payload, db)
    return ApiResponse(data=data, message="Arena vote recorded successfully")


@router.post("/sessions/{session_id}/reveal", response_model=ApiResponse[ArenaSessionResponse])
async def reveal_arena_session(
    session_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Reveal hidden model & voice labels in a blind Arena session."""
    data = await ArenaService.reveal_session(session_id, current_user.id, db)
    return ApiResponse(data=data, message="Arena candidate identities revealed")


@router.get("/leaderboard", response_model=ApiResponse[ArenaLeaderboardResponse])
async def get_arena_leaderboard(
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return aggregated win-rate and speed (RTF) leaderboard across Arena votes."""
    data = await ArenaService.get_leaderboard(current_user.id, db)
    return ApiResponse(data=data, message="Arena leaderboard retrieved successfully")
