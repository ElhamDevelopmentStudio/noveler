"""NVIDIA Parakeet TDT 0.6B v3 (nvidia/parakeet-tdt-0.6b-v3) ultra-fast ASR adapter."""

from __future__ import annotations

from app.services.stt_models.base import SttAdapter, SttModelInfo, render_t4_stt_colab_script


class ParakeetTdtSttAdapter(SttAdapter):
    info = SttModelInfo(
        id="parakeet-tdt-0.6b-v3",
        name="Parakeet TDT 0.6B v3",
        hf_repo="nvidia/parakeet-tdt-0.6b-v3",
        tagline="~80× real-time · #1 EN & EU accuracy",
        vram_gb="~3.5 GB",
        languages="25 EU + English",
        supports_diarization=False,
        supports_word_timestamps=True,
        requires_hf_token=False,
        license="CC-BY-4.0",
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
import nemo.collections.asr as nemo_asr

asr_model = nemo_asr.models.ASRModel.from_pretrained(model_name=MODEL_ID)
if torch.cuda.is_available():
    asr_model = asr_model.cuda()

outputs = asr_model.transcribe([wav_path], timestamps=True)
hyp = outputs[0]
ts = getattr(hyp, "timestamp", None) or {}
seg_ts = ts.get("segment") or []
word_ts = ts.get("word") or []
detected_language = CFG.get("language") or "en"

if seg_ts:
    for s in seg_ts:
        s_start = float(s.get("start", 0.0))
        s_end = float(s.get("end", duration_seconds))
        seg_words = [
            {
                "word": w.get("word", ""),
                "start": float(w.get("start", s_start)),
                "end": float(w.get("end", s_end)),
                "score": 1.0,
            }
            for w in word_ts
            if float(w.get("start", 0.0)) >= s_start - 0.05 and float(w.get("end", 0.0)) <= s_end + 0.05
        ]
        segments.append({
            "speaker": "SPEAKER_00",
            "start": s_start,
            "end": s_end,
            "text": s.get("segment", ""),
            "words": seg_words,
        })
else:
    text_val = getattr(hyp, "text", str(hyp))
    segments.append({
        "speaker": "SPEAKER_00",
        "start": 0.0,
        "end": duration_seconds,
        "text": text_val,
        "words": [
            {
                "word": w.get("word", ""),
                "start": float(w.get("start", 0.0)),
                "end": float(w.get("end", duration_seconds)),
                "score": 1.0,
            }
            for w in word_ts
        ],
    })
"""
        return render_t4_stt_colab_script(
            job_id=job_id,
            model_info=self.info,
            source_storage_key=source_storage_key,
            language=language,
            diarize=diarize,
            word_timestamps=word_timestamps,
            pip_packages=["nemo_toolkit[asr]", "soundfile", "boto3"],
            transcribe_code=code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
            hf_token=hf_token,
        )
