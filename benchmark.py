#!/usr/bin/env python3
"""Quick 30-second clip benchmark comparing encoders and concurrent throughput on the current machine."""
from __future__ import annotations

import argparse
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import config
from app.core.watermark_engine import (
    WatermarkStyle,
    burn_watermark,
    get_available_encoders,
    make_watermark,
    probe_video,
    resolve_ffmpeg_binary,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="对比本机各编码器与并发混跑处理速度")
    parser.add_argument("video", help="用于测试的 MP4 视频路径")
    parser.add_argument("--seconds", type=int, default=30, help="截取测试片段时长（默认 30 秒）")
    parser.add_argument("--batch", type=int, default=config.MAX_WORKERS, help="并发压测任务数（默认等于本机并发数）")
    args = parser.parse_args()

    src = Path(args.video).expanduser().resolve()
    if not src.is_file():
        raise SystemExit(f"找不到视频文件: {src}")

    encoders = get_available_encoders()
    print(f"本机逻辑线程数: {config.CPU_COUNT} | 自动并发路数: {config.MAX_WORKERS} | 每路 x264 线程: {config.compute_ffmpeg_threads(config.MAX_WORKERS)}")
    print(f"可用编码器: {[e['id'] for e in encoders]}\n")

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        clip = td_path / "bench_clip.mp4"
        subprocess.run(
            [
                resolve_ffmpeg_binary("ffmpeg"),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                "30",
                "-t",
                str(args.seconds),
                "-i",
                str(src),
                "-c",
                "copy",
                str(clip),
            ],
            check=True,
        )
        info = probe_video(clip)
        if info.duration <= 0:
            clip = src
            info = probe_video(clip)

        wm = make_watermark("性能测试 13800000000", td_path / "wm.png")
        src_mb = info.size_bytes / 1024 / 1024
        print(f"测试片段: {info.width}x{info.height} @ {info.fps}fps | 时长 {info.duration:.1f}s | 体积 {src_mb:.2f} MB\n")

        print("=== 单路编码对比（全屏缓慢漂移水印） ===")
        for enc in encoders:
            enc_id = enc["id"]
            out = td_path / f"single_{enc_id}.mp4"
            t0 = time.perf_counter()
            burn_watermark(
                clip,
                wm,
                out,
                duration=info.duration,
                encoder=enc_id,
                style=WatermarkStyle(position_mode="floating"),
                ffmpeg_threads=config.compute_ffmpeg_threads(config.MAX_WORKERS),
            )
            dt = time.perf_counter() - t0
            out_mb = out.stat().st_size / 1024 / 1024
            print(
                f"  {enc_id:14s} | 耗时 {dt:5.2f}s ({info.duration / dt:5.1f}x) | 体积 {out_mb:6.2f} MB ({out_mb / src_mb:.2f}x)"
            )

        batch_n = max(2, args.batch)
        print(f"\n=== 并发吞吐压测（同时处理 {batch_n} 路，总视频时长 {info.duration * batch_n:.0f}s） ===")
        for enc in encoders:
            enc_id = enc["id"]
            t0 = time.perf_counter()

            def _job(idx: int, e: str = enc_id) -> None:
                use_enc = e
                if e == "nvenc" and idx >= config.MAX_NVENC_SESSIONS:
                    use_enc = "libx264"
                burn_watermark(
                    clip,
                    wm,
                    td_path / f"batch_{e}_{idx}.mp4",
                    duration=info.duration,
                    encoder=use_enc,
                    style=WatermarkStyle(position_mode="floating"),
                    ffmpeg_threads=config.compute_ffmpeg_threads(batch_n),
                )

            with ThreadPoolExecutor(max_workers=batch_n) as pool:
                list(pool.map(_job, range(batch_n)))

            dt = time.perf_counter() - t0
            agg_x = (info.duration * batch_n) / dt
            print(
                f"  {enc_id:14s} ({batch_n} 路并发) | 总耗时 {dt:5.2f}s | 综合产出速度 {agg_x:5.1f}x 实时"
            )


if __name__ == "__main__":
    main()
