"""Phase 2B tests: Non-destructive waveform edits, micro-crossfade DSP, and revision history."""

from __future__ import annotations

import io
import uuid
import wave
from array import array

import pytest
from app.db.session import get_session_factory, init_db
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.project import ProjectModel
from app.models.segment_take import SegmentTakeModel
from app.models.user import UserModel
from app.schemas.chapter import SegmentTakeEditOpSchema, SegmentTakeEditRevisionCreateSchema
from app.services.chapter import ChapterService
from app.services.stem_reconstruction import (
    apply_non_destructive_edits_f32,
    apply_non_destructive_edits_wav_bytes,
    float32_to_pcm16,
)
from sqlalchemy import delete, select


def _make_wav_bytes(samples_f32: array, sr: int = 24000) -> bytes:
    pcm = float32_to_pcm16(samples_f32)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def test_cut_with_micro_crossfade_eliminates_click_discontinuity():
    """Cutting between a +0.8 region and a -0.8 region must crossfade smoothly without a hard step."""
    sr = 24000
    # 0.0s - 0.5s: +0.8, 0.5s - 1.0s: 0.0 (to be cut), 1.0s - 1.5s: -0.8
    seg_a = array("f", [0.8] * (sr // 2))
    seg_mid = array("f", [0.0] * (sr // 2))
    seg_b = array("f", [-0.8] * (sr // 2))
    raw = array("f", seg_a)
    raw.extend(seg_mid)
    raw.extend(seg_b)

    edited = apply_non_destructive_edits_f32(
        raw,
        sr,
        [{"op": "cut", "start_ms": 500, "end_ms": 1000, "crossfade_ms": 5}],
    )

    # Overlap-crossfade removes 500ms + 5ms overlap = ~995ms remaining
    expected_samples = sr - int(round(0.005 * sr))
    assert abs(len(edited) - expected_samples) <= 2

    # Maximum sample-to-sample jump across the entire edited buffer must be smooth (<< 1.6 hard jump)
    max_step = max(abs(edited[i] - edited[i - 1]) for i in range(1, len(edited)))
    assert max_step < 0.05, (
        f"Expected smooth micro-crossfade without click, got max_step={max_step}"
    )


def test_insert_silence_and_wav_roundtrip():
    """Inserting 300ms silence at 200ms adds 300ms of samples with smooth boundary fades."""
    sr = 24000
    raw = array("f", [0.5] * (sr // 2))  # 500ms
    wav_in = _make_wav_bytes(raw, sr=sr)

    wav_out = apply_non_destructive_edits_wav_bytes(
        wav_in,
        [{"op": "insert_silence", "at_ms": 200, "duration_ms": 300, "crossfade_ms": 4}],
    )

    with wave.open(io.BytesIO(wav_out), "rb") as wf:
        assert wf.getframerate() == sr
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        n_frames = wf.getnframes()

    # 500ms + 300ms = 800ms
    expected = int(round(0.8 * sr))
    assert abs(n_frames - expected) <= 2


@pytest.mark.asyncio
async def test_take_edit_revision_history_undo_redo_and_revert():
    """Full DB lifecycle: create Rev 1 & Rev 2, undo to Rev 1, redo to Rev 2, and 1-click revert."""
    await init_db()
    proj_id = str(uuid.uuid4())
    chap_id = str(uuid.uuid4())
    seg_id = str(uuid.uuid4())
    take_id = str(uuid.uuid4())

    async with get_session_factory()() as db:
        owner = (await db.execute(select(UserModel).limit(1))).scalar_one()
        proj = ProjectModel(id=proj_id, title="Edit History Test Project", user_id=owner.id)
        chap = ChapterModel(
            id=chap_id,
            project_id=proj_id,
            chapter_number=1,
            title="Ch 1",
            mix_signature_sha256="existing_mix_sig_hash",
        )
        seg = ScriptSegmentModel(
            id=seg_id,
            chapter_id=chap_id,
            order_index=0,
            text="Hello world.",
            speaker="Narrator",
            active_take_id=take_id,
            audio_status="complete",
        )
        take = SegmentTakeModel(
            id=take_id,
            segment_id=seg_id,
            chapter_id=chap_id,
            project_id=proj_id,
            take_number=1,
            is_active=True,
            duration_ms=2000,
        )
        db.add_all([proj, chap, seg, take])
        await db.commit()

        try:
            # Initially no edits
            h0 = await ChapterService.list_take_edit_revisions(proj_id, seg_id, take_id, db)
            assert h0.active_revision_id is None
            assert h0.active_ops == []
            assert h0.revisions == []

            # Rev 1: Cut 100ms-300ms
            h1 = await ChapterService.create_take_edit_revision(
                proj_id,
                seg_id,
                take_id,
                SegmentTakeEditRevisionCreateSchema(
                    ops=[
                        SegmentTakeEditOpSchema(op="cut", start_ms=100, end_ms=300, crossfade_ms=4)
                    ],
                    resulting_duration_ms=1800,
                ),
                db,
            )
            assert len(h1.revisions) == 1
            rev1_id = h1.active_revision_id
            assert rev1_id is not None
            assert h1.revisions[0].revision_number == 1
            assert "Cut 0.10s" in h1.revisions[0].label

            # Chapter mix signature should be invalidated after edit
            chap_refreshed = await db.get(ChapterModel, chap_id)
            assert chap_refreshed is not None
            assert chap_refreshed.mix_signature_sha256 is None

            # Rev 2: Cut + Insert silence
            h2 = await ChapterService.create_take_edit_revision(
                proj_id,
                seg_id,
                take_id,
                SegmentTakeEditRevisionCreateSchema(
                    ops=[
                        SegmentTakeEditOpSchema(op="cut", start_ms=100, end_ms=300, crossfade_ms=4),
                        SegmentTakeEditOpSchema(
                            op="insert_silence", at_ms=500, duration_ms=250, crossfade_ms=4
                        ),
                    ],
                    resulting_duration_ms=2050,
                ),
                db,
            )
            assert len(h2.revisions) == 2
            rev2_id = h2.active_revision_id
            assert rev2_id != rev1_id
            assert len(h2.active_ops) == 2

            # Undo: activate Rev 1
            h_undo = await ChapterService.activate_take_edit_revision(
                proj_id, seg_id, take_id, rev1_id, db
            )
            assert h_undo.active_revision_id == rev1_id
            assert len(h_undo.active_ops) == 1

            # Redo: activate Rev 2
            h_redo = await ChapterService.activate_take_edit_revision(
                proj_id, seg_id, take_id, rev2_id, db
            )
            assert h_redo.active_revision_id == rev2_id
            assert len(h_redo.active_ops) == 2

            # 1-click Revert to Original
            h_rev = await ChapterService.revert_take_edits(proj_id, seg_id, take_id, db)
            assert h_rev.active_revision_id is None
            assert h_rev.active_ops == []
            # History is preserved for recovery
            assert len(h_rev.revisions) == 2
        finally:
            await db.execute(delete(ProjectModel).where(ProjectModel.id == proj_id))
            await db.commit()
