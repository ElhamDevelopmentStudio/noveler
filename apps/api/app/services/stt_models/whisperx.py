"""WhisperX Large v3 + Forced Word Alignment + Pyannote Speaker Diarization adapter."""

from __future__ import annotations

from app.services.stt_models.base import SttAdapter, SttModelInfo, render_t4_stt_colab_script


class WhisperXDiarizeSttAdapter(SttAdapter):
    info = SttModelInfo(
        id="whisperx-large-v3",
        name="WhisperX Large v3",
        hf_repo="m-bain/whisperX",
        tagline="Phoneme-exact timestamps · Speaker diarization",
        vram_gb="~7 GB",
        languages="99+ languages",
        supports_diarization=True,
        supports_word_timestamps=True,
        requires_hf_token=True,
        license="BSD-4-Clause",
        is_default=False,
    )

    def build_colab_script(
        self,
        *,
        job_id: str,
        source_storage_key: str,
        language: str | None,
        diarize: bool,
        word_timestamps: bool,
        r2_endpoint: str | None,
        r2_bucket: str | None,
        r2_access_key: str | None,
        r2_secret_key: str | None,
        hf_token: str | None = None,
    ) -> str:
        code = """
import whisperx

device = "cuda" if torch.cuda.is_available() else "cpu"
compute_type = "float16" if device == "cuda" else "int8"

model = whisperx.load_model("large-v3", device, compute_type=compute_type, language=CFG.get("language") or None)
audio = whisperx.load_audio(wav_path)
result = model.transcribe(audio, batch_size=8)
detected_language = result.get("language") or CFG.get("language") or "en"

# Release whisper model before alignment & diarization to keep T4 VRAM clean
del model
if torch.cuda.is_available():
    torch.cuda.empty_cache()

if CFG.get("word_timestamps", True):
    write_receipt("running", stage="Running phoneme-level word alignment...")
    try:
        align_model, metadata = whisperx.load_align_model(language_code=detected_language, device=device)
        result = whisperx.align(
            result["segments"], align_model, metadata, audio, device, return_char_alignments=False
        )
        del align_model
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception as align_err:
        print(f"[WARN] Word alignment skipped: {align_err}")

if CFG.get("diarize", True) and HF_TOKEN:
    write_receipt("running", stage="Identifying speakers (pyannote diarization)...")
    try:
        diarize_model = whisperx.DiarizationPipeline(use_auth_token=HF_TOKEN, device=device)
        diarize_segments = diarize_model(audio)
        result = whisperx.assign_word_speakers(diarize_segments, result)
    except Exception as diar_err:
        print(f"[WARN] Speaker diarization skipped: {diar_err}")

for seg in result.get("segments") or []:
    segments.append({
        "speaker": seg.get("speaker") or "SPEAKER_00",
        "start": seg.get("start", 0.0),
        "end": seg.get("end", 0.0),
        "text": seg.get("text", ""),
        "words": seg.get("words") or [],
    })
"""
        return render_t4_stt_colab_script(
            job_id=job_id,
            model_info=self.info,
            source_storage_key=source_storage_key,
            language=language,
            diarize=diarize,
            word_timestamps=word_timestamps,
            pip_packages=["faster-whisper", "pyannote.audio", "transformers", "soundfile", "boto3"],
            no_deps_packages=["git+https://github.com/m-bain/whisperX.git"],
            transcribe_code=code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
            hf_token=hf_token,
        )
