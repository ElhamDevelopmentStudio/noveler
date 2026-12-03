from dataclasses import asdict

from app.api.deps import get_current_user
from app.core.audio_cpp_probe import probe_local_hardware
from app.models.user import UserModel
from app.services.local_audio_cpp import (
    HYBRID_MAX_LOCAL_SEGMENTS,
    get_session_drift_guard,
    select_execution_runtime,
    stream_audition_sse,
)
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from novelova_core.models import ApiResponse
from pydantic import BaseModel, Field

router = APIRouter()


class HybridRouteRequest(BaseModel):
    segment_count: int = Field(..., ge=1, le=5000)
    model_id: str = Field(default="qwen3-tts-0.6b-q8", min_length=1, max_length=100)
    prefer_local: bool = Field(default=True)


class StreamAuditionRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=600)
    model_id: str = Field(default="pocket-tts-q8", min_length=1, max_length=100)
    allow_dev_offline: bool = Field(default=True)


@router.get("/hardware")
async def get_local_hardware_status(
    current_user: UserModel = Depends(get_current_user),
):
    """Return local GPU/Metal probe, 80% VRAM guardrail badges, and session_drift telemetry."""
    report = probe_local_hardware()
    guard = get_session_drift_guard().snapshot()
    return ApiResponse(
        data={
            **report.to_dict(),
            "hybrid_max_local_segments": HYBRID_MAX_LOCAL_SEGMENTS,
            "drift_guard": asdict(guard),
        },
        message="Local hardware capabilities retrieved successfully",
    )


@router.post("/route-decision")
async def get_hybrid_route_decision(
    payload: HybridRouteRequest,
    current_user: UserModel = Depends(get_current_user),
):
    """Evaluate whether a workload routes to local audio.cpp or Google Colab Python batching."""
    decision = select_execution_runtime(
        segment_count=payload.segment_count,
        model_id=payload.model_id,
        prefer_local=payload.prefer_local,
    )
    return ApiResponse(
        data=decision.to_dict(),
        message="Hybrid execution route evaluated",
    )


@router.post("/session/recycle")
async def recycle_local_session(
    current_user: UserModel = Depends(get_current_user),
):
    """Manually recycle the local audio.cpp session_drift guard."""
    snap = get_session_drift_guard().recycle()
    return ApiResponse(
        data=asdict(snap),
        message="Local inference session recycled",
    )


@router.post("/audition-stream")
async def stream_local_audition(
    payload: StreamAuditionRequest,
    current_user: UserModel = Depends(get_current_user),
):
    """Stream chunked 24 kHz PCM16 audio frames over SSE for low-latency Studio auditions."""
    return StreamingResponse(
        stream_audition_sse(
            text=payload.text,
            model_id=payload.model_id,
            allow_dev_offline=payload.allow_dev_offline,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
