from __future__ import annotations

import asyncio
import json
import os
import platform
import shutil
import subprocess
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config
from app.core.parser import (
    StudentEntry,
    build_multi_item_outputs,
    natural_sort_key,
    parse_students_text,
    sanitize_filename,
)
from app.core.watermark_engine import (
    ALLOWED_SPEED_FACTORS,
    get_available_encoders,
    get_default_encoder,
    get_default_watermark_mode,
    get_speed_options,
    get_watermark_modes,
    probe_video,
    resolve_encoder,
    resolve_speed_factor,
    resolve_watermark_mode,
)
from app.db import Database, utc_now_iso
from app.worker import TaskManager

STATIC_DIR = Path(__file__).resolve().parent / "static"
UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MB


class LocalVideoRequest(BaseModel):
    path: str = Field(..., min_length=1)
    recursive: bool = False


class ParseStudentsRequest(BaseModel):
    text: str = ""


class StudentInput(BaseModel):
    name: str = Field(..., min_length=1)
    phone: str = Field(..., min_length=1)


class CreateTaskRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    video_id: Optional[str] = None
    video_ids: Optional[List[str]] = None
    students: List[StudentInput] = Field(..., min_length=1)
    encoder: str = Field(default="auto")
    position_mode: str = Field(default="floating")
    speed_factor: float = Field(default=1.0)


def _clean_local_path_input(raw_path: str) -> Path:
    cleaned = raw_path.strip().strip('"').strip("'")
    # Only unescape macOS/Linux Finder/terminal escaped spaces; never break Windows backslashes
    if platform.system() != "Windows" and not Path(cleaned).exists() and "\\ " in cleaned:
        cleaned = cleaned.replace("\\ ", " ")
    return Path(cleaned).expanduser().resolve()


def _open_folder_on_host(folder: Path) -> None:
    if not folder.exists():
        raise FileNotFoundError(f"目录不存在: {folder}")
    sys_name = platform.system()
    if sys_name == "Darwin":
        subprocess.Popen(["open", str(folder)])
    elif sys_name == "Windows":
        os.startfile(str(folder.resolve()))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def create_app(
    data_dir: Optional[Path] = None, max_workers: Optional[int] = None
) -> FastAPI:
    root_data = Path(data_dir) if data_dir else config.DATA_DIR
    uploads_dir = root_data / "uploads"
    outputs_dir = root_data / "outputs"
    tmp_dir = root_data / "tmp"
    db_path = root_data / "app.db"
    for d in (root_data, uploads_dir, outputs_dir, tmp_dir):
        d.mkdir(parents=True, exist_ok=True)

    db = Database(db_path)
    worker_count = max_workers if max_workers is not None else config.MAX_WORKERS
    manager = TaskManager(
        db=db,
        tmp_dir=tmp_dir,
        max_workers=worker_count,
        max_nvenc_sessions=config.MAX_NVENC_SESSIONS,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.recover_interrupted_tasks()
        yield
        manager.shutdown()

    app = FastAPI(title="教学视频批量水印工具", lifespan=lifespan)
    app.state.db = db
    app.state.manager = manager
    app.state.uploads_dir = uploads_dir
    app.state.outputs_dir = outputs_dir

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        index_file = STATIC_DIR / "index.html"
        if not index_file.is_file():
            raise HTTPException(status_code=404, detail="前端页面尚未部署")
        html = index_file.read_text(encoding="utf-8")
        # Auto cache-bust static assets by mtime so browsers never use stale JS/CSS after updates
        for asset in ("styles.css", "app.js"):
            asset_path = STATIC_DIR / asset
            if asset_path.is_file():
                ver = int(asset_path.stat().st_mtime)
                html = html.replace(
                    f"/static/{asset}", f"/static/{asset}?v={ver}"
                )
        return HTMLResponse(
            html,
            headers={"Cache-Control": "no-store, max-age=0"},
        )

    @app.get("/api/system/info")
    async def system_info() -> Dict[str, Any]:
        return {
            "platform": platform.system(),
            "machine": platform.machine(),
            "cpu_count": config.CPU_COUNT,
            "max_workers": worker_count,
            "ffmpeg_threads": config.compute_ffmpeg_threads(worker_count),
            "max_nvenc_sessions": config.MAX_NVENC_SESSIONS,
            "encoders": get_available_encoders(),
            "default_encoder": get_default_encoder(),
            "watermark_modes": get_watermark_modes(),
            "default_watermark_mode": get_default_watermark_mode(),
            "speed_options": get_speed_options(),
            "default_speed": 1.0,
            "outputs_dir": str(outputs_dir),
        }

    async def _register_probed_video(
        video_id: str,
        filename: str,
        file_path: Path,
        source_type: str,
        cleanup_on_error: bool,
    ) -> Dict[str, Any]:
        try:
            info = await asyncio.to_thread(probe_video, file_path)
        except Exception as exc:
            if cleanup_on_error and file_path.exists():
                try:
                    file_path.unlink()
                except OSError:
                    pass
            raise HTTPException(status_code=400, detail=str(exc))

        record = {
            "id": video_id,
            "filename": filename,
            "file_path": str(file_path),
            "source_type": source_type,
            "size_bytes": info.size_bytes,
            "duration": round(info.duration, 2),
            "width": info.width,
            "height": info.height,
            "fps": info.fps,
            "bitrate": info.bitrate,
            "video_codec": info.video_codec,
            "created_at": utc_now_iso(),
        }
        return db.create_video(record)

    @app.post("/api/videos/upload")
    async def upload_video_multipart(file: UploadFile = File(...)) -> Dict[str, Any]:
        original_name = Path(file.filename or "video.mp4").name
        suffix = Path(original_name).suffix.lower() or ".mp4"
        video_id = uuid.uuid4().hex[:12]
        safe_stem = sanitize_filename(Path(original_name).stem, fallback="video")
        dest_path = uploads_dir / f"{video_id}_{safe_stem}{suffix}"

        try:
            with dest_path.open("wb") as fp:
                while True:
                    chunk = await file.read(UPLOAD_CHUNK_SIZE)
                    if not chunk:
                        break
                    await asyncio.to_thread(fp.write, chunk)
        except Exception as exc:
            if dest_path.exists():
                dest_path.unlink()
            raise HTTPException(status_code=500, detail=f"文件保存失败: {exc}")
        finally:
            await file.close()

        return await _register_probed_video(
            video_id=video_id,
            filename=original_name,
            file_path=dest_path,
            source_type="upload",
            cleanup_on_error=True,
        )

    @app.post("/api/videos/upload-stream")
    async def upload_video_stream(
        request: Request, filename: str = Query("video.mp4")
    ) -> Dict[str, Any]:
        original_name = Path(filename or "video.mp4").name
        suffix = Path(original_name).suffix.lower() or ".mp4"
        video_id = uuid.uuid4().hex[:12]
        safe_stem = sanitize_filename(Path(original_name).stem, fallback="video")
        dest_path = uploads_dir / f"{video_id}_{safe_stem}{suffix}"

        total_bytes = 0
        try:
            with dest_path.open("wb") as fp:
                async for chunk in request.stream():
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    await asyncio.to_thread(fp.write, chunk)
        except Exception as exc:
            if dest_path.exists():
                dest_path.unlink()
            raise HTTPException(status_code=500, detail=f"流式上传中断或失败: {exc}")

        if total_bytes == 0:
            if dest_path.exists():
                dest_path.unlink()
            raise HTTPException(status_code=400, detail="上传文件为空")

        return await _register_probed_video(
            video_id=video_id,
            filename=original_name,
            file_path=dest_path,
            source_type="upload",
            cleanup_on_error=True,
        )

    @app.post("/api/videos/local")
    async def register_local_video(body: LocalVideoRequest) -> Dict[str, Any]:
        local_path = _clean_local_path_input(body.path)
        if not local_path.is_file():
            raise HTTPException(status_code=404, detail=f"找不到本地文件: {local_path}")

        video_id = uuid.uuid4().hex[:12]
        return await _register_probed_video(
            video_id=video_id,
            filename=local_path.name,
            file_path=local_path,
            source_type="local",
            cleanup_on_error=False,
        )

    @app.post("/api/videos/local-batch")
    async def register_local_videos_batch(body: LocalVideoRequest) -> Dict[str, Any]:
        """Register either a single local video file or all video files in a local folder."""
        target = _clean_local_path_input(body.path)
        if not target.exists():
            raise HTTPException(status_code=404, detail=f"找不到本机文件或文件夹: {target}")

        candidates: List[Path] = []
        is_folder = target.is_dir()
        if target.is_file():
            candidates = [target]
        elif is_folder:
            iterator = target.rglob("*") if body.recursive else target.iterdir()
            for child in iterator:
                if (
                    child.is_file()
                    and not child.name.startswith(".")
                    and child.suffix.lower() in config.VIDEO_EXTENSIONS
                ):
                    candidates.append(child)
            candidates.sort(key=lambda p: natural_sort_key(str(p.relative_to(target))))
            if not candidates:
                raise HTTPException(
                    status_code=400,
                    detail=f"该文件夹中未找到 MP4 等视频文件: {target}",
                )
        else:
            raise HTTPException(status_code=400, detail=f"无效路径: {target}")

        registered: List[Dict[str, Any]] = []
        skipped: List[Dict[str, str]] = []
        for file_path in candidates:
            existing = db.get_video_by_path(str(file_path))
            if existing and existing.get("size_bytes") == file_path.stat().st_size:
                registered.append(existing)
                continue
            try:
                rec = await _register_probed_video(
                    video_id=uuid.uuid4().hex[:12],
                    filename=file_path.name,
                    file_path=file_path,
                    source_type="local",
                    cleanup_on_error=False,
                )
                registered.append(rec)
            except HTTPException as exc:
                skipped.append({"filename": file_path.name, "reason": str(exc.detail)})

        if not registered:
            first_reason = skipped[0]["reason"] if skipped else "无有效视频文件"
            raise HTTPException(status_code=400, detail=first_reason)

        return {
            "videos": registered,
            "skipped": skipped,
            "is_folder": is_folder,
            "source_path": str(target),
        }

    @app.get("/api/videos")
    async def list_recent_videos() -> List[Dict[str, Any]]:
        videos = db.list_recent_videos(limit=30)
        return [v for v in videos if Path(v["file_path"]).is_file()]

    @app.post("/api/students/parse")
    async def parse_students(body: ParseStudentsRequest) -> Dict[str, Any]:
        parsed = parse_students_text(body.text)
        return {
            "students": [
                {"name": s.name, "phone": s.phone} for s in parsed.students
            ],
            "errors": [
                {"line_no": e.line_no, "raw": e.raw, "reason": e.reason}
                for e in parsed.errors
            ],
            "duplicates": parsed.duplicates,
            "skipped_headers": parsed.skipped_headers,
        }

    @app.post("/api/tasks")
    async def create_task(body: CreateTaskRequest) -> Dict[str, Any]:
        task_name = body.name.strip()
        if not task_name:
            raise HTTPException(status_code=400, detail="任务名称不能为空")

        raw_video_ids: List[str] = []
        if body.video_ids:
            raw_video_ids.extend(body.video_ids)
        elif body.video_id:
            raw_video_ids.append(body.video_id)

        # Deduplicate while preserving order
        seen_vids = set()
        video_ids: List[str] = []
        for vid in raw_video_ids:
            vid_clean = vid.strip()
            if vid_clean and vid_clean not in seen_vids:
                seen_vids.add(vid_clean)
                video_ids.append(vid_clean)

        if not video_ids:
            raise HTTPException(status_code=400, detail="请至少选择 1 个教学视频")

        videos: List[Dict[str, Any]] = []
        for vid in video_ids:
            video = db.get_video(vid)
            if not video:
                raise HTTPException(
                    status_code=404, detail=f"所选视频不存在 ({vid})，请重新上传或选择"
                )
            if not Path(video["file_path"]).is_file():
                raise HTTPException(
                    status_code=404,
                    detail=f"源视频文件已不存在: {video['file_path']}",
                )
            videos.append(video)

        cleaned_students: List[StudentEntry] = []
        seen = set()
        for stu in body.students:
            name = stu.name.strip()
            phone = stu.phone.strip()
            if not name or not phone:
                continue
            key = (name, phone)
            if key in seen:
                continue
            seen.add(key)
            cleaned_students.append(StudentEntry(name=name, phone=phone))

        if not cleaned_students:
            raise HTTPException(status_code=400, detail="请至少填写一位有效的学员姓名和手机号")

        task_id = uuid.uuid4().hex[:12]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_task_name = sanitize_filename(task_name, fallback="task", max_len=45)
        task_output_dir = outputs_dir / f"{stamp}_{safe_task_name}_{task_id[:6]}"
        task_output_dir.mkdir(parents=True, exist_ok=True)

        resolved_encoder = resolve_encoder(body.encoder)
        resolved_mode = resolve_watermark_mode(body.position_mode)
        requested_speed = round(float(body.speed_factor), 2)
        if requested_speed not in ALLOWED_SPEED_FACTORS:
            raise HTTPException(
                status_code=400,
                detail="不支持的视频倍速，仅支持 1 / 1.3 / 1.5 / 1.8 / 2 倍速",
            )
        resolved_speed = resolve_speed_factor(requested_speed)

        planned_outputs = build_multi_item_outputs(
            task_output_dir, cleaned_students, videos
        )

        first_video = videos[0]
        total_duration = round(sum(float(v.get("duration") or 0) for v in videos), 2)
        source_display_name = (
            first_video["filename"]
            if len(videos) == 1
            else f"{first_video['filename']} 等 {len(videos)} 个视频"
        )

        task_record = {
            "id": task_id,
            "name": task_name,
            "video_id": first_video["id"],
            "source_path": first_video["file_path"],
            "source_filename": source_display_name,
            "video_count": len(videos),
            "video_duration": total_duration,
            "video_width": first_video["width"],
            "video_height": first_video["height"],
            "encoder": resolved_encoder,
            "position_mode": resolved_mode,
            "speed_factor": resolved_speed,
            "status": "pending",
            "output_dir": str(task_output_dir),
            "created_at": utc_now_iso(),
            "started_at": None,
            "finished_at": None,
        }

        item_records: List[Dict[str, Any]] = []
        for idx, (stu, video, out_name, out_path) in enumerate(planned_outputs, start=1):
            item_id = uuid.uuid4().hex[:12]
            item_records.append(
                {
                    "id": item_id,
                    "task_id": task_id,
                    "seq": idx,
                    "video_id": video["id"],
                    "source_path": video["file_path"],
                    "source_filename": video["filename"],
                    "video_duration": video["duration"],
                    "video_width": video["width"],
                    "video_height": video["height"],
                    "student_name": stu.name,
                    "student_phone": stu.phone,
                    "watermark_text": stu.watermark_text,
                    "status": "pending",
                    "progress": 0.0,
                    "speed": "",
                    "output_filename": out_name,
                    "output_path": str(out_path),
                    "error_message": "",
                    "started_at": None,
                    "finished_at": None,
                }
            )

        db.create_task(task_record, item_records)
        started = manager.submit_task(task_id)
        return started or db.get_task_with_items(task_id)  # type: ignore[return-value]

    @app.get("/api/tasks")
    async def list_tasks(
        page: int = Query(1, ge=1),
        page_size: int = Query(5, ge=1, le=50),
        status: str = Query("all"),
    ) -> Dict[str, Any]:
        return db.list_tasks_paginated(
            page=page, page_size=page_size, status_filter=status
        )

    @app.get("/api/tasks/{task_id}")
    async def get_task(task_id: str) -> Dict[str, Any]:
        task = db.get_task_with_items(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        return task

    @app.get("/api/tasks/{task_id}/events")
    async def task_events(task_id: str, request: Request) -> StreamingResponse:
        # Subscribe BEFORE reading initial snapshot so we never miss a fast state transition
        loop = asyncio.get_running_loop()
        queue = manager.subscribe(task_id, loop)
        initial = db.get_task_with_items(task_id)
        if not initial:
            manager.unsubscribe(task_id, queue)
            raise HTTPException(status_code=404, detail="任务不存在")

        async def event_stream():
            try:
                yield f"data: {json.dumps(initial, ensure_ascii=False)}\n\n"
                if initial["status"] not in ("pending", "running"):
                    return
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=10.0)
                        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                        if payload.get("status") not in ("pending", "running"):
                            break
                    except asyncio.TimeoutError:
                        latest = db.get_task_with_items(task_id)
                        if latest and latest["status"] not in ("pending", "running"):
                            yield f"data: {json.dumps(latest, ensure_ascii=False)}\n\n"
                            break
                        yield ": keepalive\n\n"
            finally:
                manager.unsubscribe(task_id, queue)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel_task(task_id: str) -> Dict[str, Any]:
        updated = manager.cancel_task(task_id)
        if not updated:
            raise HTTPException(status_code=404, detail="任务不存在")
        return updated

    @app.post("/api/tasks/{task_id}/retry")
    async def retry_task(task_id: str) -> Dict[str, Any]:
        updated = manager.retry_task(task_id)
        if not updated:
            raise HTTPException(status_code=404, detail="任务不存在")
        return updated

    @app.post("/api/tasks/{task_id}/open-folder")
    async def open_task_folder(task_id: str) -> Dict[str, Any]:
        task = db.get_task_with_items(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        folder = Path(task["output_dir"])
        if task.get("outputs_cleaned") or not folder.is_dir():
            raise HTTPException(status_code=404, detail="该任务的输出视频已清理，目录不存在")
        try:
            _open_folder_on_host(folder)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"无法打开目录: {exc}")
        return {"ok": True, "path": str(folder)}

    @app.post("/api/tasks/{task_id}/clean-outputs")
    async def clean_task_outputs(task_id: str) -> Dict[str, Any]:
        task = db.get_task_with_items(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task["status"] in ("pending", "running"):
            raise HTTPException(status_code=409, detail="任务仍在执行中，请等待完成或先取消后再清理")

        task_dir = Path(task["output_dir"]).resolve()
        root_outputs = outputs_dir.resolve()
        if root_outputs not in task_dir.parents:
            raise HTTPException(status_code=400, detail="输出目录路径校验失败，拒绝删除")

        removed_files = 0
        freed_bytes = 0
        if task_dir.exists():
            for child in task_dir.rglob("*"):
                if child.is_file():
                    removed_files += 1
                    try:
                        freed_bytes += child.stat().st_size
                    except OSError:
                        pass
            try:
                await asyncio.to_thread(shutil.rmtree, task_dir)
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"清理输出目录失败: {exc}")

        updated = db.mark_task_cleaned(task_id)
        return {
            "ok": True,
            "removed_files": removed_files,
            "freed_bytes": freed_bytes,
            "task": updated,
        }

    @app.get("/api/items/{item_id}/download")
    async def download_item(item_id: str) -> FileResponse:
        item = db.get_item(item_id)
        if not item:
            raise HTTPException(status_code=404, detail="任务子项不存在")
        file_path = Path(item["output_path"])
        if item["status"] != "completed" or not file_path.is_file():
            raise HTTPException(status_code=404, detail="成品视频尚未生成或已清理")
        return FileResponse(
            path=str(file_path),
            filename=item["output_filename"],
            media_type="video/mp4",
        )

    return app


app = create_app()
