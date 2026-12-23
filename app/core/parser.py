from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple, Union

_SPLIT_RE = re.compile(r"[\t,，;；|｜/]+|\s+")
_PHONE_LIKE_RE = re.compile(r"^[\d\-+()]{5,20}$")
_INVALID_FILENAME_CHARS_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')
_NATURAL_NUM_RE = re.compile(r"(\d+)")
_WINDOWS_RESERVED_NAMES = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
_HEADER_KEYWORDS = {
    "姓名",
    "学员",
    "学员姓名",
    "学生姓名",
    "名字",
    "name",
    "student",
    "手机",
    "手机号",
    "电话",
    "联系电话",
    "联系方式",
    "phone",
    "mobile",
    "tel",
}


@dataclass
class StudentEntry:
    name: str
    phone: str

    @property
    def watermark_text(self) -> str:
        return f"{self.name} {self.phone}".strip()


@dataclass
class ParseErrorItem:
    line_no: int
    raw: str
    reason: str


@dataclass
class ParseResult:
    students: List[StudentEntry] = field(default_factory=list)
    errors: List[ParseErrorItem] = field(default_factory=list)
    duplicates: int = 0
    skipped_headers: int = 0


def _is_header_line(tokens: List[str]) -> bool:
    lowered = [t.strip().lower() for t in tokens if t.strip()]
    if len(lowered) < 2:
        return False
    return all(tok in _HEADER_KEYWORDS for tok in lowered[:2])


def parse_students_text(raw_text: str) -> ParseResult:
    """Parse multi-line student text into structured StudentEntry list.

    Supports space, tab (Excel/Feishu copy-paste), comma, Chinese comma, colon, dash separators.
    Automatically skips empty lines and header rows, deduplicates identical entries,
    and reports malformed lines with line numbers.
    """
    result = ParseResult()
    seen: Set[Tuple[str, str]] = set()

    for idx, raw_line in enumerate(raw_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue

        normalized = re.sub(r"[：:]", " ", line)
        normalized = re.sub(r"\s+[-—–]\s+", " ", normalized)
        tokens = [t.strip() for t in _SPLIT_RE.split(normalized) if t.strip()]

        if _is_header_line(tokens):
            result.skipped_headers += 1
            continue

        if len(tokens) < 2:
            result.errors.append(
                ParseErrorItem(
                    line_no=idx,
                    raw=line,
                    reason="需要同时包含姓名和手机号（可用空格、Tab 或逗号分隔）",
                )
            )
            continue

        if _PHONE_LIKE_RE.match(tokens[-1]):
            phone = tokens[-1]
            name = " ".join(tokens[:-1]).strip()
        elif _PHONE_LIKE_RE.match(tokens[0]):
            phone = tokens[0]
            name = " ".join(tokens[1:]).strip()
        elif len(tokens) == 2:
            name, phone = tokens[0], tokens[1]
        else:
            result.errors.append(
                ParseErrorItem(
                    line_no=idx,
                    raw=line,
                    reason="无法识别手机号字段，请检查分隔格式（示例：张三 13800000000）",
                )
            )
            continue

        if not name or not phone:
            result.errors.append(
                ParseErrorItem(line_no=idx, raw=line, reason="姓名和手机号均不能为空")
            )
            continue

        key = (name, phone)
        if key in seen:
            result.duplicates += 1
            continue
        seen.add(key)
        result.students.append(StudentEntry(name=name, phone=phone))

    return result


def natural_sort_key(text: str) -> List[Union[int, str]]:
    """Sort strings containing numbers in human order (e.g. Lesson 2 before Lesson 10)."""
    parts = _NATURAL_NUM_RE.split(text.lower())
    return [int(p) if p.isdigit() else p for p in parts]


def sanitize_filename(text: str, fallback: str = "untitled", max_len: int = 80) -> str:
    """Convert arbitrary user text into a safe cross-platform (macOS/Windows) filename/dirname."""
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", text.strip())
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned)
    cleaned = cleaned.strip("._ ")
    if not cleaned:
        return fallback
    cleaned = cleaned[:max_len].rstrip("._ ")
    if not cleaned:
        return fallback
    if cleaned.lower() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def build_output_filenames(students: List[StudentEntry]) -> List[str]:
    """Generate unique .mp4 output filenames for a single-video task."""
    counts: Dict[str, int] = {}
    filenames: List[str] = []
    for stu in students:
        base = sanitize_filename(f"{stu.name}_{stu.phone}", fallback="student", max_len=60)
        counts[base] = counts.get(base, 0) + 1
        if counts[base] == 1:
            filenames.append(f"{base}.mp4")
        else:
            filenames.append(f"{base}_{counts[base]}.mp4")
    return filenames


def build_multi_item_outputs(
    task_output_dir: Path,
    students: List[StudentEntry],
    videos: List[Dict[str, Any]],
) -> List[Tuple[StudentEntry, Dict[str, Any], str, Path]]:
    """Plan (student, video, output_filename, output_path) for M videos x N students.

    - Single video (M == 1): flat layout under task_output_dir/<student>_<phone>.mp4
    - Multiple videos (M > 1): grouped by student subdirectory
      task_output_dir/<student>_<phone>/<video_stem>_<student>_<phone>.mp4
    """
    planned: List[Tuple[StudentEntry, Dict[str, Any], str, Path]] = []

    if len(videos) == 1:
        video = videos[0]
        filenames = build_output_filenames(students)
        for stu, fname in zip(students, filenames):
            planned.append((stu, video, fname, task_output_dir / fname))
        return planned

    # Multiple videos: organize into per-student subdirectories so delivery never mixes students
    folder_counts: Dict[str, int] = {}
    for stu in students:
        stu_base = sanitize_filename(
            f"{stu.name}_{stu.phone}", fallback="student", max_len=40
        )
        folder_counts[stu_base] = folder_counts.get(stu_base, 0) + 1
        stu_dir_name = (
            stu_base
            if folder_counts[stu_base] == 1
            else f"{stu_base}_{folder_counts[stu_base]}"
        )
        stu_dir = task_output_dir / stu_dir_name

        file_counts: Dict[str, int] = {}
        for video in videos:
            vid_stem = sanitize_filename(
                Path(str(video["filename"])).stem, fallback="video", max_len=50
            )
            file_base = f"{vid_stem}_{stu_base}"
            file_counts[file_base] = file_counts.get(file_base, 0) + 1
            fname = (
                f"{file_base}.mp4"
                if file_counts[file_base] == 1
                else f"{file_base}_{file_counts[file_base]}.mp4"
            )
            planned.append((stu, video, fname, stu_dir / fname))

    return planned
