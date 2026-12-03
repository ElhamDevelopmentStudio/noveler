from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ArenaEvalLineSchema(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    role: str = Field(default="narration", max_length=64)
    label: str = Field(default="Line", max_length=120)
    text: str = Field(..., min_length=1, max_length=1000)
    emotion: str | None = Field(default=None, max_length=64)


class ArenaEvalPackSchema(BaseModel):
    id: str
    name: str
    genre: str
    description: str
    lines: list[ArenaEvalLineSchema]


class ArenaModelOptionSchema(BaseModel):
    id: str
    name: str
    vram_mb: int
    description: str
    is_default: bool = False


class ArenaPacksAndModelsResponse(BaseModel):
    packs: list[ArenaEvalPackSchema]
    models: list[ArenaModelOptionSchema]


class ArenaCandidateSpecSchema(BaseModel):
    tts_model: str = Field(..., min_length=1, max_length=100)
    voice_id: str | None = Field(default=None, max_length=36)
    colab_account_id: str | None = Field(default=None, max_length=36)


class ArenaSessionCreateSchema(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    project_id: str | None = Field(default=None, max_length=36)
    pack_id: str = Field(default="litrpg_fantasy", max_length=64)
    custom_lines: list[ArenaEvalLineSchema] | None = Field(default=None, max_length=6)
    blind_mode: bool = Field(default=True)
    candidates: list[ArenaCandidateSpecSchema] = Field(..., min_length=2, max_length=3)
    allow_dev_offline: bool = Field(
        default=False,
        description="Generate deterministic synthetic WAVs locally for instant offline UI testing",
    )


class ArenaSampleSchema(BaseModel):
    line_id: str
    storage_key: str | None = None
    duration_ms: int | None = None
    gen_ms: int | None = None


class ArenaCandidateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    slot_label: str
    # Masked to None when session.blind_mode=True and session.revealed=False
    tts_model: str | None = None
    voice_id: str | None = None
    voice_name: str | None = None
    colab_account_id: str | None = None
    job_id: str | None = None
    status: str
    error_message: str | None = None
    cold_start_ms: int | None = None
    total_gen_ms: int | None = None
    audio_duration_ms: int | None = None
    rtf: float | None = None
    samples: list[ArenaSampleSchema] = Field(default_factory=list)
    created_at: datetime


class ArenaVoteCreateSchema(BaseModel):
    winner_candidate_id: str | None = Field(
        default=None, description="Winning candidate ID, or null for a tie"
    )
    criterion: Literal["overall", "emotion", "pronunciation", "consistency"] = Field(
        default="overall"
    )
    notes: str | None = Field(default=None, max_length=1000)
    reveal_after_vote: bool = Field(default=True)


class ArenaVoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    winner_candidate_id: str | None = None
    loser_candidate_id: str | None = None
    criterion: str
    notes: str | None = None
    created_at: datetime


class ArenaSessionResponse(BaseModel):
    id: str
    project_id: str | None = None
    title: str
    pack_id: str
    lines: list[ArenaEvalLineSchema]
    blind_mode: bool
    revealed: bool
    status: str
    winner_candidate_id: str | None = None
    candidates: list[ArenaCandidateResponse]
    votes: list[ArenaVoteResponse]
    estimated_wait_seconds: int = 180
    created_at: datetime
    updated_at: datetime


class ArenaLeaderboardEntrySchema(BaseModel):
    tts_model: str
    model_name: str
    wins: int
    losses: int
    ties: int
    total_votes: int
    win_rate: float
    avg_rtf: float | None = None
    auditions_completed: int


class ArenaLeaderboardResponse(BaseModel):
    entries: list[ArenaLeaderboardEntrySchema]
    total_sessions: int
    total_votes: int
