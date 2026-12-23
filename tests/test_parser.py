from pathlib import Path

from app.core.parser import (
    StudentEntry,
    build_multi_item_outputs,
    build_output_filenames,
    natural_sort_key,
    parse_students_text,
    sanitize_filename,
)


def test_parse_students_various_delimiters_and_headers():
    raw = """
    姓名\t手机号
    张三 13800000001
    李四,13900000002
    王五，13700000003
    赵六\t13600000004
    钱七：13500000005
    13400000006 孙八
    张三 13800000001
    无效行只有一列
    """
    res = parse_students_text(raw)
    assert res.skipped_headers == 1
    assert res.duplicates == 1
    assert len(res.errors) == 1
    assert res.errors[0].raw == "无效行只有一列"
    assert [(s.name, s.phone) for s in res.students] == [
        ("张三", "13800000001"),
        ("李四", "13900000002"),
        ("王五", "13700000003"),
        ("赵六", "13600000004"),
        ("钱七", "13500000005"),
        ("孙八", "13400000006"),
    ]


def test_sanitize_and_unique_filenames():
    assert sanitize_filename("Python/第1课:测试*?<>") == "Python_第1课_测试"
    assert sanitize_filename("   ...  ", fallback="task") == "task"

    students = [
        StudentEntry("张三", "13800000001"),
        StudentEntry("张/三", "13800000001"),
        StudentEntry("张:三", "13800000001"),
    ]
    names = build_output_filenames(students)
    assert names == [
        "张三_13800000001.mp4",
        "张_三_13800000001.mp4",
        "张_三_13800000001_2.mp4",
    ]


def test_windows_reserved_names_natural_sort_and_multi_outputs(tmp_path: Path):
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("nul") == "_nul"

    items = ["10_end.mp4", "2_mid.mp4", "1_start.mp4"]
    assert sorted(items, key=natural_sort_key) == [
        "1_start.mp4",
        "2_mid.mp4",
        "10_end.mp4",
    ]

    students = [StudentEntry("张三", "13800000001")]
    videos = [
        {"id": "v1", "filename": "01_入门.mp4"},
        {"id": "v2", "filename": "02_进阶.mp4"},
    ]
    planned = build_multi_item_outputs(tmp_path, students, videos)
    assert len(planned) == 2
    assert planned[0][3] == tmp_path / "张三_13800000001" / "01_入门_张三_13800000001.mp4"
    assert planned[1][3] == tmp_path / "张三_13800000001" / "02_进阶_张三_13800000001.mp4"
