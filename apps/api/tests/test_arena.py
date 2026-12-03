"""Phase 3 tests: Voice & Model A/B Arena packs, blind masking, voting, and leaderboard."""

from __future__ import annotations

import pytest
from app.db.session import get_session_factory, init_db
from app.models.arena import ArenaSessionModel
from app.models.user import UserModel
from app.schemas.arena import (
    ArenaCandidateSpecSchema,
    ArenaSessionCreateSchema,
    ArenaVoteCreateSchema,
)
from app.services.arena import ArenaService
from sqlalchemy import delete, select


def test_standardized_arena_packs_and_models():
    res = ArenaService.list_packs_and_models()
    pack_ids = {p.id for p in res.packs}
    assert {"litrpg_fantasy", "thriller_noir", "romance_drama"}.issubset(pack_ids)
    for p in res.packs:
        assert len(p.lines) == 4
    model_ids = {m.id for m in res.models}
    assert "qwen3-tts" in model_ids
    assert "kokoro-82m" in model_ids


@pytest.mark.asyncio
async def test_arena_blind_session_audio_vote_reveal_and_leaderboard():
    await init_db()
    created_session_id: str | None = None

    async with get_session_factory()() as db:
        user = (await db.execute(select(UserModel).limit(1))).scalar_one()

        try:
            # 1. Create blind offline A/B session
            session = await ArenaService.create_session(
                user=user,
                payload=ArenaSessionCreateSchema(
                    title="LitRPG Blind Test",
                    pack_id="litrpg_fantasy",
                    blind_mode=True,
                    candidates=[
                        ArenaCandidateSpecSchema(tts_model="qwen3-tts"),
                        ArenaCandidateSpecSchema(tts_model="kokoro-82m"),
                    ],
                    allow_dev_offline=True,
                ),
                db=db,
            )
            created_session_id = session.id
            assert session.status == "ready"
            assert session.blind_mode is True
            assert session.revealed is False
            assert len(session.lines) == 4
            assert len(session.candidates) == 2

            # Blind mode must hide tts_model before reveal
            for cand in session.candidates:
                assert cand.tts_model is None
                assert cand.status == "ready"
                assert len(cand.samples) == 4
                assert cand.rtf is not None and cand.rtf > 0

            # 2. Stream WAV bytes for Slot A line_1
            cand_a = session.candidates[0]
            wav_bytes, media_type = await ArenaService.get_candidate_sample_audio_bytes(
                session_id=session.id,
                candidate_id=cand_a.id,
                line_id="line_1",
                user_id=user.id,
                db=db,
            )
            assert media_type == "audio/wav"
            assert wav_bytes[:4] == b"RIFF"
            assert wav_bytes[8:12] == b"WAVE"

            # 3. Cast vote for Slot A with reveal_after_vote=True
            after_vote = await ArenaService.cast_vote(
                session_id=session.id,
                user_id=user.id,
                payload=ArenaVoteCreateSchema(
                    winner_candidate_id=cand_a.id,
                    criterion="overall",
                    notes="Better whisper cadence on line 3",
                    reveal_after_vote=True,
                ),
                db=db,
            )
            assert after_vote.revealed is True
            assert after_vote.winner_candidate_id == cand_a.id
            assert len(after_vote.votes) == 1
            # Models are now revealed!
            revealed_models = {c.tts_model for c in after_vote.candidates}
            assert revealed_models == {"qwen3-tts", "kokoro-82m"}

            # 4. Leaderboard reflects the vote
            lb = await ArenaService.get_leaderboard(user.id, db)
            assert lb.total_sessions >= 1
            assert lb.total_votes >= 1
            entry_by_model = {e.tts_model: e for e in lb.entries}
            assert "qwen3-tts" in entry_by_model
            assert "kokoro-82m" in entry_by_model
            winner_model = next(c.tts_model for c in after_vote.candidates if c.id == cand_a.id)
            assert winner_model is not None
            assert entry_by_model[winner_model].wins >= 1
        finally:
            if created_session_id:
                await db.execute(
                    delete(ArenaSessionModel).where(ArenaSessionModel.id == created_session_id)
                )
                await db.commit()
