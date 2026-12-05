"""Whisper Large v3 Turbo (faster-whisper CTranslate2 float16) ASR adapter."""

from __future__ import annotations

from app.services.stt_models.base import SttAdapter, SttModelInfo, render_t4_stt_colab_script


class WhisperTurboSttAdapter(SttAdapter):
    info = SttModelInfo(
        id="whisper-large-v3-turbo",
        name="Whisper Large v3 Turbo",
        hf_repo="Systran/faster-whisper-large-v3-turbo",
        tagline="99+ languages · Fast ~3 GB · Word timestamps",
        vram_gb="~3 GB",
        languages="99+ languages",
        supports_diarization=False,
        supports_word_timestamps=True,
        requires_hf_token=False,
        license="MIT",
        is_default=True,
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
from faster_whisper import WhisperModel

model = WhisperModel(
    "large-v3-turbo",
    device="cuda" if torch.cuda.is_available() else "cpu",
    compute_type="float16" if torch.cuda.is_available() else "int8",
)
lang_arg = CFG.get("language") or None
seg_iter, info = model.transcribe(
    wav_path,
    language=lang_arg,
    beam_size=5,
    vad_filter=True,
    word_timestamps=bool(CFG.get("word_timestamps", True)),
)
detected_language = getattr(info, "language", None) or lang_arg or "en"
for seg in seg_iter:
    words_list = []
    if seg.words:
        for w in seg.words:
            words_list.append({
                "word": w.word,
                "start": w.start,
                "end": w.end,
                "score": getattr(w, "probability", 1.0),
            })
    segments.append({
        "speaker": "SPEAKER_00",
        "start": seg.start,
        "end": seg.end,
        "text": seg.text,
        "words": words_list,
    })
"""
        return render_t4_stt_colab_script(
            job_id=job_id,
            model_info=self.info,
            source_storage_key=source_storage_key,
            language=language,
            diarize=diarize,
            word_timestamps=word_timestamps,
            pip_packages=["faster-whisper", "soundfile", "boto3"],
            transcribe_code=code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
            hf_token=hf_token,
        )
