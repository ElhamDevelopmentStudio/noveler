"""In-process C++ Audio DSP & ACX Mastering Engine (powered by spotify/pedalboard).

Provides:
- Fast, zero-subprocess voice filter presets (`robotic`, `radio`, `reverb`, `telepathic`,
  `telephone`, `megaphone`, `whisper`, `cavern`, `intercom`).
- Streaming, constant-memory ACX/Audible chapter mastering (-23..-18 dBFS RMS, <= -3.0 dBFS
  true peak) using bounded 65,536-frame chunks so multi-hour chapters use < 5 MB RAM.
- Graceful fallback detection when `pedalboard` is not installed.
"""

from __future__ import annotations

import io
import math
import tempfile
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from novelova_core.logging import setup_logger

logger = setup_logger("novelova.dsp_mastering")

STREAM_CHUNK_FRAMES = 65_536
ACX_TARGET_RMS_DBFS = -20.0  # Center of ACX -23..-18 dBFS window
ACX_PEAK_CEILING_DBFS = -3.0  # Strict ACX true-peak ceiling
MIN_ACTIVE_RMS_DBFS = -60.0  # Do not amplify near-silent files


@dataclass(frozen=True, slots=True)
class AcxMasteringReport:
    input_rms_dbfs: float
    input_peak_dbfs: float
    output_rms_dbfs: float
    output_peak_dbfs: float
    applied_gain_db: float
    acx_rms_compliant: bool
    acx_peak_compliant: bool
    acx_compliant: bool
    engine: str = "pedalboard"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _linear_to_dbfs(val: float) -> float:
    if val <= 1e-9:
        return -120.0
    return round(20.0 * math.log10(val), 2)


class PedalboardDspEngine:
    """Lazy-loaded C++ DSP engine backed by `spotify/pedalboard`."""

    @staticmethod
    def is_available() -> bool:
        try:
            import numpy  # noqa: F401
            import pedalboard  # noqa: F401

            return True
        except ImportError:
            return False

    @staticmethod
    def _build_voice_filter_board(voice_filter_id: str):
        from pedalboard import (
            Chorus,
            Compressor,
            Delay,
            Distortion,
            Gain,
            HighpassFilter,
            HighShelfFilter,
            Limiter,
            LowpassFilter,
            Pedalboard,
            Reverb,
        )

        fid = (voice_filter_id or "").lower().strip()
        if fid == "robotic":
            return Pedalboard(
                [
                    HighpassFilter(cutoff_frequency_hz=150),
                    Chorus(rate_hz=4.5, depth=0.65, centre_delay_ms=12.0, feedback=0.45, mix=0.6),
                    Delay(delay_seconds=0.018, feedback=0.45, mix=0.35),
                    Limiter(threshold_db=-2.0),
                ]
            )
        if fid in ("radio", "intercom"):
            return Pedalboard(
                [
                    HighpassFilter(cutoff_frequency_hz=450),
                    LowpassFilter(cutoff_frequency_hz=3200),
                    Distortion(drive_db=6.0),
                    Compressor(threshold_db=-18.0, ratio=4.0),
                    Gain(gain_db=1.5),
                    Limiter(threshold_db=-2.0),
                ]
            )
        if fid == "telephone":
            return Pedalboard(
                [
                    HighpassFilter(cutoff_frequency_hz=320),
                    LowpassFilter(cutoff_frequency_hz=3000),
                    Compressor(threshold_db=-16.0, ratio=3.5),
                    Limiter(threshold_db=-2.0),
                ]
            )
        if fid in ("reverb", "telepathic"):
            return Pedalboard(
                [
                    HighpassFilter(cutoff_frequency_hz=180),
                    Reverb(room_size=0.72, damping=0.45, wet_level=0.38, dry_level=0.78),
                    Delay(delay_seconds=0.09, feedback=0.25, mix=0.2),
                    Limiter(threshold_db=-2.0),
                ]
            )
        if fid == "cavern":
            return Pedalboard(
                [
                    HighpassFilter(cutoff_frequency_hz=100),
                    Reverb(room_size=0.88, damping=0.30, wet_level=0.50, dry_level=0.70),
                    Delay(delay_seconds=0.14, feedback=0.32, mix=0.25),
                    Limiter(threshold_db=-2.0),
                ]
            )
        if fid == "megaphone":
            return Pedalboard(
                [
                    HighpassFilter(cutoff_frequency_hz=550),
                    LowpassFilter(cutoff_frequency_hz=4000),
                    Distortion(drive_db=10.0),
                    Delay(delay_seconds=0.04, feedback=0.25, mix=0.2),
                    Compressor(threshold_db=-14.0, ratio=5.0),
                    Limiter(threshold_db=-2.0),
                ]
            )
        if fid == "whisper":
            return Pedalboard(
                [
                    HighpassFilter(cutoff_frequency_hz=220),
                    HighShelfFilter(cutoff_frequency_hz=3500, gain_db=4.5),
                    Compressor(threshold_db=-24.0, ratio=2.5),
                    Gain(gain_db=-1.5),
                    Limiter(threshold_db=-3.0),
                ]
            )
        return None

    @classmethod
    def apply_voice_filter_wav_bytes(
        cls,
        wav_bytes: bytes,
        voice_filter_id: str,
    ) -> bytes | None:
        """Apply a voice filter preset to PCM16 WAV bytes in-process via Pedalboard.

        Returns filtered WAV bytes, or `None` if Pedalboard is unavailable or preset is unknown.
        """
        if not cls.is_available():
            return None
        board = cls._build_voice_filter_board(voice_filter_id)
        if board is None:
            return None

        import numpy as np

        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                n_channels = wf.getnchannels()
                sampwidth = wf.getsampwidth()
                sample_rate = wf.getframerate()
                raw_frames = wf.readframes(wf.getnframes())

            if sampwidth != 2 or not raw_frames:
                return None

            pcm = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0
            if n_channels > 1:
                pcm = pcm.reshape(-1, n_channels).T
            else:
                pcm = pcm.reshape(1, -1)

            processed = board(pcm, sample_rate)
            processed = np.clip(processed, -1.0, 1.0)
            if n_channels > 1:
                out_i16 = (processed.T.reshape(-1) * 32767.0).astype(np.int16)
            else:
                out_i16 = (processed.reshape(-1) * 32767.0).astype(np.int16)

            out_buf = io.BytesIO()
            with wave.open(out_buf, "wb") as out_wf:
                out_wf.setnchannels(n_channels)
                out_wf.setsampwidth(2)
                out_wf.setframerate(sample_rate)
                out_wf.writeframes(out_i16.tobytes())
            return out_buf.getvalue()
        except Exception as exc:
            logger.warning("Pedalboard voice filter '%s' failed: %s", voice_filter_id, exc)
            return None

    @classmethod
    def _measure_wav_levels(cls, wav_path: Path) -> tuple[float, float]:
        """Measure active RMS and peak dBFS of a WAV file in streaming O(1) memory."""
        import numpy as np
        from pedalboard.io import AudioFile

        sum_sq = 0.0
        total_samples = 0
        peak = 0.0
        with AudioFile(str(wav_path)) as f:
            while f.tell() < f.frames:
                chunk = f.read(STREAM_CHUNK_FRAMES)
                if chunk.size == 0:
                    break
                abs_max = float(np.max(np.abs(chunk)))
                if abs_max > peak:
                    peak = abs_max
                sum_sq += float(np.sum(chunk.astype(np.float64) ** 2))
                total_samples += chunk.size

        rms = math.sqrt(sum_sq / max(1, total_samples))
        return _linear_to_dbfs(rms), _linear_to_dbfs(peak)

    @classmethod
    def master_wav_acx(
        cls,
        input_path: Path,
        output_path: Path,
        *,
        target_rms_dbfs: float = ACX_TARGET_RMS_DBFS,
        peak_ceiling_dbfs: float = ACX_PEAK_CEILING_DBFS,
    ) -> AcxMasteringReport:
        """Stream-master a WAV file to strict ACX/Audible specs (-23..-18 dBFS RMS, <= -3 dBFS peak).

        Runs in bounded 65,536-frame chunks (< 5 MB RAM regardless of chapter length).
        """
        if not cls.is_available():
            raise RuntimeError("pedalboard is not installed in this environment")

        import numpy as np
        from pedalboard import Compressor, Gain, HighpassFilter, Pedalboard
        from pedalboard.io import AudioFile

        in_rms_db, in_peak_db = cls._measure_wav_levels(input_path)

        # Compute makeup gain to land squarely at target_rms_dbfs (clamped safely for silent/noisy clips)
        if in_rms_db <= MIN_ACTIVE_RMS_DBFS:
            makeup_gain_db = 0.0
        else:
            makeup_gain_db = max(-18.0, min(24.0, target_rms_dbfs - in_rms_db))

        # Pass 1: High-pass + gentle multi-voice leveling compressor + transparent peak ceiling
        # (Note: we apply a transparent soft-knee ceiling instead of JUCE's auto-makeup Limiter
        # so quiet chapters aren't artificially maximized above the ACX -23..-18 dBFS RMS window.)
        pre_board = Pedalboard(
            [
                HighpassFilter(cutoff_frequency_hz=80.0),
                Compressor(threshold_db=-20.0, ratio=2.5, attack_ms=10.0, release_ms=120.0),
                Gain(gain_db=makeup_gain_db),
            ]
        )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        out_sum_sq = 0.0
        out_samples = 0
        out_peak = 0.0
        ceiling_lin = 10.0 ** (peak_ceiling_dbfs / 20.0)

        def _soft_ceiling(arr: Any) -> Any:
            # Transparent below 92% of ceiling; smooth tanh knee up to strict ceiling_lin
            knee = ceiling_lin * 0.92
            mag = np.abs(arr)
            over = mag > knee
            if np.any(over):
                span = max(1e-6, ceiling_lin - knee)
                shaped = knee + span * np.tanh((mag[over] - knee) / span)
                arr = arr.copy()
                arr[over] = np.sign(arr[over]) * shaped
            return np.clip(arr, -ceiling_lin, ceiling_lin)

        with AudioFile(str(input_path)) as infile:
            sr = infile.samplerate
            ch = infile.num_channels
            with AudioFile(str(output_path), "w", samplerate=sr, num_channels=ch) as outfile:
                while infile.tell() < infile.frames:
                    chunk = infile.read(STREAM_CHUNK_FRAMES)
                    if chunk.size == 0:
                        break
                    effected = _soft_ceiling(pre_board(chunk, sr, reset=False))
                    outfile.write(effected)

                    abs_max = float(np.max(np.abs(effected)))
                    if abs_max > out_peak:
                        out_peak = abs_max
                    out_sum_sq += float(np.sum(effected.astype(np.float64) ** 2))
                    out_samples += effected.size

        out_rms_db = _linear_to_dbfs(math.sqrt(out_sum_sq / max(1, out_samples)))
        out_peak_db = _linear_to_dbfs(out_peak)

        # If compression shifted RMS outside [-22.5, -18.5], do one exact trim pass
        if in_rms_db > MIN_ACTIVE_RMS_DBFS and not (-22.5 <= out_rms_db <= -18.5):
            trim_db = max(-24.0, min(24.0, target_rms_dbfs - out_rms_db))
            trim_board = Pedalboard([Gain(gain_db=trim_db)])
            tmp_trim = output_path.with_suffix(".trim.wav")
            out_sum_sq = 0.0
            out_samples = 0
            out_peak = 0.0
            try:
                with AudioFile(str(output_path)) as infile:
                    sr = infile.samplerate
                    ch = infile.num_channels
                    with AudioFile(str(tmp_trim), "w", samplerate=sr, num_channels=ch) as outfile:
                        while infile.tell() < infile.frames:
                            chunk = infile.read(STREAM_CHUNK_FRAMES)
                            if chunk.size == 0:
                                break
                            effected = _soft_ceiling(trim_board(chunk, sr, reset=False))
                            outfile.write(effected)
                            abs_max = float(np.max(np.abs(effected)))
                            if abs_max > out_peak:
                                out_peak = abs_max
                            out_sum_sq += float(np.sum(effected.astype(np.float64) ** 2))
                            out_samples += effected.size
                tmp_trim.replace(output_path)
                out_rms_db = _linear_to_dbfs(math.sqrt(out_sum_sq / max(1, out_samples)))
                out_peak_db = _linear_to_dbfs(out_peak)
                makeup_gain_db = round(makeup_gain_db + trim_db, 2)
            finally:
                tmp_trim.unlink(missing_ok=True)

        rms_ok = -23.0 <= out_rms_db <= -18.0
        peak_ok = out_peak_db <= peak_ceiling_dbfs + 0.05
        return AcxMasteringReport(
            input_rms_dbfs=in_rms_db,
            input_peak_dbfs=in_peak_db,
            output_rms_dbfs=out_rms_db,
            output_peak_dbfs=out_peak_db,
            applied_gain_db=round(makeup_gain_db, 2),
            acx_rms_compliant=rms_ok,
            acx_peak_compliant=peak_ok,
            acx_compliant=rms_ok and peak_ok,
        )

    @classmethod
    def master_wav_bytes_acx(
        cls,
        wav_bytes: bytes,
        *,
        target_rms_dbfs: float = ACX_TARGET_RMS_DBFS,
        peak_ceiling_dbfs: float = ACX_PEAK_CEILING_DBFS,
    ) -> tuple[bytes, AcxMasteringReport]:
        """Convenience wrapper to ACX-master WAV bytes via temporary files."""
        with tempfile.TemporaryDirectory(prefix="novelova_acx_") as td:
            in_p = Path(td) / "in.wav"
            out_p = Path(td) / "out.wav"
            in_p.write_bytes(wav_bytes)
            report = cls.master_wav_acx(
                in_p,
                out_p,
                target_rms_dbfs=target_rms_dbfs,
                peak_ceiling_dbfs=peak_ceiling_dbfs,
            )
            return out_p.read_bytes(), report
