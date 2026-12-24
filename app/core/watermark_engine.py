from __future__ import annotations

import json
import os
import platform
import subprocess
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from PIL import Image, ImageDraw, ImageFont

from app.config import resolve_ffmpeg_binary, resolve_font_path


class TaskCancelledError(Exception):
    """Raised when a watermark rendering job is cancelled by the user."""


@dataclass
class WatermarkStyle:
    font_size: int = 36
    fill: Tuple[int, int, int, int] = (255, 255, 255, 110)
    stroke_width: int = 1
    stroke_fill: Tuple[int, int, int, int] = (0, 0, 0, 90)
    padding: int = 10
    margin: int = 20
    interval_seconds: int = 10
    float_vx: int = 37
    float_vy: int = 23
    position_mode: str = "floating"


@dataclass
class VideoInfo:
    duration: float
    width: int
    height: int
    fps: float
    bitrate: int
    video_codec: str
    audio_codec: Optional[str]
    size_bytes: int


def _subprocess_platform_kwargs() -> Dict[str, Any]:
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if creationflags:
            return {"creationflags": creationflags}
    return {}


def _safe_unlink(path: Path, retries: int = 5, delay: float = 0.1) -> None:
    for attempt in range(retries):
        if not path.exists():
            return
        try:
            path.unlink()
            return
        except OSError:
            if attempt < retries - 1:
                time.sleep(delay)


def make_watermark(
    text: str,
    output_path: Union[str, Path],
    style: Optional[WatermarkStyle] = None,
    font_path: Optional[str] = None,
) -> Path:
    """Render a transparent RGBA PNG watermark for the given text."""
    style = style or WatermarkStyle()
    resolved_font = font_path or resolve_font_path()
    font = ImageFont.truetype(resolved_font, style.font_size)

    box = font.getbbox(text, stroke_width=style.stroke_width)
    text_w = max(1, box[2] - box[0])
    text_h = max(1, box[3] - box[1])

    img_w = text_w + style.padding * 2
    img_h = text_h + style.padding * 2
    img = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.text(
        (style.padding - box[0], style.padding - box[1]),
        text,
        font=font,
        fill=style.fill,
        stroke_width=style.stroke_width,
        stroke_fill=style.stroke_fill,
    )

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            den_f = float(den)
            return round(float(num) / den_f, 3) if den_f else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(rate_str), 3)
    except ValueError:
        return 0.0


def probe_video(video_path: Union[str, Path]) -> VideoInfo:
    """Inspect a video file using ffprobe and return metadata."""
    path = Path(video_path)
    if not path.is_file():
        raise FileNotFoundError(f"视频文件不存在: {path}")

    cmd = [
        resolve_ffmpeg_binary("ffprobe"),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_subprocess_platform_kwargs(),
        )
    except FileNotFoundError:
        raise RuntimeError(
            "未检测到 ffprobe，请安装 FFmpeg 或将便携版 ffmpeg/ffprobe 放入项目 bin/ 目录。"
        )

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        raise ValueError(f"无法读取视频信息，请确认文件为有效视频: {err}")

    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        raise ValueError("该文件中未检测到视频流，请上传有效的视频文件。")

    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration_raw = fmt.get("duration") or video_stream.get("duration") or 0
    try:
        duration = float(duration_raw)
    except (TypeError, ValueError):
        duration = 0.0

    bitrate_raw = fmt.get("bit_rate") or video_stream.get("bit_rate") or 0
    try:
        bitrate = int(float(bitrate_raw))
    except (TypeError, ValueError):
        bitrate = 0

    fps = _parse_fps(
        video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or ""
    )

    return VideoInfo(
        duration=duration,
        width=int(video_stream.get("width") or 0),
        height=int(video_stream.get("height") or 0),
        fps=fps,
        bitrate=bitrate,
        video_codec=str(video_stream.get("codec_name") or "unknown"),
        audio_codec=str(audio_stream.get("codec_name")) if audio_stream else None,
        size_bytes=path.stat().st_size,
    )


@lru_cache(maxsize=1)
def _query_ffmpeg_encoders() -> str:
    try:
        proc = subprocess.run(
            [resolve_ffmpeg_binary("ffmpeg"), "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            **_subprocess_platform_kwargs(),
        )
        return proc.stdout or ""
    except FileNotFoundError:
        return ""


@lru_cache(maxsize=8)
def _test_hardware_encoder(codec_name: str) -> bool:
    """Verify a hardware encoder actually works on the host GPU/driver by encoding 1 tiny frame."""
    try:
        proc = subprocess.run(
            [
                resolve_ffmpeg_binary("ffmpeg"),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=64x64:d=0.1",
                "-frames:v",
                "1",
                "-c:v",
                codec_name,
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
            **_subprocess_platform_kwargs(),
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False


@lru_cache(maxsize=1)
def get_available_encoders() -> List[Dict[str, Any]]:
    """Return actually-usable H.264 encoder options for the current machine."""
    encoders_out = _query_ffmpeg_encoders()
    sys_name = platform.system()

    options: List[Dict[str, Any]] = [
        {
            "id": "libx264",
            "label": "软件编码 (libx264)",
            "description": "教学录屏速度极快、输出体积更小、Mac/Windows 通用且最稳定",
            "recommended": True,
        }
    ]

    hw_candidates: List[Tuple[str, str, str, str]] = []
    if sys_name == "Darwin":
        hw_candidates.append(
            (
                "videotoolbox",
                "h264_videotoolbox",
                "硬件加速 (Apple VideoToolbox)",
                "使用 Mac 芯片硬件编码，CPU 占用更低，适合高动态视频或后台运行",
            )
        )
    elif sys_name == "Windows":
        hw_candidates.extend(
            [
                (
                    "nvenc",
                    "h264_nvenc",
                    "硬件加速 (NVIDIA NVENC · GPU+CPU 混跑)",
                    "优先使用 NVIDIA 显卡硬解+硬编，高并发时自动分流 CPU 并行加速",
                ),
                (
                    "qsv",
                    "h264_qsv",
                    "硬件加速 (Intel QSV)",
                    "使用 Intel 核显硬件编码，CPU 占用更低",
                ),
                (
                    "amf",
                    "h264_amf",
                    "硬件加速 (AMD AMF)",
                    "使用 AMD 显卡硬件编码，CPU 占用更低",
                ),
            ]
        )

    for enc_id, codec_name, label, desc in hw_candidates:
        if codec_name in encoders_out and _test_hardware_encoder(codec_name):
            options.append(
                {
                    "id": enc_id,
                    "label": label,
                    "description": desc,
                    "recommended": False,
                }
            )

    return options


def get_default_encoder() -> str:
    options = get_available_encoders()
    for opt in options:
        if opt.get("recommended"):
            return str(opt["id"])
    return "libx264"


def resolve_encoder(encoder: str) -> str:
    available_ids = {opt["id"] for opt in get_available_encoders()}
    if encoder in available_ids:
        return encoder
    return get_default_encoder()


def get_watermark_modes() -> List[Dict[str, Any]]:
    """Return watermark movement/position modes selectable in the UI."""
    return [
        {
            "id": "floating",
            "label": "全屏缓慢漂移",
            "description": "水印匀速缓慢移动并在画面边缘平滑反弹，防盗录且观感柔和",
            "recommended": True,
        },
        {
            "id": "jumping",
            "label": "每 10 秒切换位置",
            "description": "水印每隔 10 秒自动跳动到画面不同区域",
            "recommended": False,
        },
    ]


def get_default_watermark_mode() -> str:
    return "floating"


def resolve_watermark_mode(mode: str) -> str:
    valid = {m["id"] for m in get_watermark_modes()} | {
        "top_left",
        "top_right",
        "bottom_left",
        "bottom_right",
        "center",
    }
    return mode if mode in valid else get_default_watermark_mode()


SPEED_OPTIONS: List[Dict[str, Any]] = [
    {"value": 1.0, "label": "原速", "short_label": "原速 (1x)"},
    {"value": 1.3, "label": "1.3x", "short_label": "1.3x"},
    {"value": 1.5, "label": "1.5x", "short_label": "1.5x"},
    {"value": 1.8, "label": "1.8x", "short_label": "1.8x"},
    {"value": 2.0, "label": "2x", "short_label": "2x"},
]
ALLOWED_SPEED_FACTORS = {opt["value"] for opt in SPEED_OPTIONS}


def get_speed_options() -> List[Dict[str, Any]]:
    return SPEED_OPTIONS


def resolve_speed_factor(speed: float) -> float:
    try:
        val = round(float(speed), 2)
    except (TypeError, ValueError):
        return 1.0
    if val in ALLOWED_SPEED_FACTORS:
        return val
    return 1.0


def _build_atempo_chain(speed: float) -> str:
    """Build valid FFmpeg atempo filter chain (each filter supports 0.5..2.0)."""
    remaining = float(speed)
    filters: List[str] = []
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.4g}")
    return ",".join(filters)


def build_overlay_filter(style: Optional[WatermarkStyle] = None) -> str:
    """Build FFmpeg overlay filter expression according to position_mode."""
    style = style or WatermarkStyle()
    m = max(0, style.margin)
    iv = max(1, style.interval_seconds)
    mode = style.position_mode

    if mode == "floating":
        vx = max(1, style.float_vx)
        vy = max(1, style.float_vy)
        rx = f"max(1,W-w-{m * 2})"
        ry = f"max(1,H-h-{m * 2})"
        return (
            f"overlay=x='{m}+abs(mod(t*{vx}+{rx},2*{rx})-{rx})'"
            f":y='{m}+abs(mod(t*{vy}+{ry},2*{ry})-{ry})'"
        )
    if mode == "top_left":
        return f"overlay=x={m}:y={m}"
    if mode == "top_right":
        return f"overlay=x=max({m}\\,W-w-{m}):y={m}"
    if mode == "bottom_left":
        return f"overlay=x={m}:y=max({m}\\,H-h-{m})"
    if mode == "bottom_right":
        return f"overlay=x=max({m}\\,W-w-{m}):y=max({m}\\,H-h-{m})"
    if mode == "center":
        return "overlay=x=(W-w)/2:y=(H-h)/2"

    # jumping mode: relocate every interval_seconds within safe edge margins
    return (
        f"overlay=x='{m}+mod(floor(t/{iv})*397,max(1,W-w-{m * 2}))'"
        f":y='{m}+mod(floor(t/{iv})*211,max(1,H-h-{m * 2}))'"
    )


def build_encoder_args(
    encoder: str, source_bitrate: int = 0, ffmpeg_threads: int = 0
) -> List[str]:
    resolved = resolve_encoder(encoder)
    if resolved == "videotoolbox":
        return [
            "-c:v",
            "h264_videotoolbox",
            "-q:v",
            "62",
            "-allow_sw",
            "1",
            "-pix_fmt",
            "yuv420p",
        ]
    if resolved == "nvenc":
        return [
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p2",
            "-rc",
            "vbr",
            "-cq",
            "24",
            "-b:v",
            "0",
            "-pix_fmt",
            "yuv420p",
        ]
    if resolved == "qsv":
        return [
            "-c:v",
            "h264_qsv",
            "-global_quality",
            "23",
            "-pix_fmt",
            "yuv420p",
        ]
    if resolved == "amf":
        return [
            "-c:v",
            "h264_amf",
            "-quality",
            "balanced",
            "-rc",
            "cqp",
            "-qp_i",
            "23",
            "-qp_p",
            "23",
            "-pix_fmt",
            "yuv420p",
        ]
    args = [
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
    ]
    if ffmpeg_threads and ffmpeg_threads > 0:
        args.extend(["-threads", str(int(ffmpeg_threads))])
    return args


def _run_ffmpeg_once(
    src: Path,
    wm: Path,
    tmp_out: Path,
    *,
    vf: str,
    encoder: str,
    source_bitrate: int,
    ffmpeg_threads: int,
    use_cuda_hwaccel: bool,
    speed: float,
    needs_speedup: bool,
    has_audio: bool,
    expected_out_duration: Optional[float],
    on_progress: Optional[Callable[[float, str], None]],
    cancel_event: Optional[threading.Event],
    on_process_start: Optional[Callable[[subprocess.Popen], None]],
) -> None:
    _safe_unlink(tmp_out)
    encoder_args = build_encoder_args(
        encoder, source_bitrate=source_bitrate, ffmpeg_threads=ffmpeg_threads
    )

    cmd = [
        resolve_ffmpeg_binary("ffmpeg"),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-progress",
        "pipe:1",
        "-nostats",
    ]
    if use_cuda_hwaccel:
        cmd.extend(["-hwaccel", "cuda"])
    cmd.extend(["-i", str(src), "-i", str(wm)])

    if needs_speedup:
        # Apply setpts BEFORE overlay so watermark motion uses post-speedup playback time
        if has_audio:
            atempo = _build_atempo_chain(speed)
            filter_graph = (
                f"[0:v]setpts=PTS/{speed:.4g}[vspeed];"
                f"[vspeed][1:v]{vf}[vout];"
                f"[0:a]{atempo}[aout]"
            )
            cmd.extend(
                [
                    "-filter_complex",
                    filter_graph,
                    "-map",
                    "[vout]",
                    "-map",
                    "[aout]",
                    *encoder_args,
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                ]
            )
        else:
            filter_graph = (
                f"[0:v]setpts=PTS/{speed:.4g}[vspeed];"
                f"[vspeed][1:v]{vf}[vout]"
            )
            cmd.extend(
                [
                    "-filter_complex",
                    filter_graph,
                    "-map",
                    "[vout]",
                    *encoder_args,
                    "-an",
                ]
            )
    else:
        cmd.extend(
            [
                "-filter_complex",
                vf,
                *encoder_args,
                "-c:a",
                "copy",
            ]
        )

    cmd.extend(["-movflags", "+faststart", str(tmp_out)])

    if cancel_event and cancel_event.is_set():
        raise TaskCancelledError("任务已取消")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        **_subprocess_platform_kwargs(),
    )
    if on_process_start:
        on_process_start(proc)

    stderr_chunks: List[str] = []

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        for line in proc.stderr:
            stderr_chunks.append(line)

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_thread.start()

    current_speed = ""
    last_percent = 0.0

    try:
        if proc.stdout is not None:
            for raw_line in proc.stdout:
                if cancel_event and cancel_event.is_set():
                    _terminate_process(proc)
                    raise TaskCancelledError("任务已取消")

                line = raw_line.strip()
                if not line or "=" not in line:
                    continue

                key, val = line.split("=", 1)
                if key == "speed":
                    current_speed = "" if val == "N/A" else val.strip()
                elif key in ("out_time_us", "out_time_ms"):
                    if val != "N/A" and expected_out_duration and expected_out_duration > 0:
                        try:
                            out_us = int(val)
                            out_sec = out_us / 1_000_000.0
                            pct = min(
                                99.5,
                                max(0.0, (out_sec / expected_out_duration) * 100.0),
                            )
                            if pct >= last_percent:
                                last_percent = pct
                                if on_progress:
                                    on_progress(round(pct, 1), current_speed)
                        except ValueError:
                            pass
                elif key == "progress" and val == "end":
                    if on_progress:
                        on_progress(99.9, current_speed)

        retcode = proc.wait()
        stderr_thread.join(timeout=2)

        if cancel_event and cancel_event.is_set():
            raise TaskCancelledError("任务已取消")

        if retcode != 0:
            err_msg = "".join(stderr_chunks).strip() or f"ffmpeg exit code {retcode}"
            raise RuntimeError(f"FFmpeg 处理失败: {err_msg}")
    except Exception:
        if proc.poll() is None:
            _terminate_process(proc)
        _safe_unlink(tmp_out)
        raise


def burn_watermark(
    src_path: Union[str, Path],
    wm_path: Union[str, Path],
    out_path: Union[str, Path],
    *,
    duration: Optional[float] = None,
    encoder: str = "auto",
    style: Optional[WatermarkStyle] = None,
    speed_factor: float = 1.0,
    ffmpeg_threads: int = 0,
    on_progress: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    on_process_start: Optional[Callable[[subprocess.Popen], None]] = None,
) -> Path:
    """Burn a PNG watermark onto a video (with optional A/V speedup, CUDA decode, and CPU fallback)."""
    src = Path(src_path)
    wm = Path(wm_path)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    speed = resolve_speed_factor(speed_factor)
    needs_speedup = abs(speed - 1.0) > 1e-6

    has_audio = True
    if duration is None or duration <= 0 or needs_speedup:
        info = probe_video(src)
        if duration is None or duration <= 0:
            duration = info.duration
        source_bitrate = info.bitrate
        has_audio = info.audio_codec is not None
    else:
        source_bitrate = 0

    expected_out_duration = (
        (duration / speed) if (duration and duration > 0) else duration
    )

    tmp_out = out.with_name(f"{out.stem}.tmp{out.suffix}")
    vf = build_overlay_filter(style)
    resolved = resolve_encoder(encoder)

    # Attempt primary encoder (with CUDA hardware decode for NVENC); if a hardware encoder
    # hits a driver/session/pixel-format failure, transparently fall back to libx264.
    attempts: List[Tuple[str, bool]] = []
    if resolved == "nvenc":
        attempts = [("nvenc", True), ("nvenc", False), ("libx264", False)]
    elif resolved != "libx264":
        attempts = [(resolved, False), ("libx264", False)]
    else:
        attempts = [("libx264", False)]

    last_error: Optional[Exception] = None
    for idx, (enc_try, use_cuda) in enumerate(attempts):
        try:
            _run_ffmpeg_once(
                src,
                wm,
                tmp_out,
                vf=vf,
                encoder=enc_try,
                source_bitrate=source_bitrate,
                ffmpeg_threads=ffmpeg_threads,
                use_cuda_hwaccel=use_cuda,
                speed=speed,
                needs_speedup=needs_speedup,
                has_audio=has_audio,
                expected_out_duration=expected_out_duration,
                on_progress=on_progress,
                cancel_event=cancel_event,
                on_process_start=on_process_start,
            )
            os.replace(tmp_out, out)
            if on_progress:
                on_progress(100.0, "")
            return out
        except TaskCancelledError:
            raise
        except Exception as exc:
            last_error = exc
            if idx == len(attempts) - 1:
                raise
            # Continue to fallback attempt

    if last_error:
        raise last_error
    return out


def _terminate_process(proc: subprocess.Popen) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)
    except OSError:
        pass
