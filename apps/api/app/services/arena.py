"""Voice & Model A/B Arena service (Phase 3).

Runs standardized 4-line genre evaluation packs across 2-3 TTS models or voices using
Google Colab GPU workers (via ColabWorkerService + R2 manifest/receipt protocol) or
deterministic offline WAV synthesis for local development/testing.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import random
import tempfile
import uuid
import wave
from array import array
from pathlib import Path
from typing import Any

from app.core.arena_packs import ARENA_EVAL_PACKS
from app.core.config import settings
from app.core.storage import get_s3_client
from app.core.tts_catalog import TTS_MODELS_CATALOG
from app.models.arena import ArenaCandidateModel, ArenaSessionModel, ArenaVoteModel
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.colab_account import ColabAccountModel
from app.models.project import ProjectModel
from app.models.user import UserModel
from app.models.voice import VoiceModel
from app.schemas.arena import (
    ArenaCandidateResponse,
    ArenaEvalLineSchema,
    ArenaEvalPackSchema,
    ArenaLeaderboardEntrySchema,
    ArenaLeaderboardResponse,
    ArenaModelOptionSchema,
    ArenaPacksAndModelsResponse,
    ArenaSampleSchema,
    ArenaSessionCreateSchema,
    ArenaSessionResponse,
    ArenaVoteCreateSchema,
    ArenaVoteResponse,
)
from app.services.colab_worker import ColabWorkerService
from app.services.kaggle_worker import KaggleWorkerService, build_kaggle_worker_script
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.arena")

DEV_ARENA_DIR = Path(tempfile.gettempdir()) / "novelova_arena_dev"


def _synthesize_dev_offline_wav(
    seed_text: str, pitch_hz: float, duration_sec: float = 1.6
) -> bytes:
    """Create a pleasant, distinct sine-envelope WAV clip for offline Arena UI testing."""
    sr = 24000
    n = max(1200, int(round(duration_sec * sr)))
    # Slight deterministic pitch variation per line
    offset_hz = (sum(ord(c) for c in seed_text) % 60) - 30
    freq = max(140.0, pitch_hz + offset_hz)
    pcm = array("h")
    fade = min(1200, n // 6)
    for i in range(n):
        env = 1.0
        if i < fade:
            env = i / float(fade)
        elif i > n - fade:
            env = (n - i) / float(fade)
        # Gentle harmonic tone with subtle syllable amplitude modulation
        mod = 0.65 + 0.35 * math.sin(2.0 * math.pi * 3.5 * i / sr)
        sample = (
            0.22
            * env
            * mod
            * (
                math.sin(2.0 * math.pi * freq * i / sr)
                + 0.35 * math.sin(2.0 * math.pi * (freq * 1.5) * i / sr)
            )
        )
        pcm.append(max(-32767, min(32767, int(round(sample * 32767.0)))))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class ArenaService:
    @staticmethod
    def list_packs_and_models() -> ArenaPacksAndModelsResponse:
        packs = [
            ArenaEvalPackSchema(
                id=p.id,
                name=p.name,
                genre=p.genre,
                description=p.description,
                lines=[
                    ArenaEvalLineSchema(
                        id=ln.id, role=ln.role, label=ln.label, text=ln.text, emotion=ln.emotion
                    )
                    for ln in p.lines
                ],
            )
            for p in ARENA_EVAL_PACKS.values()
        ]
        models = [
            ArenaModelOptionSchema(
                id=spec.id,
                name=spec.name,
                vram_mb=spec.vram_mb,
                description=spec.description,
                is_default=spec.is_default,
            )
            for spec in TTS_MODELS_CATALOG.values()
        ]
        return ArenaPacksAndModelsResponse(packs=packs, models=models)

    @staticmethod
    def _serialize_session(session: ArenaSessionModel) -> ArenaSessionResponse:
        hide_identity = bool(session.blind_mode and not session.revealed)
        candidates: list[ArenaCandidateResponse] = []
        for c in sorted(session.candidates or [], key=lambda x: x.slot_label):
            samples = [
                ArenaSampleSchema(
                    line_id=str(s.get("line_id", "")),
                    storage_key=s.get("storage_key"),
                    duration_ms=s.get("duration_ms"),
                    gen_ms=s.get("gen_ms"),
                )
                for s in (c.samples_json or [])
            ]
            candidates.append(
                ArenaCandidateResponse(
                    id=c.id,
                    session_id=c.session_id,
                    slot_label=c.slot_label,
                    tts_model=None if hide_identity else c.tts_model,
                    voice_id=None if hide_identity else c.voice_id,
                    voice_name=None if hide_identity else c.voice_name,
                    colab_account_id=None if hide_identity else c.colab_account_id,
                    job_id=c.job_id,
                    status=c.status,
                    error_message=c.error_message,
                    cold_start_ms=c.cold_start_ms,
                    total_gen_ms=c.total_gen_ms,
                    audio_duration_ms=c.audio_duration_ms,
                    rtf=c.rtf,
                    samples=samples,
                    created_at=c.created_at,
                )
            )

        lines = [
            ArenaEvalLineSchema(
                id=str(ln.get("id", f"line_{i + 1}")),
                role=str(ln.get("role", "narration")),
                label=str(ln.get("label", f"Line {i + 1}")),
                text=str(ln.get("text", "")),
                emotion=ln.get("emotion"),
            )
            for i, ln in enumerate(session.lines_json or [])
        ]

        return ArenaSessionResponse(
            id=session.id,
            project_id=session.project_id,
            title=session.title,
            pack_id=session.pack_id,
            lines=lines,
            blind_mode=session.blind_mode,
            revealed=session.revealed,
            status=session.status,
            winner_candidate_id=session.winner_candidate_id,
            candidates=candidates,
            votes=[ArenaVoteResponse.model_validate(v) for v in (session.votes or [])],
            estimated_wait_seconds=180
            if any(c.status in ("queued", "running") for c in candidates)
            else 0,
            created_at=session.created_at,
            updated_at=session.updated_at,
        )

    @classmethod
    async def create_session(
        cls,
        user: UserModel,
        payload: ArenaSessionCreateSchema,
        db: AsyncSession,
    ) -> ArenaSessionResponse:
        # Resolve evaluation lines from pack or custom_lines
        if payload.pack_id == "custom" and payload.custom_lines:
            lines_data = [ln.model_dump() for ln in payload.custom_lines]
            pack_title = "Custom Audition"
        else:
            pack = ARENA_EVAL_PACKS.get(payload.pack_id)
            if not pack:
                raise ValidationError(f"Unknown evaluation pack '{payload.pack_id}'")
            lines_data = [
                {
                    "id": ln.id,
                    "role": ln.role,
                    "label": ln.label,
                    "text": ln.text,
                    "emotion": ln.emotion,
                }
                for ln in pack.lines
            ]
            pack_title = pack.name

        # Validate models and resolve voice names
        resolved_specs: list[dict[str, Any]] = []
        for spec in payload.candidates:
            model_id = spec.tts_model.strip().lower()
            if model_id not in TTS_MODELS_CATALOG:
                raise ValidationError(f"Unsupported TTS model '{spec.tts_model}'")
            voice_name: str | None = None
            if spec.voice_id:
                v = await db.get(VoiceModel, spec.voice_id)
                if v:
                    voice_name = v.name
            resolved_specs.append(
                {
                    "tts_model": model_id,
                    "voice_id": spec.voice_id,
                    "voice_name": voice_name,
                    "colab_account_id": spec.colab_account_id,
                }
            )

        # Shuffle candidate order when blind_mode=True so Slot A/B/C are unbiased
        if payload.blind_mode:
            random.shuffle(resolved_specs)

        session_id = str(uuid.uuid4())
        session = ArenaSessionModel(
            id=session_id,
            user_id=user.id,
            project_id=payload.project_id,
            title=(payload.title or f"Arena · {pack_title}").strip()[:255],
            pack_id=payload.pack_id,
            lines_json=lines_data,
            blind_mode=payload.blind_mode,
            revealed=not payload.blind_mode,
            status="running",
        )
        db.add(session)

        # Load user's active Colab accounts for GPU dispatch when not offline
        colab_accounts: list[ColabAccountModel] = []
        if not payload.allow_dev_offline:
            colab_accounts = list(
                (
                    await db.execute(
                        select(ColabAccountModel).where(
                            ColabAccountModel.user_id == user.id,
                            ColabAccountModel.is_active == True,  # noqa: E712
                        )
                    )
                )
                .scalars()
                .all()
            )
            if not colab_accounts:
                raise ValidationError(
                    "No active Google Colab accounts found. Add a Colab account in Settings or enable Offline Preview."
                )

        slot_labels = ["A", "B", "C"]
        candidates: list[ArenaCandidateModel] = []
        for idx, spec in enumerate(resolved_specs):
            cand_id = str(uuid.uuid4())
            job_id = f"arena_{session_id[:8]}_{cand_id[:8]}"
            cand = ArenaCandidateModel(
                id=cand_id,
                session_id=session_id,
                slot_label=slot_labels[idx],
                tts_model=spec["tts_model"],
                voice_id=spec["voice_id"],
                voice_name=spec["voice_name"],
                colab_account_id=spec["colab_account_id"],
                job_id=job_id,
                status="queued",
                samples_json=[],
            )
            db.add(cand)
            candidates.append(cand)

        await db.flush()

        if payload.allow_dev_offline:
            DEV_ARENA_DIR.mkdir(parents=True, exist_ok=True)
            pitches = [220.0, 293.66, 349.23]
            for idx, cand in enumerate(candidates):
                samples_list: list[dict[str, Any]] = []
                total_audio_ms = 0
                total_gen_ms = 0
                for line in lines_data:
                    dur_sec = max(1.1, min(3.2, len(line["text"].split()) * 0.14))
                    wav_bytes = _synthesize_dev_offline_wav(
                        f"{cand.id}:{line['text']}",
                        pitch_hz=pitches[idx % len(pitches)],
                        duration_sec=dur_sec,
                    )
                    rel_key = f"dev_arena/{session_id}/{cand.id}/{line['id']}.wav"
                    local_file = DEV_ARENA_DIR / f"{session_id}_{cand.id}_{line['id']}.wav"
                    local_file.write_bytes(wav_bytes)
                    dur_ms = int(round(dur_sec * 1000))
                    gen_ms = int(round(dur_ms * (0.28 + idx * 0.09)))
                    total_audio_ms += dur_ms
                    total_gen_ms += gen_ms
                    samples_list.append(
                        {
                            "line_id": line["id"],
                            "storage_key": rel_key,
                            "duration_ms": dur_ms,
                            "gen_ms": gen_ms,
                        }
                    )
                cand.samples_json = samples_list
                cand.cold_start_ms = 420 + idx * 180
                cand.total_gen_ms = total_gen_ms
                cand.audio_duration_ms = total_audio_ms
                cand.rtf = round(total_gen_ms / max(1, total_audio_ms), 3)
                cand.status = "ready"
            session.status = "ready"
        else:
            # Dispatch each candidate to Google Colab (round-robin or explicit account)
            for idx, cand in enumerate(candidates):
                acc = next(
                    (a for a in colab_accounts if a.id == cand.colab_account_id),
                    colab_accounts[idx % len(colab_accounts)],
                )
                cand.colab_account_id = acc.id
                try:
                    await cls._dispatch_candidate_to_colab(session, cand, lines_data, acc, user)
                    cand.status = "running"
                except Exception as exc:
                    logger.error("Failed to dispatch Arena candidate %s to Colab: %s", cand.id, exc)
                    cand.status = "failed"
                    cand.error_message = str(exc)[:500]
            if all(c.status == "failed" for c in candidates):
                session.status = "failed"

        await db.commit()
        await db.refresh(session)
        return cls._serialize_session(session)

    @staticmethod
    async def _dispatch_candidate_to_colab(
        session: ArenaSessionModel,
        cand: ArenaCandidateModel,
        lines_data: list[dict[str, Any]],
        account: ColabAccountModel,
        user: UserModel,
    ) -> None:
        """Build a transient 4-segment manifest and launch it on Google Colab."""
        transient_proj = ProjectModel(
            id=f"arena_{session.id}",
            title=session.title,
            user_id=user.id,
            settings={
                "default_male_voice_id": cand.voice_id,
                "default_male_voice_name": cand.voice_name,
                "default_female_voice_id": cand.voice_id,
                "default_female_voice_name": cand.voice_name,
            },
        )
        transient_segs = [
            ScriptSegmentModel(
                id=f"{cand.id}_{line['id']}",
                chapter_id=cand.id,
                order_index=i,
                text=line["text"],
                speaker="Narrator",
                emotion=line.get("emotion"),
                delivery_type="dialogue" if line.get("role") == "dialogue" else "narration",
                is_dialogue=line.get("role") == "dialogue",
            )
            for i, line in enumerate(lines_data)
        ]
        transient_chap = ChapterModel(
            id=cand.id,
            project_id=transient_proj.id,
            chapter_number=1,
            title=f"Arena {cand.slot_label}",
            segments=transient_segs,
        )

        job_id = cand.job_id or str(uuid.uuid4())
        await KaggleWorkerService.create_job_manifest(
            project=transient_proj,
            chapter=transient_chap,
            tts_model=cand.tts_model,
            job_id=job_id,
        )
        script_code = build_kaggle_worker_script(
            job_id=job_id,
            project_id=transient_proj.id,
            tts_model=cand.tts_model,
            r2_endpoint=settings.r2_effective_endpoint,
            r2_bucket=settings.R2_BUCKET,
            r2_access_key=settings.R2_ACCESS_KEY_ID,
            r2_secret_key=settings.R2_SECRET_ACCESS_KEY,
            cache_to_dataset=False,
        )
        runtime = await ColabWorkerService.provision_gpu_runtime(account=account)
        endpoint = runtime["endpoint"]
        try:
            await ColabWorkerService.upload_and_launch_script(
                runtime=runtime,
                script_source=script_code,
                remote_filename=f"novelova_arena_{job_id[:8]}.py",
            )
        except Exception:
            await ColabWorkerService.unassign_runtime(account, endpoint)
            raise

    @classmethod
    async def sync_session(
        cls,
        session: ArenaSessionModel,
        db: AsyncSession,
    ) -> None:
        """Poll R2 receipts for any running Colab Arena candidates."""
        if session.status in ("ready", "failed"):
            return

        s3 = get_s3_client()
        if not s3:
            return

        changed = False
        for cand in session.candidates or []:
            if cand.status not in ("queued", "running") or not cand.job_id:
                continue
            receipt: dict[str, Any] | None = None
            for receipt_key in (
                f"jobs/{cand.job_id}/receipts/ch_1_complete.json",
                f"jobs/{cand.job_id}/receipt.json",
            ):
                try:
                    obj = await asyncio.to_thread(
                        s3.get_object, Bucket=settings.R2_BUCKET, Key=receipt_key
                    )
                    raw = await asyncio.to_thread(obj["Body"].read)
                    receipt = json.loads(raw.decode("utf-8"))
                    break
                except Exception:
                    continue
            if not receipt:
                continue

            status = str(receipt.get("status", "")).lower()
            if status in ("complete", "completed", "success"):
                alignments = receipt.get("alignments") or receipt.get("alignment") or []
                align_by_seg = {str(a.get("segment_id", "")): a for a in alignments}
                samples: list[dict[str, Any]] = []
                total_audio_ms = 0
                for line in session.lines_json or []:
                    seg_id = f"{cand.id}_{line['id']}"
                    a = align_by_seg.get(seg_id, {})
                    dur_ms = int(a.get("duration_ms") or 0)
                    total_audio_ms += dur_ms
                    samples.append(
                        {
                            "line_id": line["id"],
                            "storage_key": a.get("storage_key")
                            or f"projects/arena_{session.id}/audio/takes/{seg_id}.wav",
                            "duration_ms": dur_ms or None,
                            "gen_ms": None,
                        }
                    )
                if total_audio_ms <= 0 and receipt.get("duration_seconds"):
                    total_audio_ms = int(round(float(receipt["duration_seconds"]) * 1000))
                cand.samples_json = samples
                cand.audio_duration_ms = total_audio_ms or None
                elapsed_s = float(receipt.get("elapsed_seconds") or 0)
                if elapsed_s <= 0 and cand.created_at:
                    from datetime import UTC, datetime

                    created = cand.created_at
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=UTC)
                    elapsed_s = max(0.1, (datetime.now(UTC) - created).total_seconds())
                if elapsed_s > 0:
                    cand.total_gen_ms = int(round(elapsed_s * 1000))
                    if total_audio_ms > 0:
                        cand.rtf = round(cand.total_gen_ms / total_audio_ms, 3)
                cand.status = "ready"
                changed = True
            elif status in ("failed", "error"):
                cand.status = "failed"
                cand.error_message = str(receipt.get("error") or "Worker reported failure")[:500]
                changed = True

        if changed:
            statuses = [c.status for c in (session.candidates or [])]
            if statuses and all(s == "ready" for s in statuses):
                session.status = "ready"
            elif statuses and all(s == "failed" for s in statuses):
                session.status = "failed"
            elif any(s == "ready" for s in statuses) and all(
                s in ("ready", "failed") for s in statuses
            ):
                session.status = "ready"
            await db.commit()
            await db.refresh(session)

    @classmethod
    async def list_sessions(
        cls,
        user_id: str,
        db: AsyncSession,
        limit: int = 20,
    ) -> list[ArenaSessionResponse]:
        rows = (
            (
                await db.execute(
                    select(ArenaSessionModel)
                    .where(ArenaSessionModel.user_id == user_id)
                    .order_by(ArenaSessionModel.created_at.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        return [cls._serialize_session(r) for r in rows]

    @classmethod
    async def get_session(
        cls,
        session_id: str,
        user_id: str,
        db: AsyncSession,
    ) -> ArenaSessionResponse:
        session = (
            await db.execute(
                select(ArenaSessionModel).where(
                    ArenaSessionModel.id == session_id,
                    ArenaSessionModel.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if not session:
            raise NotFoundError(f"Arena session '{session_id}' not found")
        await cls.sync_session(session, db)
        return cls._serialize_session(session)

    @classmethod
    async def get_candidate_sample_audio_bytes(
        cls,
        session_id: str,
        candidate_id: str,
        line_id: str,
        user_id: str,
        db: AsyncSession,
    ) -> tuple[bytes, str]:
        session = (
            await db.execute(
                select(ArenaSessionModel).where(
                    ArenaSessionModel.id == session_id,
                    ArenaSessionModel.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if not session:
            raise NotFoundError(f"Arena session '{session_id}' not found")

        cand = next((c for c in (session.candidates or []) if c.id == candidate_id), None)
        if not cand:
            raise NotFoundError(f"Arena candidate '{candidate_id}' not found")

        sample = next((s for s in (cand.samples_json or []) if s.get("line_id") == line_id), None)
        if not sample or not sample.get("storage_key"):
            raise NotFoundError(f"Audio sample for line '{line_id}' is not ready yet")

        key = str(sample["storage_key"])
        if key.startswith("dev_arena/"):
            local_file = DEV_ARENA_DIR / f"{session_id}_{candidate_id}_{line_id}.wav"
            if local_file.is_file():
                return local_file.read_bytes(), "audio/wav"
            # Regenerate deterministically if /tmp was cleaned
            line_obj = next(
                (ln for ln in (session.lines_json or []) if ln.get("id") == line_id), None
            )
            wav = _synthesize_dev_offline_wav(
                f"{candidate_id}:{(line_obj or {}).get('text', line_id)}", 260.0
            )
            return wav, "audio/wav"

        s3 = get_s3_client()
        if s3:
            obj = await asyncio.to_thread(s3.get_object, Bucket=settings.R2_BUCKET, Key=key)
            data = await asyncio.to_thread(obj["Body"].read)
            if data:
                return data, "audio/wav"

        raise NotFoundError("Arena sample audio bytes could not be retrieved from storage")

    @classmethod
    async def cast_vote(
        cls,
        session_id: str,
        user_id: str,
        payload: ArenaVoteCreateSchema,
        db: AsyncSession,
    ) -> ArenaSessionResponse:
        session = (
            await db.execute(
                select(ArenaSessionModel).where(
                    ArenaSessionModel.id == session_id,
                    ArenaSessionModel.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if not session:
            raise NotFoundError(f"Arena session '{session_id}' not found")

        cand_ids = {c.id for c in (session.candidates or [])}
        loser_id: str | None = None
        if payload.winner_candidate_id is not None:
            if payload.winner_candidate_id not in cand_ids:
                raise ValidationError("Invalid winner_candidate_id for this Arena session")
            others = [cid for cid in cand_ids if cid != payload.winner_candidate_id]
            loser_id = others[0] if len(others) == 1 else None

        vote = ArenaVoteModel(
            id=str(uuid.uuid4()),
            session_id=session.id,
            user_id=user_id,
            winner_candidate_id=payload.winner_candidate_id,
            loser_candidate_id=loser_id,
            criterion=payload.criterion,
            notes=payload.notes,
        )
        db.add(vote)

        if payload.criterion == "overall":
            session.winner_candidate_id = payload.winner_candidate_id
        if payload.reveal_after_vote:
            session.revealed = True

        await db.commit()
        await db.refresh(session)
        return cls._serialize_session(session)

    @classmethod
    async def reveal_session(
        cls,
        session_id: str,
        user_id: str,
        db: AsyncSession,
    ) -> ArenaSessionResponse:
        session = (
            await db.execute(
                select(ArenaSessionModel).where(
                    ArenaSessionModel.id == session_id,
                    ArenaSessionModel.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if not session:
            raise NotFoundError(f"Arena session '{session_id}' not found")
        session.revealed = True
        await db.commit()
        await db.refresh(session)
        return cls._serialize_session(session)

    @classmethod
    async def get_leaderboard(
        cls,
        user_id: str,
        db: AsyncSession,
    ) -> ArenaLeaderboardResponse:
        sessions = (
            (
                await db.execute(
                    select(ArenaSessionModel).where(ArenaSessionModel.user_id == user_id)
                )
            )
            .scalars()
            .all()
        )

        stats: dict[str, dict[str, Any]] = {}

        def _ensure(model_id: str) -> dict[str, Any]:
            if model_id not in stats:
                spec = TTS_MODELS_CATALOG.get(model_id)
                stats[model_id] = {
                    "tts_model": model_id,
                    "model_name": spec.name if spec else model_id,
                    "wins": 0,
                    "losses": 0,
                    "ties": 0,
                    "rtfs": [],
                    "auditions_completed": 0,
                }
            return stats[model_id]

        total_votes = 0
        for s in sessions:
            cand_by_id = {c.id: c for c in (s.candidates or [])}
            for c in s.candidates or []:
                st = _ensure(c.tts_model)
                if c.status == "ready":
                    st["auditions_completed"] += 1
                    if c.rtf is not None and c.rtf > 0:
                        st["rtfs"].append(float(c.rtf))

            for v in s.votes or []:
                total_votes += 1
                if v.winner_candidate_id is None:
                    for c in s.candidates or []:
                        _ensure(c.tts_model)["ties"] += 1
                else:
                    win_c = cand_by_id.get(v.winner_candidate_id)
                    if win_c:
                        _ensure(win_c.tts_model)["wins"] += 1
                    for cid, c in cand_by_id.items():
                        if cid != v.winner_candidate_id:
                            _ensure(c.tts_model)["losses"] += 1

        entries: list[ArenaLeaderboardEntrySchema] = []
        for st in stats.values():
            tv = st["wins"] + st["losses"] + st["ties"]
            win_rate = round((st["wins"] + 0.5 * st["ties"]) / tv, 4) if tv > 0 else 0.0
            avg_rtf = round(sum(st["rtfs"]) / len(st["rtfs"]), 3) if st["rtfs"] else None
            entries.append(
                ArenaLeaderboardEntrySchema(
                    tts_model=st["tts_model"],
                    model_name=st["model_name"],
                    wins=st["wins"],
                    losses=st["losses"],
                    ties=st["ties"],
                    total_votes=tv,
                    win_rate=win_rate,
                    avg_rtf=avg_rtf,
                    auditions_completed=st["auditions_completed"],
                )
            )

        entries.sort(key=lambda e: (e.win_rate, e.wins, e.auditions_completed), reverse=True)
        return ArenaLeaderboardResponse(
            entries=entries,
            total_sessions=len(sessions),
            total_votes=total_votes,
        )
