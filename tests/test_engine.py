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
