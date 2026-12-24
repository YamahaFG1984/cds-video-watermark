from __future__ import annotations

import asyncio
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from app import config
from app.core.watermark_engine import (
    TaskCancelledError,
    WatermarkStyle,
    burn_watermark,
    make_watermark,
)
from app.db import Database, utc_now_iso


class TaskManager:
    """Manages local FFmpeg watermark jobs with bounded concurrency, GPU/CPU overflow, cancellation, and SSE."""

    def __init__(
        self,
        db: Database,
        tmp_dir: Path,
        max_workers: int = 2,
        max_nvenc_sessions: int = 3,
    ) -> None:
        self.db = db
        self.tmp_dir = Path(tmp_dir)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.max_workers = max(1, max_workers)
        self.max_nvenc_sessions = max(1, max_nvenc_sessions)
        self._nvenc_semaphore = threading.BoundedSemaphore(self.max_nvenc_sessions)
        self._ffmpeg_threads = config.compute_ffmpeg_threads(self.max_workers)

        self._executor = ThreadPoolExecutor(
            max_workers=self.max_workers, thread_name_prefix="wm-worker"
        )
        self._lock = threading.RLock()
        self._cancel_events: Dict[str, threading.Event] = {}
        self._active_procs: Dict[str, Set[subprocess.Popen]] = {}
        self._task_subscribers: Dict[
            str, List[Tuple[asyncio.AbstractEventLoop, asyncio.Queue]]
        ] = {}
        self._shutdown = False

    def submit_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        task = self.db.get_task_with_items(task_id)
        if not task:
            return None

        pending_items = [it for it in task["items"] if it["status"] == "pending"]
        if not pending_items:
            return task

        with self._lock:
            cancel_event = threading.Event()
            self._cancel_events[task_id] = cancel_event
            self._active_procs.setdefault(task_id, set())

        self.db.update_task_status(
            task_id,
            "running",
            started_at=task.get("started_at") or utc_now_iso(),
        )
        updated = self.db.get_task_with_items(task_id)
        if updated:
            self._broadcast(task_id, updated)

        for item in pending_items:
            self._executor.submit(self._run_item, task_id, item["id"], cancel_event)

        return updated

    def cancel_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        task = self.db.get_task_with_items(task_id)
        if not task:
            return None

        with self._lock:
            cancel_event = self._cancel_events.get(task_id)
            if cancel_event:
                cancel_event.set()
            procs = list(self._active_procs.get(task_id, set()))

        for proc in procs:
            try:
                proc.terminate()
            except OSError:
                pass

        now = utc_now_iso()
        for item in task["items"]:
            if item["status"] == "pending":
                self.db.update_item(
                    item["id"],
                    status="cancelled",
                    speed="",
                    finished_at=now,
                )

        updated = self.db.recompute_task_status(task_id)
        if updated:
            self._broadcast(task_id, updated)
        return updated

    def retry_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        task = self.db.get_task_with_items(task_id)
        if not task:
            return None
        reset_items = self.db.reset_failed_items_for_retry(task_id)
        if not reset_items:
            return task
        return self.submit_task(task_id)

    def subscribe(
        self, task_id: str, loop: asyncio.AbstractEventLoop
    ) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=32)
        with self._lock:
            self._task_subscribers.setdefault(task_id, []).append((loop, queue))
        return queue

    def unsubscribe(self, task_id: str, queue: asyncio.Queue) -> None:
        with self._lock:
            subs = self._task_subscribers.get(task_id)
            if not subs:
                return
            self._task_subscribers[task_id] = [
                (lp, q) for (lp, q) in subs if q is not queue
            ]
            if not self._task_subscribers[task_id]:
                self._task_subscribers.pop(task_id, None)

    def _broadcast(self, task_id: str, payload: Dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._task_subscribers.get(task_id, []))
        for loop, queue in subs:
            if loop.is_closed():
                continue

            def _put(q: asyncio.Queue = queue, data: Dict[str, Any] = payload) -> None:
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    q.put_nowait(data)
                except asyncio.QueueFull:
                    pass

            try:
                loop.call_soon_threadsafe(_put)
            except RuntimeError:
                pass

    def _run_item(
        self, task_id: str, item_id: str, cancel_event: threading.Event
    ) -> None:
        if cancel_event.is_set() or self._shutdown:
            self.db.update_item(
                item_id, status="cancelled", speed="", finished_at=utc_now_iso()
            )
            updated = self.db.recompute_task_status(task_id)
            if updated:
                self._broadcast(task_id, updated)
            return

        task = self.db.get_task_with_items(task_id)
        item = self.db.get_item(item_id)
        if not task or not item:
            return

        self.db.update_item(
            item_id,
            status="running",
            progress=0.0,
            speed="",
            error_message="",
            started_at=utc_now_iso(),
        )
        updated = self.db.get_task_with_items(task_id)
        if updated:
            self._broadcast(task_id, updated)

        wm_path = self.tmp_dir / f"wm_{item_id}.png"
        proc_holder: List[subprocess.Popen] = []
        last_emit = [0.0]

        def _on_process_start(proc: subprocess.Popen) -> None:
            proc_holder.append(proc)
            with self._lock:
                self._active_procs.setdefault(task_id, set()).add(proc)

        def _on_progress(pct: float, speed: str) -> None:
            now_t = time.monotonic()
            if pct < 100.0 and (now_t - last_emit[0]) < 0.4:
                return
            last_emit[0] = now_t
            self.db.update_item(item_id, progress=pct, speed=speed)
            snap = self.db.get_task_with_items(task_id)
            if snap:
                self._broadcast(task_id, snap)

        nvenc_acquired = False
        try:
            style = WatermarkStyle(
                position_mode=task.get("position_mode") or "floating"
            )
            make_watermark(item["watermark_text"], wm_path, style=style)
            src_path = item.get("source_path") or task["source_path"]
            duration = item.get("video_duration") or task.get("video_duration") or None
            requested_encoder = task.get("encoder") or "auto"
            effective_encoder = requested_encoder

            # Hybrid GPU + CPU scheduling for NVENC:
            # Cap concurrent GPU sessions to avoid GeForce driver limits; overflow excess jobs to CPU libx264.
            if requested_encoder == "nvenc":
                nvenc_acquired = self._nvenc_semaphore.acquire(blocking=False)
                if not nvenc_acquired:
                    effective_encoder = "libx264"

            burn_watermark(
                src_path=src_path,
                wm_path=wm_path,
                out_path=item["output_path"],
                duration=duration,
                encoder=effective_encoder,
                style=style,
                speed_factor=float(task.get("speed_factor") or 1.0),
                ffmpeg_threads=self._ffmpeg_threads,
                on_progress=_on_progress,
                cancel_event=cancel_event,
                on_process_start=_on_process_start,
            )
            self.db.update_item(
                item_id,
                status="completed",
                progress=100.0,
                speed="",
                finished_at=utc_now_iso(),
            )
        except TaskCancelledError:
            self.db.update_item(
                item_id,
                status="cancelled",
                speed="",
                finished_at=utc_now_iso(),
            )
        except Exception as exc:
            self.db.update_item(
                item_id,
                status="failed",
                speed="",
                error_message=str(exc),
                finished_at=utc_now_iso(),
            )
        finally:
            if nvenc_acquired:
                self._nvenc_semaphore.release()
            if proc_holder:
                with self._lock:
                    procs = self._active_procs.get(task_id)
                    if procs:
                        procs.discard(proc_holder[0])
            if wm_path.exists():
                try:
                    wm_path.unlink()
                except OSError:
                    pass

            final_task = self.db.recompute_task_status(task_id)
            if final_task:
                self._broadcast(task_id, final_task)
                if final_task["status"] not in ("pending", "running"):
                    with self._lock:
                        self._cancel_events.pop(task_id, None)
                        self._active_procs.pop(task_id, None)

    def shutdown(self) -> None:
        self._shutdown = True
        with self._lock:
            for ev in self._cancel_events.values():
                ev.set()
            all_procs = [
                p for procs in self._active_procs.values() for p in procs
            ]
        for proc in all_procs:
            try:
                proc.terminate()
            except OSError:
                pass
        self._executor.shutdown(wait=False)
