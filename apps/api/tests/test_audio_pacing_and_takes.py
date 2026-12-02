"""Tests for Phase 1: Smart Pauses, Pacing Multiplier & Immutable Take Provenance."""

from app.core.audio_pacing import (
    DEFAULT_AUDIO_PACING,
    normalize_audio_pacing,
    resolve_pause_after_ms,
)
from app.core.config import settings
from app.services.kaggle_worker import build_segment_take_cache_hash
from fastapi.testclient import TestClient


def _get_auth_headers(client: TestClient) -> dict[str, str]:
    login_resp = client.post(
        f"{settings.API_V1_STR}/auth/login",
        json={
            "email": settings.FIRST_USER_EMAIL,
            "password": settings.FIRST_USER_PASSWORD,
        },
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_resolve_pause_balanced_defaults():
    """Verify balanced boundary defaults across all transition types."""
    title_seg = {"is_chapter_title": True, "speaker": "Narrator"}
    narr_1 = {"speaker": "Narrator", "continuation_type": "none"}
    narr_2 = {"speaker": "Narrator", "continuation_type": "none"}
    char_a = {"speaker": "Elena", "continuation_type": "starts_phrase"}
    char_a_end = {"speaker": "Elena", "continuation_type": "completes_phrase"}
    char_b = {"speaker": "Marcus", "continuation_type": "none"}
    scene_brk = {"speaker": "Narrator", "is_scene_break": True}

    assert resolve_pause_after_ms(title_seg, narr_1, DEFAULT_AUDIO_PACING) == 900
    assert resolve_pause_after_ms(narr_1, narr_2, DEFAULT_AUDIO_PACING) == 240
    assert resolve_pause_after_ms(narr_2, char_a, DEFAULT_AUDIO_PACING) == 440
    assert resolve_pause_after_ms(char_a, char_a_end, DEFAULT_AUDIO_PACING) == 140
    assert resolve_pause_after_ms(char_a_end, char_b, DEFAULT_AUDIO_PACING) == 440
    assert resolve_pause_after_ms(scene_brk, narr_1, DEFAULT_AUDIO_PACING) == 750
    # Final segment in chapter returns 0 (relies on ACX lead-out silence)
    assert resolve_pause_after_ms(char_b, None, DEFAULT_AUDIO_PACING) == 0


def test_explicit_zero_ms_and_multiplier_isolation():
    """Explicit 0ms must be preserved verbatim and never scaled by pacing_multiplier."""
    cfg = normalize_audio_pacing({"pacing_multiplier": 1.5, "speaker_change_ms": 400})
    seg_zero = {"speaker": "Elena", "pause_after_ms": 0}
    seg_explicit = {"speaker": "Elena", "pause_after_ms": 1200}
    seg_default = {"speaker": "Elena", "pause_after_ms": None}
    nxt = {"speaker": "Marcus"}

    assert resolve_pause_after_ms(seg_zero, nxt, cfg) == 0
    assert resolve_pause_after_ms(seg_explicit, nxt, cfg) == 1200
    # Default speaker change IS scaled by 1.5x -> 600ms
    assert resolve_pause_after_ms(seg_default, nxt, cfg) == 600


def test_take_cache_hash_changes_with_seed():
    """Different explicit seeds must produce distinct take cache hashes."""
    common = dict(
        text="Tell me the truth.",
        tts_model="qwen3-tts",
        voice_id="v1",
        voice_ref_version="k1|t1",
        speaker_gender="female",
        emotion="tense",
        emotion_profile=None,
        voice_filter_id=None,
        sfx_cues=[],
    )
    h_none = build_segment_take_cache_hash(**common, seed=None)
    h_1 = build_segment_take_cache_hash(**common, seed=12345)
    h_2 = build_segment_take_cache_hash(**common, seed=12346)
    assert h_1 != h_2
    assert h_1 != h_none


def test_project_pacing_settings_and_immutable_takes_flow(client: TestClient):
    """End-to-end test: project pacing settings, segment 0ms override, and immutable takes."""
    auth_headers = _get_auth_headers(client)

    # 1. Create project
    p_resp = client.post(
        "/api/v1/projects",
        json={"title": "Pacing & Takes Novel", "author": "Tester"},
        headers=auth_headers,
    )
    assert p_resp.status_code == 201
    project_id = p_resp.json()["data"]["id"]

    # 2. Update audio_pacing in project settings
    s_resp = client.patch(
        f"/api/v1/projects/{project_id}/settings",
        json={
            "audio_pacing": {
                "same_speaker_ms": 200,
                "speaker_change_ms": 480,
                "pacing_multiplier": 1.15,
            }
        },
        headers=auth_headers,
    )
    assert s_resp.status_code == 200
    pacing = s_resp.json()["data"]["settings"]["audio_pacing"]
    assert pacing["same_speaker_ms"] == 200
    assert pacing["speaker_change_ms"] == 480
    assert pacing["pacing_multiplier"] == 1.15
    assert pacing["continuation_ms"] == 140  # default preserved

    # 3. Create chapter and save text to create segments
    c_resp = client.post(
        f"/api/v1/projects/{project_id}/chapters",
        json={"title": "Chapter 1"},
        headers=auth_headers,
    )
    assert c_resp.status_code == 201
    chapter_id = c_resp.json()["data"]["id"]

    t_resp = client.post(
        f"/api/v1/projects/{project_id}/chapters/{chapter_id}/text",
        json={"text": '"Tell me the truth," Elena said.\n\n"There is nothing to tell."'},
        headers=auth_headers,
    )
    assert t_resp.status_code == 200
    ch_detail = client.get(
        f"/api/v1/projects/{project_id}/chapters/{chapter_id}",
        headers=auth_headers,
    )
    assert ch_detail.status_code == 200
    segments = ch_detail.json()["data"]["segments"]
    assert len(segments) >= 1
    seg_id = segments[0]["id"]

    # 4. Set explicit 0ms pause override on segment, then clear back to null
    u_zero = client.patch(
        f"/api/v1/projects/{project_id}/segments/{seg_id}",
        json={"pause_after_ms": 0},
        headers=auth_headers,
    )
    assert u_zero.status_code == 200
    assert u_zero.json()["data"]["pause_after_ms"] == 0

    u_clear = client.patch(
        f"/api/v1/projects/{project_id}/segments/{seg_id}",
        json={"pause_after_ms": None},
        headers=auth_headers,
    )
    assert u_clear.status_code == 200
    assert u_clear.json()["data"]["pause_after_ms"] is None

    # 5. Regenerate Take 1 with seed 12345 and Take 2 with seed 12346
    r1 = client.post(
        f"/api/v1/projects/{project_id}/segments/{seg_id}/regenerate-audio",
        json={"seed": 12345, "allow_dev_offline": True},
        headers=auth_headers,
    )
    assert r1.status_code == 200
    d1 = r1.json()["data"]
    assert d1["take_number"] == 1
    assert d1["seed"] == 12345
    assert d1["take"]["seed"] == 12345
    assert d1["take"]["is_active"] is True
    take1_id = d1["take"]["id"]

    r2 = client.post(
        f"/api/v1/projects/{project_id}/segments/{seg_id}/regenerate-audio",
        json={"seed": 12346, "allow_dev_offline": True},
        headers=auth_headers,
    )
    assert r2.status_code == 200
    d2 = r2.json()["data"]
    assert d2["take_number"] == 2
    assert d2["seed"] == 12346
    take2_id = d2["take"]["id"]
    assert take1_id != take2_id

    # 6. List immutable takes -> Take 2 active, Take 1 preserved
    l_resp = client.get(
        f"/api/v1/projects/{project_id}/segments/{seg_id}/takes",
        headers=auth_headers,
    )
    assert l_resp.status_code == 200
    takes_data = l_resp.json()["data"]
    assert takes_data["active_take_id"] == take2_id
    assert len(takes_data["takes"]) == 2

    # 7. Switch active take back to Take 1
    a_resp = client.post(
        f"/api/v1/projects/{project_id}/segments/{seg_id}/takes/{take1_id}/activate",
        headers=auth_headers,
    )
    assert a_resp.status_code == 200
    assert a_resp.json()["data"]["id"] == take1_id
    assert a_resp.json()["data"]["is_active"] is True

    l2_resp = client.get(
        f"/api/v1/projects/{project_id}/segments/{seg_id}/takes",
        headers=auth_headers,
    )
    assert l2_resp.json()["data"]["active_take_id"] == take1_id
