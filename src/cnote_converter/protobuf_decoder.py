"""Zero-dependency Protobuf wire decoder for CollaNote _dkDrawing payloads."""

from __future__ import annotations

import struct

from cnote_converter.models import ColorRGBA, InkStroke, StrokePoint


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
    raise ValueError("Truncated varint in _dkDrawing protobuf stream")


def _iter_fields(buf: bytes):
    pos = 0
    length = len(buf)
    while pos < length:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            val, pos = _read_varint(buf, pos)
            yield field_num, wire_type, val
        elif wire_type == 1:
            if pos + 8 > length:
                raise ValueError("Truncated 64-bit field in protobuf stream")
            raw = buf[pos : pos + 8]
            pos += 8
            yield field_num, wire_type, raw
        elif wire_type == 2:
            size, pos = _read_varint(buf, pos)
            if pos + size > length:
                raise ValueError("Truncated length-delimited field in protobuf stream")
            raw = buf[pos : pos + size]
            pos += size
            yield field_num, wire_type, raw
        elif wire_type == 5:
            if pos + 4 > length:
                raise ValueError("Truncated 32-bit field in protobuf stream")
            raw = buf[pos : pos + 4]
            pos += 4
            yield field_num, wire_type, raw
        else:
            raise ValueError(f"Unsupported protobuf wire type: {wire_type}")


def _decode_point(buf: bytes) -> StrokePoint:
    x = 0.0
    y = 0.0
    width = 1.5
    timestamp = 0.0
    for fnum, wtype, val in _iter_fields(buf):
        if fnum == 1 and wtype == 5:
            x = struct.unpack("<f", val)[0]
        elif fnum == 2 and wtype == 5:
            y = struct.unpack("<f", val)[0]
        elif fnum == 3 and wtype == 5:
            width = struct.unpack("<f", val)[0]
        elif fnum == 4 and wtype == 1:
            timestamp = struct.unpack("<d", val)[0]
    return StrokePoint(x=x, y=y, width=width, timestamp=timestamp)


def _decode_color(buf: bytes) -> ColorRGBA:
    r, g, b, a = 0.0, 0.0, 0.0, 1.0
    for fnum, wtype, val in _iter_fields(buf):
        if wtype != 5:
            continue
        fval = struct.unpack("<f", val)[0]
        if fnum == 1:
            r = fval
        elif fnum == 2:
            g = fval
        elif fnum == 3:
            b = fval
        elif fnum == 4:
            a = fval
    return ColorRGBA(r=r, g=g, b=b, a=a)


def _decode_style(buf: bytes) -> tuple[float, ColorRGBA, int]:
    width = 1.5
    color = ColorRGBA(0.0, 0.0, 0.0, 1.0)
    ink_type = 1
    for fnum, wtype, val in _iter_fields(buf):
        if fnum == 1 and wtype == 5:
            width = struct.unpack("<f", val)[0]
        elif fnum == 2 and wtype == 2:
            color = _decode_color(val)
        elif fnum == 3 and wtype == 0:
            ink_type = int(val)
    return width, color, ink_type


def _decode_stroke(buf: bytes) -> InkStroke:
    stroke_id = ""
    points: list[StrokePoint] = []
    width = 1.5
    color = ColorRGBA(0.0, 0.0, 0.0, 1.0)
    ink_type = 1
    timestamp = 0.0

    for fnum, wtype, val in _iter_fields(buf):
        if fnum == 1 and wtype == 2:
            stroke_id = val.decode("utf-8", errors="replace")
        elif fnum == 2 and wtype == 2:
            points.append(_decode_point(val))
        elif fnum == 3 and wtype == 2:
            width, color, ink_type = _decode_style(val)
        elif fnum == 4 and wtype == 1:
            timestamp = struct.unpack("<d", val)[0]

    return InkStroke(
        stroke_id=stroke_id,
        points=points,
        width=width,
        color=color,
        ink_type=ink_type,
        timestamp=timestamp,
    )


def decode_dk_drawing(raw_bytes: bytes) -> list[InkStroke]:
    """Decode a single decoded _dkDrawing[i] Protobuf buffer into InkStroke objects."""
    if not raw_bytes:
        return []
    strokes: list[InkStroke] = []
    for fnum, wtype, val in _iter_fields(raw_bytes):
        if fnum == 1 and wtype == 2:
            strokes.append(_decode_stroke(val))
    return strokes
