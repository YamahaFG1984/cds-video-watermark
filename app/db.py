from __future__ import annotations

import math
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS videos (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    duration REAL NOT NULL DEFAULT 0,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    fps REAL NOT NULL DEFAULT 0,
                    bitrate INTEGER NOT NULL DEFAULT 0,
                    video_codec TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    source_filename TEXT NOT NULL,
                    video_count INTEGER NOT NULL DEFAULT 1,
                    video_duration REAL NOT NULL DEFAULT 0,
                    video_width INTEGER NOT NULL DEFAULT 0,
                    video_height INTEGER NOT NULL DEFAULT 0,
                    encoder TEXT NOT NULL DEFAULT 'auto',
                    position_mode TEXT NOT NULL DEFAULT 'floating',
                    speed_factor REAL NOT NULL DEFAULT 1.0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    output_dir TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    cleaned_at TEXT
                );

                CREATE TABLE IF NOT EXISTS task_items (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    video_id TEXT NOT NULL DEFAULT '',
                    source_path TEXT NOT NULL DEFAULT '',
                    source_filename TEXT NOT NULL DEFAULT '',
                    video_duration REAL NOT NULL DEFAULT 0,
                    video_width INTEGER NOT NULL DEFAULT 0,
                    video_height INTEGER NOT NULL DEFAULT 0,
                    student_name TEXT NOT NULL,
                    student_phone TEXT NOT NULL,
                    watermark_text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    progress REAL NOT NULL DEFAULT 0,
                    speed TEXT NOT NULL DEFAULT '',
                    output_filename TEXT NOT NULL,
                    output_path TEXT NOT NULL,
                    error_message TEXT NOT NULL DEFAULT '',
                    started_at TEXT,
                    finished_at TEXT,
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_task_items_task_id ON task_items(task_id);
                """
            )
            # Idempotent migrations for existing SQLite databases
            task_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
            }
            if "cleaned_at" not in task_cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN cleaned_at TEXT")
            if "video_count" not in task_cols:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN video_count INTEGER NOT NULL DEFAULT 1"
                )
            if "speed_factor" not in task_cols:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN speed_factor REAL NOT NULL DEFAULT 1.0"
                )

            item_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(task_items)").fetchall()
            }
            item_migrations = [
                ("video_id", "TEXT NOT NULL DEFAULT ''"),
                ("source_path", "TEXT NOT NULL DEFAULT ''"),
                ("source_filename", "TEXT NOT NULL DEFAULT ''"),
                ("video_duration", "REAL NOT NULL DEFAULT 0"),
                ("video_width", "INTEGER NOT NULL DEFAULT 0"),
                ("video_height", "INTEGER NOT NULL DEFAULT 0"),
            ]
            for col_name, col_def in item_migrations:
                if col_name not in item_cols:
                    conn.execute(
                        f"ALTER TABLE task_items ADD COLUMN {col_name} {col_def}"
                    )

    def create_video(self, video: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO videos (
                    id, filename, file_path, source_type, size_bytes,
                    duration, width, height, fps, bitrate, video_codec, created_at
                ) VALUES (
                    :id, :filename, :file_path, :source_type, :size_bytes,
                    :duration, :width, :height, :fps, :bitrate, :video_codec, :created_at
                )
                """,
                video,
            )
        return video

    def get_video(self, video_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM videos WHERE id = ?", (video_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_video_by_path(self, file_path: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM videos WHERE file_path = ? ORDER BY created_at DESC LIMIT 1",
                (file_path,),
            ).fetchone()
            return dict(row) if row else None

    def list_recent_videos(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM videos ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def create_task(
        self, task: Dict[str, Any], items: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        task_payload = {"video_count": 1, "speed_factor": 1.0, **task}
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    id, name, video_id, source_path, source_filename, video_count,
                    video_duration, video_width, video_height, encoder,
                    position_mode, speed_factor, status, output_dir, created_at, started_at, finished_at
                ) VALUES (
                    :id, :name, :video_id, :source_path, :source_filename, :video_count,
                    :video_duration, :video_width, :video_height, :encoder,
                    :position_mode, :speed_factor, :status, :output_dir, :created_at, :started_at, :finished_at
                )
                """,
                task_payload,
            )
            conn.executemany(
                """
                INSERT INTO task_items (
                    id, task_id, seq, video_id, source_path, source_filename,
                    video_duration, video_width, video_height,
                    student_name, student_phone, watermark_text,
                    status, progress, speed, output_filename, output_path,
                    error_message, started_at, finished_at
                ) VALUES (
                    :id, :task_id, :seq, :video_id, :source_path, :source_filename,
                    :video_duration, :video_width, :video_height,
                    :student_name, :student_phone, :watermark_text,
                    :status, :progress, :speed, :output_filename, :output_path,
                    :error_message, :started_at, :finished_at
                )
                """,
                items,
            )
        return self.get_task_with_items(task["id"])  # type: ignore[return-value]

    def get_task_with_items(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            task_row = conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if not task_row:
                return None
            item_rows = conn.execute(
                "SELECT * FROM task_items WHERE task_id = ? ORDER BY seq ASC",
                (task_id,),
            ).fetchall()
            return self._assemble_task(dict(task_row), [dict(r) for r in item_rows])

    def list_tasks(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            task_rows = conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            tasks: List[Dict[str, Any]] = []
            for t in task_rows:
                t_dict = dict(t)
                item_rows = conn.execute(
                    "SELECT * FROM task_items WHERE task_id = ? ORDER BY seq ASC",
                    (t_dict["id"],),
                ).fetchall()
                tasks.append(self._assemble_task(t_dict, [dict(r) for r in item_rows]))
            return tasks

    def list_tasks_paginated(
        self,
        page: int = 1,
        page_size: int = 5,
        status_filter: str = "all",
    ) -> Dict[str, Any]:
        page = max(1, int(page))
        page_size = max(1, min(50, int(page_size)))

        where_clause = ""
        if status_filter == "active":
            where_clause = "WHERE status IN ('pending', 'running')"
        elif status_filter == "completed":
            where_clause = "WHERE status = 'completed'"
        elif status_filter == "failed":
            where_clause = "WHERE status IN ('failed', 'partial_failed', 'cancelled')"
        else:
            status_filter = "all"

        with self._lock, self._connect() as conn:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM tasks {where_clause}"
                ).fetchone()["cnt"]
            )
            total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
            if page > total_pages:
                page = total_pages
            offset = (page - 1) * page_size

            task_rows = conn.execute(
                f"SELECT * FROM tasks {where_clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()

            tasks: List[Dict[str, Any]] = []
            for t in task_rows:
                t_dict = dict(t)
                item_rows = conn.execute(
                    "SELECT * FROM task_items WHERE task_id = ? ORDER BY seq ASC",
                    (t_dict["id"],),
                ).fetchall()
                tasks.append(self._assemble_task(t_dict, [dict(r) for r in item_rows]))

        return {
            "items": tasks,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "status_filter": status_filter,
        }

    def get_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM task_items WHERE id = ?", (item_id,)
            ).fetchone()
            return dict(row) if row else None

    def update_item(
        self,
        item_id: str,
        *,
        status: Optional[str] = None,
        progress: Optional[float] = None,
        speed: Optional[str] = None,
        error_message: Optional[str] = None,
        started_at: Optional[str] = None,
        finished_at: Optional[str] = None,
    ) -> None:
        fields: List[str] = []
        values: List[Any] = []
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if progress is not None:
            fields.append("progress = ?")
            values.append(round(float(progress), 1))
        if speed is not None:
            fields.append("speed = ?")
            values.append(speed)
        if error_message is not None:
            fields.append("error_message = ?")
            values.append(error_message)
        if started_at is not None:
            fields.append("started_at = ?")
            values.append(started_at)
        if finished_at is not None:
            fields.append("finished_at = ?")
            values.append(finished_at)

        if not fields:
            return
        values.append(item_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE task_items SET {', '.join(fields)} WHERE id = ?",
                values,
            )

    def reset_failed_items_for_retry(self, task_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM task_items
                WHERE task_id = ? AND status IN ('failed', 'cancelled')
                ORDER BY seq ASC
                """,
                (task_id,),
            ).fetchall()
            items = [dict(r) for r in rows]
            if not items:
                return []
            conn.execute(
                """
                UPDATE task_items
                SET status = 'pending', progress = 0, speed = '',
                    error_message = '', started_at = NULL, finished_at = NULL
                WHERE task_id = ? AND status IN ('failed', 'cancelled')
                """,
                (task_id,),
            )
            conn.execute(
                """
                UPDATE tasks
                SET status = 'running', finished_at = NULL
                WHERE id = ?
                """,
                (task_id,),
            )
            return items

    def update_task_status(
        self,
        task_id: str,
        status: str,
        *,
        started_at: Optional[str] = None,
        finished_at: Optional[str] = None,
    ) -> None:
        fields = ["status = ?"]
        values: List[Any] = [status]
        if started_at is not None:
            fields.append("started_at = ?")
            values.append(started_at)
        if finished_at is not None:
            fields.append("finished_at = ?")
            values.append(finished_at)
        values.append(task_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?",
                values,
            )

    def recompute_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            task_row = conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if not task_row:
                return None
            item_rows = conn.execute(
                "SELECT * FROM task_items WHERE task_id = ? ORDER BY seq ASC",
                (task_id,),
            ).fetchall()
            items = [dict(r) for r in item_rows]
            statuses = [it["status"] for it in items]

            now = utc_now_iso()
            if any(s == "running" for s in statuses):
                new_status = "running"
                finished_at = None
            elif any(s == "pending" for s in statuses):
                new_status = (
                    "running" if any(s != "pending" for s in statuses) else "pending"
                )
                finished_at = None
            else:
                finished_at = now
                if all(s == "completed" for s in statuses):
                    new_status = "completed"
                elif all(s == "cancelled" for s in statuses):
                    new_status = "cancelled"
                elif any(s == "completed" for s in statuses):
                    new_status = "partial_failed"
                elif any(s == "cancelled" for s in statuses) and not any(
                    s == "failed" for s in statuses
                ):
                    new_status = "cancelled"
                else:
                    new_status = "failed"

            conn.execute(
                "UPDATE tasks SET status = ?, finished_at = ? WHERE id = ?",
                (new_status, finished_at, task_id),
            )
            task_dict = dict(task_row)
            task_dict["status"] = new_status
            task_dict["finished_at"] = finished_at
            return self._assemble_task(task_dict, items)

    def recover_interrupted_tasks(self) -> None:
        """Mark tasks/items left in running/pending state from a previous crash as failed."""
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE task_items
                SET status = 'failed',
                    error_message = '服务重启导致任务中断，可点击重试继续处理',
                    finished_at = ?
                WHERE status IN ('running', 'pending')
                """,
                (now,),
            )
            task_ids = [
                row["id"]
                for row in conn.execute(
                    "SELECT id FROM tasks WHERE status IN ('running', 'pending')"
                ).fetchall()
            ]
        for tid in task_ids:
            self.recompute_task_status(tid)

    def mark_task_cleaned(self, task_id: str) -> Optional[Dict[str, Any]]:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET cleaned_at = ? WHERE id = ?",
                (now, task_id),
            )
        return self.get_task_with_items(task_id)

    @staticmethod
    def _assemble_task(
        task: Dict[str, Any], items: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        total = len(items)
        completed = sum(1 for it in items if it["status"] == "completed")
        failed = sum(1 for it in items if it["status"] == "failed")
        cancelled = sum(1 for it in items if it["status"] == "cancelled")
        running = sum(1 for it in items if it["status"] == "running")
        overall_progress = (
            round(sum(float(it["progress"]) for it in items) / total, 1)
            if total > 0
            else 0.0
        )

        existing_output_files = 0
        output_size_bytes = 0
        distinct_students = set()
        distinct_videos = set()

        for it in items:
            # Backward compatibility for legacy rows created before per-item video columns
            if not it.get("source_path"):
                it["source_path"] = task.get("source_path", "")
            if not it.get("source_filename"):
                it["source_filename"] = task.get("source_filename", "")
            if not it.get("video_duration"):
                it["video_duration"] = task.get("video_duration", 0)
            if not it.get("video_id"):
                it["video_id"] = task.get("video_id", "")

            distinct_students.add((it["student_name"], it["student_phone"]))
            distinct_videos.add(it["video_id"] or it["source_path"])

            out_p = Path(it["output_path"])
            exists = out_p.is_file()
            it["output_exists"] = exists
            if exists:
                existing_output_files += 1
                try:
                    output_size_bytes += out_p.stat().st_size
                except OSError:
                    pass

        output_dir_exists = Path(task["output_dir"]).is_dir()
        video_count = max(int(task.get("video_count") or 1), len(distinct_videos) or 1)

        task["video_count"] = video_count
        task["speed_factor"] = float(task.get("speed_factor") or 1.0)
        task["items"] = items
        task["outputs_cleaned"] = bool(task.get("cleaned_at"))
        task["summary"] = {
            "total": total,
            "video_count": video_count,
            "student_count": len(distinct_students),
            "completed": completed,
            "failed": failed,
            "cancelled": cancelled,
            "running": running,
            "overall_progress": overall_progress,
            "existing_output_files": existing_output_files,
            "output_size_bytes": output_size_bytes,
            "output_dir_exists": output_dir_exists,
        }
        return task
