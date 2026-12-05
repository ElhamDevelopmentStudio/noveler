"""Qwen3-ASR 1.7B (Qwen/Qwen3-ASR-1.7B) noise-robust multilingual ASR adapter."""

from __future__ import annotations

from app.services.stt_models.base import SttAdapter, SttModelInfo, render_t4_stt_colab_script


class Qwen3AsrSttAdapter(SttAdapter):
    info = SttModelInfo(
        id="qwen3-asr-1.7b",
        name="Qwen3-ASR 1.7B",
        hf_repo="Qwen/Qwen3-ASR-1.7B",
        tagline="30 langs + 22 dialects · Noise & accent robust",
        vram_gb="~5 GB",
        languages="30 langs + dialects",
        supports_diarization=False,
        supports_word_timestamps=False,
        requires_hf_token=False,
        license="Apache 2.0",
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
import soundfile as sf
from qwen_asr import Qwen3ASRModel

model = Qwen3ASRModel.from_pretrained(
    MODEL_ID,
    dtype=dtype,
    device_map="cuda:0" if torch.cuda.is_available() else "cpu",
)
audio_arr, sr = sf.read(wav_path, dtype="float32")
chunk_sec = 28.0
chunk_len = int(chunk_sec * sr)
detected_language = CFG.get("language") or "en"

for offset in range(0, len(audio_arr), chunk_len):
    chunk = audio_arr[offset : offset + chunk_len]
    if len(chunk) < int(0.25 * sr):
        continue
    c_path = f"/tmp/{JOB_ID}_chunk_{offset}.wav"
    sf.write(c_path, chunk, sr, subtype="PCM_16")
    res = model.transcribe(audio=c_path, language=CFG.get("language") or None)
    item = res[0] if isinstance(res, list) and res else res
    txt = getattr(item, "text", str(item)).strip()
    if getattr(item, "language", None):
        detected_language = str(item.language)
    if txt:
        segments.append({
            "speaker": "SPEAKER_00",
            "start": round(offset / float(sr), 2),
            "end": round(min(len(audio_arr), offset + len(chunk)) / float(sr), 2),
            "text": txt,
            "words": [],
        })
"""
        return render_t4_stt_colab_script(
            job_id=job_id,
            model_info=self.info,
            source_storage_key=source_storage_key,
            language=language,
            diarize=diarize,
            word_timestamps=word_timestamps,
            pip_packages=["qwen-asr", "transformers>=4.46.0", "accelerate", "soundfile", "boto3"],
            transcribe_code=code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
            hf_token=hf_token,
        )
