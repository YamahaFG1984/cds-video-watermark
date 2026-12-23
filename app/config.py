from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path
from typing import List, Set

BASE_DIR = Path(__file__).resolve().parent.parent
BIN_DIR = BASE_DIR / "bin"
DATA_DIR = Path(os.environ.get("WATERMARK_DATA_DIR", str(BASE_DIR / "data")))
UPLOADS_DIR = DATA_DIR / "uploads"
OUTPUTS_DIR = DATA_DIR / "outputs"
TMP_DIR = DATA_DIR / "tmp"
DB_PATH = DATA_DIR / "app.db"

MAX_WORKERS = max(1, int(os.environ.get("WATERMARK_MAX_WORKERS", "2")))
HOST = os.environ.get("WATERMARK_HOST", "127.0.0.1")
PORT = int(os.environ.get("WATERMARK_PORT", "8000"))

VIDEO_EXTENSIONS: Set[str] = {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm"}

FONT_CANDIDATES: List[str] = [
    # macOS Chinese fonts
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    # Windows Chinese fonts
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyh.ttf",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\Deng.ttf",
    # Linux fallback
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]


def ensure_data_dirs() -> None:
    for directory in (DATA_DIR, UPLOADS_DIR, OUTPUTS_DIR, TMP_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def resolve_ffmpeg_binary(name: str) -> str:
    """Resolve ffmpeg/ffprobe binary, preferring bundled bin/ directory before system PATH."""
    env_key = f"WATERMARK_{name.upper()}"
    env_path = os.environ.get(env_key)
    if env_path and Path(env_path).is_file():
        return env_path

    is_win = platform.system() == "Windows"
    candidates = (
        [BIN_DIR / f"{name}.exe", BIN_DIR / name]
        if is_win
        else [BIN_DIR / name, BIN_DIR / f"{name}.exe"]
    )
    for cand in candidates:
        if cand.is_file():
            return str(cand)

    found = shutil.which(name)
    if found:
        return found
    return name


def resolve_font_path() -> str:
    env_font = os.environ.get("WATERMARK_FONT")
    if env_font and Path(env_font).is_file():
        return env_font

    # Check optional project-bundled fonts directory first (useful for portable deployment)
    bundled_fonts_dir = BASE_DIR / "fonts"
    if bundled_fonts_dir.is_dir():
        for ext in ("*.ttc", "*.ttf", "*.otf"):
            for font_file in sorted(bundled_fonts_dir.glob(ext)):
                if font_file.is_file():
                    return str(font_file)

    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate

    # Windows per-user installed fonts directory
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        user_fonts = Path(local_app_data) / "Microsoft" / "Windows" / "Fonts"
        if user_fonts.is_dir():
            for name in ("msyh.ttc", "msyh.ttf", "simhei.ttf", "NotoSansSC-Regular.otf"):
                p = user_fonts / name
                if p.is_file():
                    return str(p)

    raise FileNotFoundError(
        "未找到可用的中文字体，请将中文字体放入 fonts/ 目录或通过环境变量 WATERMARK_FONT 指定字体路径。"
    )
