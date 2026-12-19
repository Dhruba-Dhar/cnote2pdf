"""Decoder for NSKeyedArchiver (bplist00) attStringData in text attachments."""

from __future__ import annotations

import plistlib
from typing import Any

from cnote_converter.models import ColorRGBA, TextSpan

_SYSTEM_COLORS: dict[str, ColorRGBA] = {
    "blackColor": ColorRGBA(0.0, 0.0, 0.0, 1.0),
    "whiteColor": ColorRGBA(1.0, 1.0, 1.0, 1.0),
    "redColor": ColorRGBA(1.0, 0.231, 0.188, 1.0),
    "blueColor": ColorRGBA(0.0, 0.478, 1.0, 1.0),
    "greenColor": ColorRGBA(0.204, 0.780, 0.349, 1.0),
    "yellowColor": ColorRGBA(1.0, 0.800, 0.0, 1.0),
    "orangeColor": ColorRGBA(1.0, 0.584, 0.0, 1.0),
    "purpleColor": ColorRGBA(0.686, 0.322, 0.871, 1.0),
    "grayColor": ColorRGBA(0.557, 0.557, 0.576, 1.0),
    "labelColor": ColorRGBA(0.0, 0.0, 0.0, 1.0),
}


def _resolve(objects: list[Any], val: Any) -> Any:
    if isinstance(val, plistlib.UID):
        idx = val.data
        if 0 <= idx < len(objects):
            return objects[idx]
        return None
    return val


def _decode_color(objects: list[Any], color_obj: Any) -> ColorRGBA | None:
    if not isinstance(color_obj, dict):
        return None

    sys_name = _resolve(objects, color_obj.get("UISystemColorName"))
    if isinstance(sys_name, str) and sys_name in _SYSTEM_COLORS:
        return _SYSTEM_COLORS[sys_name]

    r = color_obj.get("UIRed")
    g = color_obj.get("UIGreen")
    b = color_obj.get("UIBlue")
    a = color_obj.get("UIAlpha", 1.0)
    if isinstance(r, (int, float)) and isinstance(g, (int, float)) and isinstance(b, (int, float)):
        return ColorRGBA(float(r), float(g), float(b), float(a))

    rgb_bytes = _resolve(objects, color_obj.get("NSRGB"))
    if isinstance(rgb_bytes, bytes):
        parts = rgb_bytes.decode("ascii", errors="ignore").strip().split()
        if len(parts) >= 3:
            try:
                vals = [float(p) for p in parts[:4]]
                return ColorRGBA(vals[0], vals[1], vals[2], vals[3] if len(vals) > 3 else 1.0)
            except ValueError:
                pass
    return None


def _decode_font(objects: list[Any], font_obj: Any) -> tuple[str | None, float | None]:
    if not isinstance(font_obj, dict):
        return None, None
    name = _resolve(objects, font_obj.get("UIFontName")) or _resolve(objects, font_obj.get("NSName"))
    size = font_obj.get("UIFontPointSize") or font_obj.get("NSSize")
    return (str(name) if isinstance(name, str) else None), (float(size) if isinstance(size, (int, float)) else None)


def _decode_ns_dict(objects: list[Any], dict_obj: Any) -> dict[str, Any]:
    if not isinstance(dict_obj, dict):
        return {}
    keys = [_resolve(objects, k) for k in dict_obj.get("NS.keys", [])]
    vals = [_resolve(objects, v) for v in dict_obj.get("NS.objects", [])]
    return {str(k): v for k, v in zip(keys, vals) if k is not None}


def decode_att_string_data(raw_bytes: bytes) -> tuple[str, list[TextSpan]]:
    """Decode NSKeyedArchiver bplist00 NSAttributedString into plain text and spans."""
    if not raw_bytes or not raw_bytes.startswith(b"bplist"):
        return "", []

    plist = plistlib.loads(raw_bytes)
    objects: list[Any] = plist.get("$objects", [])
    top = plist.get("$top", {})
    root_obj = _resolve(objects, top.get("root"))
    if not isinstance(root_obj, dict):
        return "", []

    ns_string = _resolve(objects, root_obj.get("NSString"))
    if isinstance(ns_string, dict):
        ns_string = _resolve(objects, ns_string.get("NS.string"))
    full_text = ns_string if isinstance(ns_string, str) else ""
    if not full_text:
        return "", []

    attrs_raw = _resolve(objects, root_obj.get("NSAttributes"))
    attr_dict = _decode_ns_dict(objects, attrs_raw)

    font_name, font_size = _decode_font(objects, attr_dict.get("NSFont"))
    color = _decode_color(objects, attr_dict.get("NSColor"))

    alignment: int | None = None
    pstyle = attr_dict.get("NSParagraphStyle")
    if isinstance(pstyle, dict):
        raw_align = pstyle.get("NSAlignment")
        if isinstance(raw_align, int):
            alignment = raw_align

    span = TextSpan(
        text=full_text,
        font_name=font_name,
        font_size=font_size,
        color=color,
        alignment=alignment,
    )
    return full_text, [span]
