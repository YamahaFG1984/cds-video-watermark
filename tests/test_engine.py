import subprocess
import threading
from pathlib import Path

import pytest
from PIL import Image

from app.core.watermark_engine import (
    TaskCancelledError,
    WatermarkStyle,
    burn_watermark,
    get_available_encoders,
    get_watermark_modes,
    make_watermark,
    probe_video,
)


def _create_sample_mp4(dest: Path, duration_sec: int = 3) -> Path:
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=640x360:rate=15:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(dest),
    ]
    subprocess.run(cmd, check=True)
    return dest


def test_make_watermark_and_probe_and_burn(tmp_path: Path):
    src = _create_sample_mp4(tmp_path / "sample.mp4", duration_sec=3)
    info = probe_video(src)
    assert info.width == 640
    assert info.height == 360
    assert 2.5 <= info.duration <= 3.5

    wm = make_watermark("张三 13800000001", tmp_path / "wm.png")
    assert wm.is_file()
    with Image.open(wm) as img:
        assert img.mode == "RGBA"
        assert img.width > 50 and img.height > 20

    # Test both available encoders (videotoolbox on Mac + libx264)
    encoder_ids = [e["id"] for e in get_available_encoders()]
    assert "libx264" in encoder_ids

    for enc in encoder_ids:
        progress_points = []
        out = tmp_path / f"out_{enc}.mp4"
        burn_watermark(
            src,
            wm,
            out,
            duration=info.duration,
            encoder=enc,
            style=WatermarkStyle(),
            on_progress=lambda pct, speed: progress_points.append(pct),
        )
        assert out.is_file()
        assert progress_points and progress_points[-1] == 100.0
        out_info = probe_video(out)
        assert out_info.width == 640
        assert out_info.height == 360
        assert 2.5 <= out_info.duration <= 3.5


def test_burn_watermark_cancel_before_start(tmp_path: Path):
    src = _create_sample_mp4(tmp_path / "sample.mp4", duration_sec=2)
    wm = make_watermark("李四 13900000002", tmp_path / "wm.png")
    out = tmp_path / "cancelled.mp4"
    cancel_ev = threading.Event()
    cancel_ev.set()

    with pytest.raises(TaskCancelledError):
        burn_watermark(src, wm, out, encoder="libx264", cancel_event=cancel_ev)

    assert not out.exists()


def test_watermark_modes_floating_and_jumping(tmp_path: Path):
    mode_ids = [m["id"] for m in get_watermark_modes()]
    assert "floating" in mode_ids
    assert "jumping" in mode_ids

    src = _create_sample_mp4(tmp_path / "sample.mp4", duration_sec=2)
    wm = make_watermark("王五 13700000003", tmp_path / "wm.png")
    for mode in ("floating", "jumping"):
        out = tmp_path / f"mode_{mode}.mp4"
        burn_watermark(
            src,
            wm,
            out,
            encoder="libx264",
            style=WatermarkStyle(position_mode=mode),
        )
        assert out.is_file()
        assert probe_video(out).width == 640


def test_burn_watermark_with_speedup_audio_and_silent(tmp_path: Path):
    # 1. Video WITH audio track (4s at 2.0x -> ~2s, audio preserved)
    src_with_audio = _create_sample_mp4(tmp_path / "with_audio.mp4", duration_sec=4)
    wm = make_watermark("赵六 13600000004", tmp_path / "wm.png")

    for speed in (1.3, 1.5, 1.8, 2.0):
        out = tmp_path / f"speed_{speed}.mp4"
        burn_watermark(
            src_with_audio,
            wm,
            out,
            encoder="libx264",
            speed_factor=speed,
        )
        info = probe_video(out)
        expected = 4.0 / speed
        assert abs(info.duration - expected) < 0.35, (speed, info.duration, expected)
        assert info.audio_codec == "aac"

    # 2. Silent video WITHOUT audio track (4s at 2.0x -> ~2s, must not fail on missing [0:a])
    src_silent = tmp_path / "silent.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=640x360:rate=15:duration=4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src_silent),
        ],
        check=True,
    )
    out_silent = tmp_path / "silent_2x.mp4"
    burn_watermark(
        src_silent,
        wm,
        out_silent,
        encoder="libx264",
        speed_factor=2.0,
    )
    silent_info = probe_video(out_silent)
    assert abs(silent_info.duration - 2.0) < 0.35
    assert silent_info.audio_codec is None


def test_encoder_args_threads_and_nvenc_tuning(monkeypatch):
    from app import config
    from app.core import watermark_engine as we

    assert config.compute_ffmpeg_threads(6) >= 2
    x264_args = we.build_encoder_args("libx264", ffmpeg_threads=5)
    assert "-threads" in x264_args
    assert x264_args[x264_args.index("-threads") + 1] == "5"

    # Simulate an NVIDIA Windows machine to verify NVENC tuning flags
    monkeypatch.setattr(we, "resolve_encoder", lambda enc: enc)
    nvenc_args = we.build_encoder_args("nvenc")
    assert "h264_nvenc" in nvenc_args
    assert "-preset" in nvenc_args and "p2" in nvenc_args
    assert "-b:v" in nvenc_args and "0" in nvenc_args
