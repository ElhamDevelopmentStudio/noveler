import ast
import io
import struct
import wave
from types import SimpleNamespace

import pytest
from app.core.harvard_sentences import HARVARD_SENTENCES, pick_harvard_sentences
from app.services.audio_effects import generate_synthesized_foley_wav
from app.services.kaggle_worker import (
    build_kaggle_worker_script,
    sanitize_text_for_indextts25,
)
from app.services.pronunciation import (
    FICTION_STARTER_PACK,
    PronunciationService,
)
from app.services.voice_design import VoiceDesignService, build_voice_design_kaggle_script


def _fake_rule(
    phrase: str,
    replacement: str,
    *,
    match_case: bool = False,
    scope: str = "project",
    is_active: bool = True,
    excluded_segment_ids: list[str] | None = None,
):
    return SimpleNamespace(
        phrase=phrase,
        replacement=replacement,
        match_case=match_case,
        scope=scope,
        is_active=is_active,
        excluded_segment_ids=excluded_segment_ids or [],
    )


def test_phase1_item1_novel_sanitizer_patterns():
    # Clock times, decades, calibers, abbreviations, World War numerals
    src = "Sgt. Miller checked his .357 at 8:00, remembering the 1940's and World War II."
    out = sanitize_text_for_indextts25(src)
    assert out == (
        "Sergeant Miller checked his three fifty seven at eight o'clock, "
        "remembering the nineteen forties and World War two."
    )

    # Decimals & LitRPG cooldowns ("30s") must NOT be broken by caliber or decade rules
    assert sanitize_text_for_indextts25("Speed dropped 0.45 with a 30s cooldown.") == (
        "Speed dropped zero point four five with a 30s cooldown."
    )
    assert sanitize_text_for_indextts25("He carried a .45 and a .308 rifle.") == (
        "He carried a forty-five and a three oh eight rifle."
    )
    assert sanitize_text_for_indextts25(
        "In the 1800's and the 80's, people dialed 9-1-1 24/7."
    ) == (
        "In the eighteen hundreds and the eighties, people dialed nine one one twenty four seven."
    )

    # Military/sci-fi acronyms & titles
    assert sanitize_text_for_indextts25("Dr. Vance vs. Capt. Reed used FTL and an EMP.") == (
        "Doctor Vance versus Captain Reed used ef tee el and an ee em pee."
    )
    assert sanitize_text_for_indextts25("The U.S.A. sent a C-130 with MREs and M1911s.") == (
        "The you ess eh sent a see one thirty with em are ees and em nineteen elevens."
    )

    # CMU protection still intact
    assert sanitize_text_for_indextts25("Sgt. <Dalki|D AO1 L K IY0> arrived at 12:00.") == (
        "Sergeant <Dalki|D AO1 L K IY0> arrived at twelve o'clock."
    )


def test_phase1_item3_inline_pronunciation_overrides():
    src = "She read{red} the letter with a tear{teer} in her eye, careful not to tear{tare} the paper."
    # Inline overrides resolve cleanly even if a conflicting global rule exists
    global_tear = _fake_rule("tear", "teer")
    synthesized = PronunciationService.apply_rules_to_text(src, [global_tear])
    assert (
        synthesized == "She red the letter with a teer in her eye, careful not to tare the paper."
    )

    # Display helper strips `{phonetic}` back to original spelling
    assert PronunciationService.strip_inline_overrides(src) == (
        "She read the letter with a tear in her eye, careful not to tear the paper."
    )

    # CMU tokens remain untouched alongside inline overrides
    cmu_src = "He read{reed} about <Seojun|S UH1 JH UW2 N>."
    assert (
        PronunciationService.apply_rules_to_text(cmu_src, [])
        == "He reed about <Seojun|S UH1 JH UW2 N>."
    )


def test_phase1_item4_deterministic_rule_ordering_and_no_clobber():
    # Shorter rule added BEFORE longer phrase rule must not clobber the longer phrase
    rules_a = [
        _fake_rule("wind", "wend"),
        _fake_rule("Lord Wind", "Lord Wined"),
    ]
    rules_b = list(reversed(rules_a))
    text = "Lord Wind felt the cold wind."
    assert (
        PronunciationService.apply_rules_to_text(text, rules_a) == "Lord Wined felt the cold wend."
    )
    assert (
        PronunciationService.apply_rules_to_text(text, rules_b) == "Lord Wined felt the cold wend."
    )

    # No cascading double-substitution: rule1 output ("red") must not be re-matched by rule2 ("red" -> "blue")
    cascade_rules = [
        _fake_rule("read", "red"),
        _fake_rule("red", "blue"),
    ]
    assert PronunciationService.apply_rules_to_text("She read the red book.", cascade_rules) == (
        "She red the blue book."
    )


def test_phase1_item6_kokoro_fixes_and_starter_pack():
    assert PronunciationService.apply_kokoro_fixes(
        "Aye, the cursed samurai amused them for eons."
    ) == ("eye, the curst samoorye amused them for eeons.")
    assert PronunciationService.apply_kokoro_fixes("It will amuse ye to prophesy.") == (
        "It will a muse yee to prophesee."
    )
    # CMU tokens protected
    assert PronunciationService.apply_kokoro_fixes("<cursed|K ER1 S T> samurai") == (
        "<cursed|K ER1 S T> samoorye"
    )
    assert len(FICTION_STARTER_PACK) >= 30


def test_phase1_item11_worker_script_valid_python_and_acx_padding():
    script = build_kaggle_worker_script(
        job_id="job-12345678",
        project_id="proj-1",
        r2_endpoint="https://r2.example.com",
        r2_bucket="novelova",
        r2_access_key="ak",
        r2_secret_key="sk",
        tts_model="indextts-2.5",
    )
    # Generated Kaggle script must parse cleanly as valid Python
    ast.parse(script)
    assert "CHAPTER_LEAD_IN_MS = 1000" in script
    assert "CHAPTER_LEAD_OUT_MS = 2000" in script
    assert "__ABBRDOT__" in script
    assert "samoorye" in script


@pytest.mark.parametrize(
    "cue_name",
    [
        "dtmf_5",
        "dtmf_star",
        "phone_ring",
        "dtmf_uk_ring",
        "phone_busy",
        "dtmf_uk_busy",
        "phone_dial",
        "dtmf_uk_dial",
        "phone_offhook",
        "phone_keypad",
    ],
)
def test_phase1_item14_procedural_telecom_sfx(cue_name: str):
    wav_bytes = generate_synthesized_foley_wav(
        cue_name, duration_ms=600, volume=0.8, sample_rate=16000
    )
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 16000
        nframes = wf.getnframes()
        assert nframes == int(16000 * 0.6)
        samples = struct.unpack(f"<{nframes}h", wf.readframes(nframes))
        # Must produce non-silent audio within safe int16 bounds
        assert max(abs(s) for s in samples) > 1000


def test_phase2_item2_harvard_sentences_and_voice_design_fallback():
    assert len(HARVARD_SENTENCES) >= 700
    s1 = pick_harvard_sentences(count=3, seed="char-123")
    s2 = pick_harvard_sentences(count=3, seed="char-123")
    s3 = pick_harvard_sentences(count=3, seed="char-999")
    assert len(s1) == 3
    assert len(set(s1)) == 3
    assert s1 == s2
    assert s1 != s3

    fake_char = SimpleNamespace(
        id="char-abc",
        name="Captain Vance",
        gender="male",
        role_description="seasoned starship captain",
        dossier={
            "voice_design_prompt": "A resonant adult man in his late thirties with a warm baritone voice.",
            "sample_lines": [
                "Legacy dossier dialogue that should be ignored in favor of Harvard sentences."
            ],
        },
    )
    prompt, lines = VoiceDesignService._build_default_prompt_and_lines(fake_char)
    assert "warm baritone" in prompt
    assert len(lines) == 3
    assert all(line in HARVARD_SENTENCES for line in lines)

    script = build_voice_design_kaggle_script(
        job_id="vd-12345678",
        project_id="proj-1",
        r2_endpoint="https://r2.example.com",
        r2_bucket="novelova",
        r2_access_key="ak",
        r2_secret_key="sk",
    )
    ast.parse(script)
    assert "The birch canoe slid on the smooth planks." in script
    assert "torch.manual_seed(int(seed))" in script


def test_phase2_items_5_7_8_schema_and_worker_scripts():
    from app.schemas.voice_design import VoiceDesignCharacterInput

    inp = VoiceDesignCharacterInput(character_id="char-1", seed=42)
    assert inp.seed == 42

    worker_script = build_kaggle_worker_script(
        job_id="job-57800000",
        project_id="proj-1",
        r2_endpoint="https://r2.example.com",
        r2_bucket="novelova",
        r2_access_key="ak",
        r2_secret_key="sk",
        tts_model="chatterbox-turbo",
    )
    ast.parse(worker_script)
    # #7 Reference reverb removal (Kanade + MioCodec for whispers)
    assert "clean_reference_voices" in worker_script
    assert "frothywater/kanade-25hz-clean" in worker_script
    assert "Aratako/MioCodec-25Hz-44.1kHz-v2" in worker_script
    # #8 Resemble Enhance --denoise_only with silence bypass
    assert "enable_neural_denoise" in worker_script
    assert "resemble_enhance.enhancer.inference" in worker_script
    assert "if rms < 1e-4:" in worker_script


def test_phase2_items_9_10_12_13_15_all_wired_and_valid():
    from app.schemas.voice_design import VoiceDesignCharacterInput
    from app.services.tagger import StageBTaggingService

    # #10 Tag guardrail: keeps <=2 tag groups (including doubled intensity) and drops excess
    overloaded = "[sigh] Wait, [laugh][laugh] don't [gasp] go [cough] yet!"
    capped = StageBTaggingService.cap_paralinguistic_tags_in_text(overloaded, max_tag_groups=2)
    assert "[sigh]" in capped
    assert "[laugh][laugh]" in capped
    assert "[gasp]" not in capped
    assert "[cough]" not in capped

    # #12 & #15 Schema fields on VoiceDesignCharacterInput
    vd_in = VoiceDesignCharacterInput(
        character_id="char-2",
        seed=777,
        accent_language="fr",
        muddle_prompt_url="https://example.com/whisper.wav",
        muddle_model="miocodec",
    )
    assert vd_in.accent_language == "fr"
    assert vd_in.muddle_model == "miocodec"

    # #12 & #15 VoiceDesign Kaggle script parses cleanly
    vd_script = build_voice_design_kaggle_script(
        job_id="vd-99999999",
        project_id="proj-1",
        r2_endpoint="https://r2.example.com",
        r2_bucket="novelova",
        r2_access_key="ak",
        r2_secret_key="sk",
    )
    ast.parse(vd_script)
    assert "pocket-tts" in vd_script
    assert "ChatterboxVC" in vd_script
    assert "muddled_storage_key" in vd_script

    # #9, #10, #13 Kaggle worker script parses cleanly
    worker_script = build_kaggle_worker_script(
        job_id="job-91012131",
        project_id="proj-1",
        r2_endpoint="https://r2.example.com",
        r2_bucket="novelova",
        r2_access_key="ak",
        r2_secret_key="sk",
        tts_model="cosyvoice-3",
    )
    ast.parse(worker_script)
    assert "slow menacing pacing" in worker_script
    assert "chatterbox_pacing_ellipsis" in worker_script
    assert "_crispvoice_master_pcm16" in worker_script
    assert "studio_44k" in worker_script
