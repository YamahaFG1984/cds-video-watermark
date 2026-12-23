"""Backward-compatible helper entry point wrapping app.core.watermark_engine."""

from app.core.watermark_engine import WatermarkStyle, burn_watermark, make_watermark as _make_watermark

FONT = "/System/Library/Fonts/STHeiti Medium.ttc"


def make_watermark(text, path):
    _make_watermark(text, path, style=WatermarkStyle())


def burn(src, wm, out, encoder="libx264"):
    burn_watermark(src, wm, out, encoder=encoder, style=WatermarkStyle())
