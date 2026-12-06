"""Phase 4: audio.cpp Hardware Probe, 80% VRAM Guardrail & 6-Metric Benchmark Gate.

Provides deterministic hardware capability probing (`audiocpp_cli --list-devices --json`
with graceful `nvidia-smi` / macOS Apple Silicon fallback), pinned binary checksum
verification, 80% VRAM safety classification for local GPUs (e.g. RTX 3070 Ti 8GB &
16GB Mac), and the 6-metric Go/No-Go decision matrix against Python `qwen3_batching.py`.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

# Pinned release metadata — never auto-fetch `latest`
AUDIO_CPP_PINNED_RELEASE = "v0.1.0"
AUDIO_CPP_REPO_URL = "https://github.com/0xShug0/audio.cpp"

FitVerdict = Literal["fits_comfortably", "tight", "too_large"]
GateDecision = Literal["full_migration", "hybrid_recommended", "stay_python"]


@dataclass(frozen=True)
class LocalModelFootprint:
    model_id: str
    display_name: str
    quantization: str
    estimated_peak_vram_mb: int
    notes: str


# Realistic peak VRAM estimates including CUDA/Metal runtime context + KV/vocoder buffers
AUDIO_CPP_MODEL_FOOTPRINTS: dict[str, LocalModelFootprint] = {
    "pocket-tts-q8": LocalModelFootprint(
        model_id="pocket-tts-q8",
        display_name="PocketTTS English (Q8_0)",
        quantization="Q8_0",
        estimated_peak_vram_mb=950,
        notes="Ultra-lightweight local audition engine; fits comfortably on 8 GB GPUs and 16 GB Macs.",
    ),
    "kokoro-82m": LocalModelFootprint(
        model_id="kokoro-82m",
        display_name="Kokoro-82M",
        quantization="FP16",
        estimated_peak_vram_mb=1100,
        notes="Fast local narration (~50x RT); fits comfortably on all consumer hardware.",
    ),
    "chatterbox-0.5b-q8": LocalModelFootprint(
        model_id="chatterbox-0.5b-q8",
        display_name="Chatterbox 0.5B (Q8_0)",
        quantization="Q8_0",
        estimated_peak_vram_mb=2900,
        notes="Expressive zero-shot cloning with comfortable headroom on 8 GB GPUs.",
    ),
    "qwen3-tts-0.6b-q8": LocalModelFootprint(
        model_id="qwen3-tts-0.6b-q8",
        display_name="Qwen3-TTS 0.6B (Q8_0)",
        quantization="Q8_0",
        estimated_peak_vram_mb=3500,
        notes="Compact Qwen3 voice cloning; comfortable on RTX 3070 Ti 8 GB and 16 GB Mac.",
    ),
    "qwen3-tts-1.7b-q8": LocalModelFootprint(
        model_id="qwen3-tts-1.7b-q8",
        display_name="Qwen3-TTS 1.7B (Q8_0)",
        quantization="Q8_0",
        estimated_peak_vram_mb=7600,
        notes="6.4-8.1 GiB incl. context/vocoder; tight on 8 GB GPUs (risk of RAM spill), comfortable on 16 GB+.",
    ),
    "qwen3-tts-1.7b-bf16": LocalModelFootprint(
        model_id="qwen3-tts-1.7b-bf16",
        display_name="Qwen3-TTS 1.7B (BF16 Reference)",
        quantization="BF16",
        estimated_peak_vram_mb=10200,
        notes="Full-precision PyTorch/Colab T4/L4 reference; exceeds 8 GB consumer VRAM.",
    ),
}

# Realistic Apple Silicon unified-memory footprints for mlx-audio models
MLX_AUDIO_MODEL_FOOTPRINTS: dict[str, LocalModelFootprint] = {
    "kokoro-82m": LocalModelFootprint(
        model_id="kokoro-82m",
        display_name="Kokoro-82M (MLX)",
        quantization="FP16",
        estimated_peak_vram_mb=900,
        notes="Ultra-fast Apple Silicon Metal synthesis via mlx-audio.",
    ),
    "qwen3-tts-0.6b-mlx": LocalModelFootprint(
        model_id="qwen3-tts-0.6b-mlx",
        display_name="Qwen3-TTS 0.6B (MLX 8-bit)",
        quantization="INT8",
        estimated_peak_vram_mb=2400,
        notes="Compact Apple Silicon voice cloning; fits comfortably on 8-16 GB Macs.",
    ),
    "qwen3-tts": LocalModelFootprint(
        model_id="qwen3-tts",
        display_name="Qwen3-TTS 1.7B Base (MLX 8-bit)",
        quantization="INT8",
        estimated_peak_vram_mb=5200,
        notes="Native Apple Silicon unified-memory voice cloning via mlx-audio; fits comfortably on 16 GB+ Macs.",
    ),
    "voxcpm2": LocalModelFootprint(
        model_id="voxcpm2",
        display_name="VoxCPM2 (MLX 8-bit)",
        quantization="INT8",
        estimated_peak_vram_mb=4800,
        notes="Multilingual Apple Silicon voice cloning and design via mlx-audio.",
    ),
}


def probe_mlx_audio_available() -> bool:
    """Return True if running on Apple Silicon macOS with `mlx_audio` installed."""
    if platform.system() != "Darwin" or platform.machine().lower() not in ("arm64", "aarch64"):
        return False
    try:
        return importlib.util.find_spec("mlx_audio") is not None
    except Exception:
        return False


@dataclass
class HardwareDeviceInfo:
    name: str
    backend: str  # "cuda" | "metal" | "vulkan" | "cpu"
    total_vram_mb: int
    free_vram_mb: int
    is_unified_memory: bool = False


@dataclass
class ModelFitResult:
    model_id: str
    display_name: str
    estimated_peak_vram_mb: int
    verdict: FitVerdict
    badge_label: str
    utilization_ratio: float


@dataclass
class HardwareProbeReport:
    probe_source: str  # "audiocpp_cli" | "nvidia_smi" | "macos_metal_sysctl" | "cpu_fallback"
    audiocpp_binary_found: bool
    pinned_release: str
    devices: list[HardwareDeviceInfo]
    model_fits: list[ModelFitResult]
    mlx_audio_available: bool = False
    mlx_model_fits: list[ModelFitResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def classify_model_fit(
    estimated_peak_vram_mb: int,
    free_vram_mb: int,
    is_unified_memory: bool = False,
) -> tuple[FitVerdict, str, float]:
    """Enforce the 80% VRAM safety guardrail from the Master Plan.

    On Apple Silicon unified memory, macOS reserves ~25-30% for OS/apps, so we evaluate
    against `free_vram_mb` (already scaled to usable Metal working set).
    """
    usable_mb = max(1, int(free_vram_mb))
    ratio = round(estimated_peak_vram_mb / float(usable_mb), 3)
    if ratio <= 0.80:
        return "fits_comfortably", "Fits comfortably", ratio
    if ratio <= 0.95:
        label = (
            "Tight — may swap unified memory"
            if is_unified_memory
            else "Tight — may spill to RAM / OOM"
        )
        return "tight", label, ratio
    return "too_large", "Too large for local VRAM — use Colab GPU", ratio


def verify_binary_sha256(binary_path: Path, expected_sha256: str) -> bool:
    """Verify an audio.cpp binary archive/executable matches its pinned SHA-256 digest."""
    if not binary_path.is_file() or not expected_sha256.strip():
        return False
    h = hashlib.sha256()
    with binary_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower() == expected_sha256.strip().lower()


def probe_local_hardware(cli_binary: str = "audiocpp_cli") -> HardwareProbeReport:
    """Probe local GPU/Metal memory using audiocpp_cli --list-devices --json with clean fallbacks."""
    resolved_bin = shutil.which(cli_binary)
    devices: list[HardwareDeviceInfo] = []
    probe_source = "cpu_fallback"

    # 1. Preferred: audiocpp_cli --list-devices --json
    if resolved_bin:
        try:
            proc = subprocess.run(
                [resolved_bin, "--list-devices", "--json"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            stdout = (proc.stdout or "").strip()
            if proc.returncode == 0 and stdout.startswith("{"):
                data = json.loads(stdout)
                for dev in data.get("devices", []):
                    total_b = int(dev.get("total_bytes") or dev.get("memory_total_bytes") or 0)
                    free_b = int(dev.get("free_bytes") or dev.get("memory_free_bytes") or total_b)
                    if total_b > 0:
                        backend = str(dev.get("backend") or "cuda").lower()
                        devices.append(
                            HardwareDeviceInfo(
                                name=str(dev.get("description") or dev.get("name") or "GPU"),
                                backend=backend,
                                total_vram_mb=total_b // (1024 * 1024),
                                free_vram_mb=free_b // (1024 * 1024),
                                is_unified_memory=(backend == "metal"),
                            )
                        )
                if devices:
                    probe_source = "audiocpp_cli"
        except Exception:
            pass

    # 2. Fallback: nvidia-smi for NVIDIA CUDA GPUs (e.g. RTX 3070 Ti 8 GB, Colab T4/L4)
    if not devices and shutil.which("nvidia-smi"):
        try:
            proc = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.free",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0:
                for line in (proc.stdout or "").strip().splitlines():
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) >= 3:
                        devices.append(
                            HardwareDeviceInfo(
                                name=parts[0],
                                backend="cuda",
                                total_vram_mb=int(float(parts[1])),
                                free_vram_mb=int(float(parts[2])),
                                is_unified_memory=False,
                            )
                        )
                if devices:
                    probe_source = "nvidia_smi"
        except Exception:
            pass

    # 3. Fallback: macOS Apple Silicon unified memory (Metal working set ~70% of RAM)
    if not devices and platform.system() == "Darwin":
        try:
            mem_out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
            brand = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"], text=True
            ).strip()
            total_mb = int(mem_out) // (1024 * 1024)
            usable_metal_mb = int(total_mb * 0.70)
            devices.append(
                HardwareDeviceInfo(
                    name=f"{brand} (Unified Memory)",
                    backend="metal",
                    total_vram_mb=total_mb,
                    free_vram_mb=usable_metal_mb,
                    is_unified_memory=True,
                )
            )
            probe_source = "macos_metal_sysctl"
        except Exception:
            pass

    # 4. CPU fallback
    if not devices:
        devices.append(
            HardwareDeviceInfo(
                name=platform.processor() or "CPU",
                backend="cpu",
                total_vram_mb=4096,
                free_vram_mb=2048,
                is_unified_memory=False,
            )
        )

    primary = max(devices, key=lambda d: d.free_vram_mb)
    model_fits: list[ModelFitResult] = []
    for fp in AUDIO_CPP_MODEL_FOOTPRINTS.values():
        verdict, badge, ratio = classify_model_fit(
            fp.estimated_peak_vram_mb,
            primary.free_vram_mb,
            is_unified_memory=primary.is_unified_memory,
        )
        model_fits.append(
            ModelFitResult(
                model_id=fp.model_id,
                display_name=fp.display_name,
                estimated_peak_vram_mb=fp.estimated_peak_vram_mb,
                verdict=verdict,
                badge_label=badge,
                utilization_ratio=ratio,
            )
        )

    mlx_available = probe_mlx_audio_available()
    mlx_model_fits: list[ModelFitResult] = []
    if primary.backend == "metal" or mlx_available:
        for fp in MLX_AUDIO_MODEL_FOOTPRINTS.values():
            verdict, badge, ratio = classify_model_fit(
                fp.estimated_peak_vram_mb,
                primary.free_vram_mb,
                is_unified_memory=primary.is_unified_memory,
            )
            mlx_model_fits.append(
                ModelFitResult(
                    model_id=fp.model_id,
                    display_name=fp.display_name,
                    estimated_peak_vram_mb=fp.estimated_peak_vram_mb,
                    verdict=verdict,
                    badge_label=badge,
                    utilization_ratio=ratio,
                )
            )

    return HardwareProbeReport(
        probe_source=probe_source,
        audiocpp_binary_found=bool(resolved_bin),
        pinned_release=AUDIO_CPP_PINNED_RELEASE,
        devices=devices,
        model_fits=model_fits,
        mlx_audio_available=mlx_available,
        mlx_model_fits=mlx_model_fits,
    )


@dataclass
class SixMetricBenchmarkSample:
    runtime_name: str  # "python_batched" | "audio_cpp"
    single_segment_latency_ms: float
    total_chapter_time_s: float
    cold_start_overhead_s: float
    max_concurrent_segs_per_min: float
    peak_vram_mb: float
    blind_fidelity_passed: bool


def evaluate_benchmark_gate(
    py_metrics: SixMetricBenchmarkSample,
    cpp_metrics: SixMetricBenchmarkSample,
) -> dict[str, Any]:
    """Evaluate the mandatory 6-metric Phase 4 Go/No-Go Gate.

    Hard rule from Master Plan:
    - Never replace Python batched workers blindly.
    - `full_migration`: audio.cpp passes blind fidelity AND beats/matches Python on BOTH
      total chapter wall time AND single-segment latency.
    - `hybrid_recommended`: audio.cpp passes blind fidelity AND wins decisively on
      single-segment latency / cold start (ideal for retakes, 4-line Arena auditions,
      and 5-15 segment stale batches), while Python batching stays faster on 100-seg chapters.
    - `stay_python`: audio.cpp fails blind fidelity OR loses on both chapter time and latency.
    """
    cpp_faster_chapter = cpp_metrics.total_chapter_time_s <= py_metrics.total_chapter_time_s * 1.05
    cpp_faster_single = (
        cpp_metrics.single_segment_latency_ms < py_metrics.single_segment_latency_ms * 0.85
        or cpp_metrics.cold_start_overhead_s < py_metrics.cold_start_overhead_s * 0.5
    )

    decision: GateDecision
    if not cpp_metrics.blind_fidelity_passed:
        decision = "stay_python"
        rationale = (
            "audio.cpp failed blind audio fidelity gate (e.g. Q8_0 emotional flatness or drift). "
            "Retain Python BF16/FP16 batched pipeline."
        )
    elif cpp_faster_chapter and cpp_faster_single:
        decision = "full_migration"
        rationale = (
            "audio.cpp passed blind fidelity and matched/beat Python on both single-segment "
            "latency and full-chapter wall time. Cleared for Phase 5 full rollout."
        )
    elif cpp_faster_single:
        decision = "hybrid_recommended"
        rationale = (
            "audio.cpp passed blind fidelity and wins on cold-start/single-segment latency, "
            "while Python qwen3_batching remains faster on full 100-segment chapters. "
            "Proceed to Phase 5 hybrid routing (audio.cpp for auditions/retakes/small batches; "
            "Python batching for full chapters)."
        )
    else:
        decision = "stay_python"
        rationale = (
            "Python batched pipeline won on both total chapter time and single-segment latency. "
            "No migration needed."
        )

    return {
        "decision": decision,
        "rationale": rationale,
        "winners": {
            "1_single_segment_latency": "audio_cpp"
            if cpp_metrics.single_segment_latency_ms < py_metrics.single_segment_latency_ms
            else "python_batched",
            "2_total_chapter_time": "audio_cpp"
            if cpp_metrics.total_chapter_time_s < py_metrics.total_chapter_time_s
            else "python_batched",
            "3_cold_start_overhead": "audio_cpp"
            if cpp_metrics.cold_start_overhead_s < py_metrics.cold_start_overhead_s
            else "python_batched",
            "4_max_concurrent_throughput": "audio_cpp"
            if cpp_metrics.max_concurrent_segs_per_min > py_metrics.max_concurrent_segs_per_min
            else "python_batched",
            "5_peak_vram": "audio_cpp"
            if cpp_metrics.peak_vram_mb < py_metrics.peak_vram_mb
            else "python_batched",
            "6_blind_audio_fidelity": "pass" if cpp_metrics.blind_fidelity_passed else "fail",
        },
        "python_batched": asdict(py_metrics),
        "audio_cpp": asdict(cpp_metrics),
    }
