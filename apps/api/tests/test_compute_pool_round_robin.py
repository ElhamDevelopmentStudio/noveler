import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from app.core.security import encrypt_secret
from app.db import session as db_session
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.colab_account import ColabAccountModel
from app.models.kaggle_account import KaggleAccountModel
from app.models.project import ProjectModel
from app.models.user import UserModel
from app.services.compute_pool import (
    MAX_CHAPTERS_PER_LANE,
    ActiveLaneTrack,
    BatchCoordinatorState,
    build_unified_lanes,
    distribute_chapters_round_robin,
    is_quota_exhaustion_error,
    run_batch_coordinator,
)
from sqlalchemy import select


def _fake_kaggle(idx: int) -> SimpleNamespace:
    return SimpleNamespace(id=f"k-{idx}", username=f"kaggle_{idx}", priority=idx)


def _fake_colab(idx: int) -> SimpleNamespace:
    return SimpleNamespace(id=f"c-{idx}", label=f"colab_{idx}", priority=idx)


def test_unified_round_robin_10_chapters_across_8_lanes():
    """Verify exact 10-chapter mapping across 2 Kaggle + 2 Colab accounts (2 lanes each = 8 lanes)."""
    k_accs = [_fake_kaggle(1), _fake_kaggle(2)]
    c_accs = [_fake_colab(1), _fake_colab(2)]
    lanes = build_unified_lanes(k_accs, c_accs)

    assert len(lanes) == 8
    assert [(lane.provider, lane.label, lane.slot_in_account + 1) for lane in lanes] == [
        ("kaggle", "kaggle_1", 1),
        ("kaggle", "kaggle_1", 2),
        ("kaggle", "kaggle_2", 1),
        ("kaggle", "kaggle_2", 2),
        ("colab", "colab_1", 1),
        ("colab", "colab_1", 2),
        ("colab", "colab_2", 1),
        ("colab", "colab_2", 2),
    ]

    chapters = [SimpleNamespace(id=f"ch-{i}", chapter_number=i) for i in range(1, 11)]
    assignments, overflow = distribute_chapters_round_robin(chapters, lanes)

    assert overflow == []
    assert len(assignments) == 8

    # Check exact chapter -> (provider, account, lane_in_account) mapping
    chapter_to_lane = {}
    for a in assignments:
        for ch in a.chapters:
            chapter_to_lane[ch.chapter_number] = (
                a.lane.provider,
                a.lane.label,
                a.lane.slot_in_account + 1,
            )

    assert chapter_to_lane == {
        1: ("kaggle", "kaggle_1", 1),
        2: ("kaggle", "kaggle_1", 2),
        3: ("kaggle", "kaggle_2", 1),
        4: ("kaggle", "kaggle_2", 2),
        5: ("colab", "colab_1", 1),
        6: ("colab", "colab_1", 2),
        7: ("colab", "colab_2", 1),
        8: ("colab", "colab_2", 2),
        9: ("kaggle", "kaggle_1", 1),
        10: ("kaggle", "kaggle_1", 2),
    }


def test_unified_round_robin_100_chapters_strict_max_10_per_lane():
    """Verify 100 chapters interleave (1, 9, 17, ...) and respect explicit max_chapters_per_lane=10."""
    lanes = build_unified_lanes(
        [_fake_kaggle(1), _fake_kaggle(2)], [_fake_colab(1), _fake_colab(2)]
    )
    chapters = [SimpleNamespace(id=f"ch-{i}", chapter_number=i) for i in range(1, 101)]

    assert MAX_CHAPTERS_PER_LANE == 30
    assignments, overflow = distribute_chapters_round_robin(
        chapters, lanes, max_chapters_per_lane=10
    )

    assert len(assignments) == 8
    # Strict cap: NO lane ever receives more than 10 chapters
    for a in assignments:
        assert len(a.chapters) == 10

    # Interleaved check: Lane 0 gets 1, 9, 17, 25, 33, 41, 49, 57, 65, 73
    assert [c.chapter_number for c in assignments[0].chapters] == [
        1,
        9,
        17,
        25,
        33,
        41,
        49,
        57,
        65,
        73,
    ]
    # Lane 1 gets 2, 10, 18, 26, 34, 42, 50, 58, 66, 74
    assert [c.chapter_number for c in assignments[1].chapters] == [
        2,
        10,
        18,
        26,
        34,
        42,
        50,
        58,
        66,
        74,
    ]

    # Overflow holds chapters 81..100 (20 chapters) for Wave 2
    assert [c.chapter_number for c in overflow] == list(range(81, 101))


def test_quota_error_detection():
    assert is_quota_exhaustion_error("Kaggle GPU quota exhausted (30h/30h)")
    assert is_quota_exhaustion_error("Colab compute units insufficient (402)")
    assert is_quota_exhaustion_error("HTTP 429 rate limit exceeded")
    assert not is_quota_exhaustion_error("SyntaxError: invalid syntax")


@pytest.mark.asyncio
async def test_mid_job_failover_priority_and_complete_exhaustion():
    """
    Verify:
      1. When Kaggle 1 exhausts quota mid-lane (Ch 1 complete, Ch 2 & Ch 3 unfinished),
         Ch 1 is preserved and Ch 2 & Ch 3 automatically failover in priority order:
         Kaggle 1 -> Kaggle 2 -> Colab 1 -> Colab 2.
      2. When all 4 accounts exhaust quota while chapters remain, completed work is preserved
         and the coordinator halts with `quota_exhausted=True` and exact `remaining_chapters`.
    """
    factory = db_session.get_session_factory()
    sample_colab_creds = json.dumps(
        {
            "refresh_token": "1//test-token",
            "client_id": "test-client",
            "client_secret": "test-secret",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )

    async with factory() as db:
        user = (await db.execute(select(UserModel).limit(1))).scalar_one()
        proj_id = str(uuid.uuid4())
        project = ProjectModel(id=proj_id, user_id=user.id, title="Failover Test Book")
        db.add(project)

        # Create 2 Kaggle + 2 Colab accounts
        k1 = KaggleAccountModel(
            id=str(uuid.uuid4()),
            user_id=user.id,
            username=f"k1_{proj_id[:6]}",
            encrypted_key=encrypt_secret("KGAT_real_key_1"),
            priority=1,
            is_active=True,
            status="in_use",
        )
        k2 = KaggleAccountModel(
            id=str(uuid.uuid4()),
            user_id=user.id,
            username=f"k2_{proj_id[:6]}",
            encrypted_key=encrypt_secret("KGAT_real_key_2"),
            priority=2,
            is_active=True,
            status="available",
        )
        c1 = ColabAccountModel(
            id=str(uuid.uuid4()),
            user_id=user.id,
            label=f"c1_{proj_id[:6]}",
            encrypted_credentials=encrypt_secret(sample_colab_creds),
            default_gpu="T4",
            priority=1,
            is_active=True,
            status="available",
            compute_units_balance=50.0,
        )
        c2 = ColabAccountModel(
            id=str(uuid.uuid4()),
            user_id=user.id,
            label=f"c2_{proj_id[:6]}",
            encrypted_credentials=encrypt_secret(sample_colab_creds),
            default_gpu="T4",
            priority=2,
            is_active=True,
            status="available",
            compute_units_balance=50.0,
        )
        db.add_all([k1, k2, c1, c2])

        # 3 chapters assigned initially to Kaggle 1 Lane 1:
        # Ch 1 already completed; Ch 2 & Ch 3 failed due to Kaggle 1 weekly quota exhaustion
        job_k1 = str(uuid.uuid4())
        ch1 = ChapterModel(
            id=str(uuid.uuid4()),
            project_id=proj_id,
            chapter_number=1,
            title="Ch 1",
            status="complete",
            audio_job_status="complete",
            audio_job_id=job_k1,
            audio_account_used=k1.username,
        )
        ch2 = ChapterModel(
            id=str(uuid.uuid4()),
            project_id=proj_id,
            chapter_number=2,
            title="Ch 2",
            status="in_production",
            audio_job_status="failed",
            audio_job_error="Kaggle GPU quota exhausted (30h/30h weekly limit reached)",
            audio_job_id=job_k1,
            audio_account_used=k1.username,
        )
        ch3 = ChapterModel(
            id=str(uuid.uuid4()),
            project_id=proj_id,
            chapter_number=3,
            title="Ch 3",
            status="in_production",
            audio_job_status="failed",
            audio_job_error="Kaggle GPU quota exhausted (30h/30h weekly limit reached)",
            audio_job_id=job_k1,
            audio_account_used=k1.username,
        )
        db.add_all([ch1, ch2, ch3])
        for ch in (ch1, ch2, ch3):
            db.add(
                ScriptSegmentModel(
                    id=str(uuid.uuid4()),
                    chapter_id=ch.id,
                    order_index=0,
                    text="Hello world.",
                    audio_status="complete" if ch is ch1 else "queued",
                )
            )
        await db.commit()

    # Record dispatch attempts in order: expect k2 -> c1 -> c2 (each hitting quota on dispatch)
    dispatched_order: list[tuple[str, str]] = []

    async def fake_dispatch_single_lane(**kwargs):
        lane = kwargs["lane"]
        dispatched_order.append((lane.provider, lane.label))
        raise RuntimeError(f"{lane.provider} quota exhausted on {lane.label}")

    async def fake_probe(user_id, db, allow_dev_offline=False, exclude_keys=None):
        excluded = exclude_keys or set()
        k_avail = [
            acc
            for acc in (
                await db.execute(
                    select(KaggleAccountModel)
                    .where(KaggleAccountModel.id.in_([k1.id, k2.id]))
                    .order_by(KaggleAccountModel.priority.asc())
                )
            )
            .scalars()
            .all()
            if ("kaggle", acc.id) not in excluded and acc.status != "exhausted"
        ]
        c_avail = [
            acc
            for acc in (
                await db.execute(
                    select(ColabAccountModel)
                    .where(ColabAccountModel.id.in_([c1.id, c2.id]))
                    .order_by(ColabAccountModel.priority.asc())
                )
            )
            .scalars()
            .all()
            if ("colab", acc.id) not in excluded and acc.status != "exhausted"
        ]
        return k_avail, c_avail, [], 4

    lanes_initial = build_unified_lanes([k1, k2], [c1, c2])
    state = BatchCoordinatorState(
        project_id=proj_id,
        user_id=user.id,
        allow_dev_offline=False,
        preferred_tts_model=None,
        cache_to_dataset=False,
        all_target_chapter_ids=[ch1.id, ch2.id, ch3.id],
        overflow_chapter_ids=[],
        active_lanes={
            job_k1: ActiveLaneTrack(
                job_id=job_k1,
                lane=lanes_initial[0],  # Kaggle 1 Lane 1
                chapter_ids=[ch1.id, ch2.id, ch3.id],
            )
        },
    )

    with (
        patch("app.services.compute_pool.probe_available_compute_accounts", side_effect=fake_probe),
        patch(
            "app.services.compute_pool.dispatch_single_lane", side_effect=fake_dispatch_single_lane
        ),
    ):
        await run_batch_coordinator(state, poll_interval=0.01)

    # 1. Verify exact failover priority order: Kaggle 2 -> Colab 1 -> Colab 2
    assert dispatched_order == [
        ("kaggle", k2.username),
        ("colab", c1.label),
        ("colab", c2.label),
    ]

    # 2. Verify complete exhaustion state & remaining chapter count
    assert state.quota_exhausted is True
    assert state.remaining_chapters == 2
    assert state.error_message is not None
    assert "All Kaggle and Colab quotas are exhausted" in state.error_message
    assert "2 chapter(s) remain unfinished" in state.error_message
    assert "1 completed and preserved" in state.error_message

    # 3. Verify DB preserved Ch 1 as complete and marked Ch 2 & Ch 3 with the exhaustion error
    async with factory() as db:
        db_ch1 = await db.get(ChapterModel, ch1.id)
        db_ch2 = await db.get(ChapterModel, ch2.id)
        db_ch3 = await db.get(ChapterModel, ch3.id)
        assert db_ch1.audio_job_status == "complete"
        assert db_ch2.audio_job_status == "failed"
        assert "All Kaggle and Colab quotas are exhausted" in (db_ch2.audio_job_error or "")
        assert db_ch3.audio_job_status == "failed"
        assert "2 chapter(s) remain unfinished" in (db_ch3.audio_job_error or "")

        # Verify all 4 accounts are marked exhausted
        for model_cls, acc_id in [
            (KaggleAccountModel, k1.id),
            (KaggleAccountModel, k2.id),
            (ColabAccountModel, c1.id),
            (ColabAccountModel, c2.id),
        ]:
            acc = await db.get(model_cls, acc_id)
            assert acc.status == "exhausted"


@pytest.mark.asyncio
async def test_kaggle_queue_preserves_fifo_and_recycles_on_terminal_status():
    """
    Verify a Kaggle lane in 'queued' is NEVER deleted/re-pushed (avoiding zombie Active Events),
    and immediately recycles & fails over once Kaggle reports a terminal status like 'cancelled'.
    """
    from datetime import UTC, datetime, timedelta

    factory = db_session.get_session_factory()
    async with factory() as db:
        user = (await db.execute(select(UserModel).limit(1))).scalar_one()
        proj_id = str(uuid.uuid4())
        project = ProjectModel(id=proj_id, user_id=user.id, title="Queue Watchdog Book")
        db.add(project)

        k1 = KaggleAccountModel(
            id=str(uuid.uuid4()),
            user_id=user.id,
            username=f"kq_{proj_id[:6]}",
            encrypted_key=encrypt_secret("KGAT_real_key_queue"),
            priority=1,
            is_active=True,
            status="in_use",
        )
        db.add(k1)

        old_job_id = str(uuid.uuid4())
        ch1 = ChapterModel(
            id=str(uuid.uuid4()),
            project_id=proj_id,
            chapter_number=1,
            title="Queued Ch 1",
            status="in_production",
            audio_job_status="generating",
            audio_job_id=old_job_id,
            audio_account_used=k1.username,
        )
        db.add(ch1)
        db.add(
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=0,
                text="Waiting in Kaggle queue.",
                audio_status="queued",
            )
        )
        await db.commit()

    lanes = build_unified_lanes([k1], [])
    state = BatchCoordinatorState(
        project_id=proj_id,
        user_id=user.id,
        allow_dev_offline=False,
        preferred_tts_model=None,
        cache_to_dataset=False,
        all_target_chapter_ids=[ch1.id],
        overflow_chapter_ids=[],
        active_lanes={
            old_job_id: ActiveLaneTrack(
                job_id=old_job_id,
                lane=lanes[0],
                chapter_ids=[ch1.id],
                kernel_ref=f"{k1.username}/noveler-session-{old_job_id[:8]}",
                dispatched_at=datetime.now(UTC) - timedelta(minutes=25),
                last_progress_at=datetime.now(UTC) - timedelta(minutes=25),
                repush_count=0,
            )
        },
    )

    # First poll returns "queued" (must NOT cancel or re-push); second poll returns "cancelled" (must failover)
    status_calls = 0

    async def fake_status(acc, ref):
        nonlocal status_calls
        status_calls += 1
        return "queued" if status_calls == 1 else "cancelled"

    dispatched_calls: list[dict] = []

    async def fake_dispatch(**kwargs):
        new_jid = kwargs["job_id"]
        dispatched_calls.append({"job_id": new_jid, "lane": kwargs["lane"].label})
        async with factory() as db2:
            c = await db2.get(ChapterModel, ch1.id)
            c.audio_job_status = "complete"
            await db2.commit()
        return {
            "job_id": new_jid,
            "provider": "kaggle",
            "colab_endpoint": None,
            "kernel_ref": f"{k1.username}/noveler-session-{new_jid[:8]}",
        }

    async def fake_probe(user_id, db, allow_dev_offline=False, exclude_keys=None):
        acc = await db.get(KaggleAccountModel, k1.id)
        return [acc], [], [], 1

    cancel_mock = AsyncMock(return_value=True)
    cancel_kernel_mock = AsyncMock(return_value=True)
    with (
        patch("app.services.compute_pool.check_kaggle_kernel_status", AsyncMock(return_value="queued")),
        patch("app.services.kaggle_worker.KaggleWorkerService.cancel_job", cancel_mock),
        patch("app.services.compute_pool.cancel_kaggle_kernel", cancel_kernel_mock),
        patch("app.services.compute_pool.dispatch_single_lane", side_effect=fake_dispatch),
    ):
        await run_batch_coordinator(state, poll_interval=0.01)

    # Queued >= 20 minutes -> must cancel both R2 job and Kaggle kernel, then re-push with fresh job_id
    cancel_mock.assert_awaited_once_with(old_job_id)
    cancel_kernel_mock.assert_awaited_once()
    assert len(dispatched_calls) == 1
    assert dispatched_calls[0]["job_id"] != old_job_id

    async with factory() as db:
        db_ch = await db.get(ChapterModel, ch1.id)
        assert db_ch.audio_job_id == dispatched_calls[0]["job_id"]
        assert db_ch.audio_job_status == "complete"


def test_colab_412_error_is_not_classified_as_quota_exhaustion():
    from app.services.compute_pool import is_quota_exhaustion_error

    msg = (
        "Google Colab account 'Stephen' temporarily could not allocate a T4 GPU "
        "(HTTP 412: active runtime slot busy or transient capacity limit). "
        "Close open Colab tabs, switch Colab accounts, or retry shortly."
    )
    assert is_quota_exhaustion_error(msg) is False


@pytest.mark.asyncio
async def test_colab_fast_dead_vm_watchdog_recycles_after_4m_r2_silence():
    """A Colab lane that uploaded segments and then went silent on R2 for >= 4m must recycle immediately."""
    import json
    from datetime import UTC, datetime, timedelta

    from app.db.session import get_session_factory, init_db

    await init_db()
    factory = get_session_factory()
    async with factory() as db:
        u = UserModel(
            id=str(uuid.uuid4()),
            name="DeadVM User",
            email=f"deadvm-{uuid.uuid4().hex[:6]}@test.dev",
            password_hash="x",
            handle=f"dv{uuid.uuid4().hex[:6]}",
        )
        db.add(u)
        c1 = ColabAccountModel(
            id=str(uuid.uuid4()),
            user_id=u.id,
            label="Stephen",
            encrypted_credentials=encrypt_secret(json.dumps({"refresh_token": "tok"})),
            priority=0,
            is_active=True,
            status="in_use",
            default_gpu="T4",
        )
        proj = ProjectModel(id=str(uuid.uuid4()), user_id=u.id, title="DeadVM Novel")
        db.add_all([c1, proj])
        old_job_id = str(uuid.uuid4())
        ch1 = ChapterModel(
            id=str(uuid.uuid4()),
            project_id=proj.id,
            chapter_number=1,
            title="Ch 1",
            status="in_production",
            audio_job_id=old_job_id,
            audio_job_status="generating",
            audio_account_used="Stephen",
        )
        db.add(ch1)
        db.add(
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=0,
                text="Some text",
                audio_status="queued",
            )
        )
        await db.commit()

    lanes = build_unified_lanes([], [c1], max_colab_lanes_per_account=1)
    # Dispatched 8 min ago (well under 18-min stall limit), but last R2 upload was 5 min ago (>= 4m silence)
    state = BatchCoordinatorState(
        project_id=proj.id,
        user_id=u.id,
        allow_dev_offline=False,
        preferred_tts_model="qwen3-tts",
        cache_to_dataset=False,
        all_target_chapter_ids=[ch1.id],
        overflow_chapter_ids=[],
        active_lanes={
            old_job_id: ActiveLaneTrack(
                job_id=old_job_id,
                lane=lanes[0],
                chapter_ids=[ch1.id],
                colab_endpoint="m-s-deadvm123",
                dispatched_at=datetime.now(UTC) - timedelta(minutes=8),
                last_progress_at=datetime.now(UTC) - timedelta(minutes=5),
            )
        },
    )

    dispatched: list[str] = []

    async def fake_dispatch(**kwargs):
        new_jid = kwargs["job_id"]
        dispatched.append(new_jid)
        async with factory() as db2:
            c = await db2.get(ChapterModel, ch1.id)
            c.audio_job_status = "complete"
            await db2.commit()
        return {"job_id": new_jid, "provider": "colab", "colab_endpoint": "m-s-fresh456", "kernel_ref": None}

    async def fake_probe(user_id, db, allow_dev_offline=False, exclude_keys=None):
        acc = await db.get(ColabAccountModel, c1.id)
        return [], [acc], [], 1

    cancel_mock = AsyncMock(return_value=True)
    unassign_mock = AsyncMock(return_value=True)
    stale_r2_ts = datetime.now(UTC) - timedelta(minutes=5)
    with (
        patch("app.services.kaggle_worker.KaggleWorkerService.get_job_last_activity_utc", AsyncMock(return_value=(stale_r2_ts, 42))),
        patch("app.services.kaggle_worker.KaggleWorkerService.cancel_job", cancel_mock),
        patch("app.services.compute_pool.ColabWorkerService.unassign_runtime", unassign_mock),
        patch("app.services.compute_pool.probe_available_compute_accounts", side_effect=fake_probe),
        patch("app.services.compute_pool.dispatch_single_lane", side_effect=fake_dispatch),
    ):
        await run_batch_coordinator(state, poll_interval=0.01)

    cancel_mock.assert_awaited_once_with(old_job_id)
    unassign_mock.assert_awaited()
    assert len(dispatched) == 1
    assert dispatched[0] != old_job_id
