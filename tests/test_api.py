import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _create_sample_mp4(dest: Path, duration_sec: int = 2) -> Path:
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
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(dest),
    ]
    subprocess.run(cmd, check=True)
    return dest


def test_full_api_workflow(tmp_path: Path):
    sample_video = _create_sample_mp4(tmp_path / "lesson1.mp4", duration_sec=2)
    data_dir = tmp_path / "data"
    app = create_app(data_dir=data_dir, max_workers=2)

    with TestClient(app) as client:
        # 1. Homepage & system info
        r = client.get("/")
        assert r.status_code == 200
        assert "教学视频批量水印工具" in r.text

        sys_info = client.get("/api/system/info").json()
        assert len(sys_info["encoders"]) >= 1
        default_enc = sys_info["default_encoder"]

        # 2. Stream upload video
        upload_resp = client.post(
            "/api/videos/upload-stream?filename=lesson1.mp4",
            content=sample_video.read_bytes(),
            headers={"Content-Type": "application/octet-stream"},
        )
        assert upload_resp.status_code == 200
        video = upload_resp.json()
        assert video["filename"] == "lesson1.mp4"
        assert video["width"] == 640

        # 3. Parse pasted students
        parse_resp = client.post(
            "/api/students/parse",
            json={"text": "姓名 手机号\n张三 13800000001\n李四,13900000002"},
        )
        assert parse_resp.status_code == 200
        parsed = parse_resp.json()
        assert len(parsed["students"]) == 2
        assert parsed["skipped_headers"] == 1

        # 4. Create task
        create_resp = client.post(
            "/api/tasks",
            json={
                "name": "测试课程批次",
                "video_id": video["id"],
                "students": parsed["students"],
                "encoder": default_enc,
            },
        )
        assert create_resp.status_code == 200
        task = create_resp.json()
        task_id = task["id"]
        assert task["summary"]["total"] == 2

        # 5. Poll until finished
        deadline = time.time() + 30
        final_task = task
        while time.time() < deadline:
            final_task = client.get(f"/api/tasks/{task_id}").json()
            if final_task["status"] not in ("pending", "running"):
                break
            time.sleep(0.25)

        assert final_task["status"] == "completed", final_task
        assert final_task["summary"]["completed"] == 2
        assert final_task["summary"]["overall_progress"] == 100.0

        # 6. Verify output files and download endpoint
        for item in final_task["items"]:
            assert Path(item["output_path"]).is_file()
            dl = client.get(f"/api/items/{item['id']}/download")
            assert dl.status_code == 200
            assert len(dl.content) > 1000

        assert final_task["summary"]["existing_output_files"] == 2
        assert final_task["summary"]["output_size_bytes"] > 1000

        # 7. Clean task outputs and verify files deleted while history preserved
        clean_resp = client.post(f"/api/tasks/{task_id}/clean-outputs")
        assert clean_resp.status_code == 200
        clean_data = clean_resp.json()
        assert clean_data["removed_files"] == 2
        assert clean_data["freed_bytes"] > 1000
        assert clean_data["task"]["outputs_cleaned"] is True
        assert clean_data["task"]["summary"]["existing_output_files"] == 0
        assert not Path(final_task["output_dir"]).exists()
        assert client.get(f"/api/items/{final_task['items'][0]['id']}/download").status_code == 404
        assert client.post(f"/api/tasks/{task_id}/open-folder").status_code == 404

        # 8. Verify local video registration too
        local_resp = client.post(
            "/api/videos/local", json={"path": str(sample_video)}
        )
        assert local_resp.status_code == 200
        assert local_resp.json()["source_type"] == "local"


def test_multi_video_single_student_and_folder_scan(tmp_path: Path):
    course_dir = tmp_path / "Blender课程"
    course_dir.mkdir()
    _create_sample_mp4(course_dir / "10_渲染输出.mp4", duration_sec=2)
    _create_sample_mp4(course_dir / "2_基础建模.mp4", duration_sec=2)
    _create_sample_mp4(course_dir / "1_界面介绍.mp4", duration_sec=2)

    data_dir = tmp_path / "data"
    app = create_app(data_dir=data_dir, max_workers=2)

    with TestClient(app) as client:
        # 1. Batch scan entire local folder (should natural-sort 1, 2, 10)
        batch_resp = client.post(
            "/api/videos/local-batch",
            json={"path": str(course_dir), "recursive": False},
        )
        assert batch_resp.status_code == 200, batch_resp.text
        batch_data = batch_resp.json()
        assert batch_data["is_folder"] is True
        filenames = [v["filename"] for v in batch_data["videos"]]
        assert filenames == ["1_界面介绍.mp4", "2_基础建模.mp4", "10_渲染输出.mp4"]

        video_ids = [v["id"] for v in batch_data["videos"]]

        # 2. Create 3 videos x 1 student task using default floating watermark
        create_resp = client.post(
            "/api/tasks",
            json={
                "name": "张三全套课程",
                "video_ids": video_ids,
                "students": [{"name": "张三", "phone": "13800000001"}],
                "encoder": "libx264",
                "position_mode": "floating",
            },
        )
        assert create_resp.status_code == 200, create_resp.text
        task = create_resp.json()
        task_id = task["id"]
        assert task["position_mode"] == "floating"
        assert task["summary"]["video_count"] == 3
        assert task["summary"]["student_count"] == 1
        assert task["summary"]["total"] == 3

        # 3. Wait for completion
        deadline = time.time() + 30
        final_task = task
        while time.time() < deadline:
            final_task = client.get(f"/api/tasks/{task_id}").json()
            if final_task["status"] not in ("pending", "running"):
                break
            time.sleep(0.25)

        assert final_task["status"] == "completed", final_task
        assert final_task["summary"]["completed"] == 3

        # 4. Verify per-student subdirectory structure
        out_root = Path(final_task["output_dir"])
        student_subdir = out_root / "张三_13800000001"
        assert student_subdir.is_dir()
        for item in final_task["items"]:
            p = Path(item["output_path"])
            assert p.is_file()
            assert p.parent == student_subdir

        # 5. Clean outputs removes nested student folders too
        clean_resp = client.post(f"/api/tasks/{task_id}/clean-outputs")
        assert clean_resp.status_code == 200
        assert clean_resp.json()["removed_files"] == 3
        assert not out_root.exists()


def test_task_list_pagination_and_status_filter(tmp_path: Path):
    sample_video = _create_sample_mp4(tmp_path / "clip.mp4", duration_sec=1)
    app = create_app(data_dir=tmp_path / "data", max_workers=2)

    with TestClient(app) as client:
        vid = client.post(
            "/api/videos/local", json={"path": str(sample_video)}
        ).json()["id"]

        created_ids = []
        for idx in range(7):
            resp = client.post(
                "/api/tasks",
                json={
                    "name": f"分页测试任务_{idx + 1}",
                    "video_ids": [vid],
                    "students": [{"name": f"学员{idx + 1}", "phone": f"1380000000{idx}"}],
                    "encoder": "libx264",
                    "position_mode": "floating",
                },
            )
            assert resp.status_code == 200
            created_ids.append(resp.json()["id"])

        # Wait for all 7 tiny tasks to complete
        deadline = time.time() + 40
        while time.time() < deadline:
            page1 = client.get("/api/tasks?page=1&page_size=5&status=completed").json()
            if page1["total"] == 7:
                break
            time.sleep(0.25)

        p1 = client.get("/api/tasks?page=1&page_size=5").json()
        assert p1["total"] == 7
        assert p1["total_pages"] == 2
        assert p1["page"] == 1
        assert len(p1["items"]) == 5

        p2 = client.get("/api/tasks?page=2&page_size=5").json()
        assert p2["total"] == 7
        assert p2["page"] == 2
        assert len(p2["items"]) == 2

        # Out-of-range page clamps cleanly to last page
        p99 = client.get("/api/tasks?page=99&page_size=5").json()
        assert p99["page"] == 2
        assert len(p99["items"]) == 2

        # Status filters
        assert client.get("/api/tasks?status=completed").json()["total"] == 7
        assert client.get("/api/tasks?status=active").json()["total"] == 0
        assert client.get("/api/tasks?status=failed").json()["total"] == 0


def test_task_with_video_speedup_api(tmp_path: Path):
    sample_video = _create_sample_mp4(tmp_path / "speed_src.mp4", duration_sec=4)
    app = create_app(data_dir=tmp_path / "data", max_workers=1)

    with TestClient(app) as client:
        sys_info = client.get("/api/system/info").json()
        assert [opt["value"] for opt in sys_info["speed_options"]] == [
            1.0,
            1.3,
            1.5,
            1.8,
            2.0,
        ]

        vid = client.post(
            "/api/videos/local", json={"path": str(sample_video)}
        ).json()["id"]

        # Invalid speed rejected
        bad = client.post(
            "/api/tasks",
            json={
                "name": "非法倍速",
                "video_ids": [vid],
                "students": [{"name": "张三", "phone": "13800000001"}],
                "speed_factor": 3.0,
            },
        )
        assert bad.status_code == 400

        # Valid 2.0x speed task succeeds and halves video duration
        task = client.post(
            "/api/tasks",
            json={
                "name": "二倍速测试",
                "video_ids": [vid],
                "students": [{"name": "张三", "phone": "13800000001"}],
                "encoder": "libx264",
                "speed_factor": 2.0,
            },
        ).json()
        assert task["speed_factor"] == 2.0

        deadline = time.time() + 30
        final_task = task
        while time.time() < deadline:
            final_task = client.get(f"/api/tasks/{task['id']}").json()
            if final_task["status"] not in ("pending", "running"):
                break
            time.sleep(0.25)

        assert final_task["status"] == "completed", final_task
        from app.core.watermark_engine import probe_video

        out_info = probe_video(final_task["items"][0]["output_path"])
        assert abs(out_info.duration - 2.0) < 0.35
