"""Vector PDF editing operations (page management + annotations) using PyMuPDF."""

from __future__ import annotations

import json
from typing import Any

import pymupdf


def _hex_to_rgb(hex_color: str) -> tuple[float, float, float]:
    s = hex_color.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return (0.0, 0.0, 0.0)
    return (
        int(s[0:2], 16) / 255.0,
        int(s[2:4], 16) / 255.0,
        int(s[4:6], 16) / 255.0,
    )


def inspect_pdf_bytes(pdf_bytes: bytes) -> dict[str, Any]:
    """Return page count and per-page dimensions/rotation for a PDF."""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        pages = [
            {
                "index": i,
                "width": round(page.rect.width, 2),
                "height": round(page.rect.height, 2),
                "rotation": page.rotation,
            }
            for i, page in enumerate(doc)
        ]
        return {"page_count": len(doc), "pages": pages}


def render_pdf_page_png(
    pdf_bytes: bytes,
    page_index: int,
    dpi: int = 144,
    extra_rotation: int = 0,
) -> bytes:
    """Render a single PDF page to PNG bytes."""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        if page_index < 0 or page_index >= len(doc):
            raise ValueError(f"Page index {page_index} out of range (0..{len(doc) - 1}).")
        page = doc[page_index]
        if extra_rotation:
            page.set_rotation((page.rotation + extra_rotation) % 360)
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pix.tobytes("png")


def _apply_vector_annotations(
    out_page: pymupdf.Page,
    strokes: list[dict[str, Any]],
    texts: list[dict[str, Any]],
) -> None:
    """Draw normalized [0..1] vector strokes and text annotations onto a PDF page."""
    w = out_page.rect.width
    h = out_page.rect.height

    for st in strokes:
        tool = st.get("tool", "pen")
        color = _hex_to_rgb(st.get("color", "#111827"))
        opacity = float(st.get("opacity", 0.35 if tool == "highlighter" else 1.0))
        width_norm = float(st.get("widthNorm", 0.004))
        stroke_w = max(width_norm * w, 0.8)

        if tool == "rect":
            x0 = float(st.get("x0", 0.0)) * w
            y0 = float(st.get("y0", 0.0)) * h
            x1 = float(st.get("x1", 0.0)) * w
            y1 = float(st.get("y1", 0.0)) * h
            rect = pymupdf.Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            shape = out_page.new_shape()
            shape.draw_rect(rect)
            shape.finish(
                color=color,
                width=stroke_w,
                stroke_opacity=opacity,
                closePath=True,
            )
            shape.commit()
            continue

        pts = st.get("points", [])
        if not pts:
            continue

        shape = out_page.new_shape()
        if len(pts) == 1:
            px, py = float(pts[0][0]) * w, float(pts[0][1]) * h
            shape.draw_circle(pymupdf.Point(px, py), max(stroke_w / 2.0, 0.8))
            shape.finish(color=None, fill=color, fill_opacity=opacity)
            shape.commit()
            continue

        if tool == "line":
            p0 = pymupdf.Point(float(pts[0][0]) * w, float(pts[0][1]) * h)
            p1 = pymupdf.Point(float(pts[-1][0]) * w, float(pts[-1][1]) * h)
            shape.draw_line(p0, p1)
        else:
            p0 = pymupdf.Point(float(pts[0][0]) * w, float(pts[0][1]) * h)
            for p in pts[1:]:
                p1 = pymupdf.Point(float(p[0]) * w, float(p[1]) * h)
                shape.draw_line(p0, p1)
                p0 = p1

        shape.finish(
            color=color,
            width=stroke_w,
            lineCap=0 if tool == "highlighter" else 1,
            lineJoin=1,
            stroke_opacity=opacity,
            closePath=False,
        )
        shape.commit()

    for txt in texts:
        content = str(txt.get("text", "")).strip()
        if not content:
            continue
        x = float(txt.get("x", 0.1)) * w
        y = float(txt.get("y", 0.1)) * h
        font_size = max(float(txt.get("fontSizeNorm", 0.025)) * w, 8.0)
        color = _hex_to_rgb(txt.get("color", "#111827"))
        box = pymupdf.Rect(x, y, max(w - 16.0, x + 40.0), max(h - 16.0, y + 40.0))
        out_page.insert_textbox(
            box,
            content,
            fontsize=font_size,
            fontname="helv",
            color=color,
        )


def export_edited_pdf(
    base_pdf_bytes: bytes,
    operations_json: str,
    extra_pdfs: dict[str, bytes] | None = None,
) -> bytes:
    """Build a new PDF from page operations (reorder, delete, rotate, add blank/PDF, annotations)."""
    ops = json.loads(operations_json)
    page_specs: list[dict[str, Any]] = ops.get("pages", [])
    extra_pdfs = extra_pdfs or {}

    out_doc = pymupdf.open()
    opened_extras: dict[str, pymupdf.Document] = {}
    base_doc = pymupdf.open(stream=base_pdf_bytes, filetype="pdf")

    try:
        for key, raw in extra_pdfs.items():
            opened_extras[key] = pymupdf.open(stream=raw, filetype="pdf")

        for spec in page_specs:
            kind = spec.get("kind", "source")
            rot_delta = int(spec.get("rotation", 0)) % 360

            if kind == "blank":
                pw = float(spec.get("width", 595.0))
                ph = float(spec.get("height", 842.0))
                out_page = out_doc.new_page(width=pw, height=ph)
            elif kind == "extra":
                extra_id = str(spec.get("extra_id", ""))
                src_idx = int(spec.get("src_index", 0))
                src_doc = opened_extras.get(extra_id)
                if src_doc is None or src_idx < 0 or src_idx >= len(src_doc):
                    continue
                out_doc.insert_pdf(src_doc, from_page=src_idx, to_page=src_idx)
                out_page = out_doc[-1]
            else:
                src_idx = int(spec.get("src_index", 0))
                if src_idx < 0 or src_idx >= len(base_doc):
                    continue
                out_doc.insert_pdf(base_doc, from_page=src_idx, to_page=src_idx)
                out_page = out_doc[-1]

            if rot_delta:
                out_page.set_rotation((out_page.rotation + rot_delta) % 360)

            _apply_vector_annotations(
                out_page,
                spec.get("strokes", []),
                spec.get("texts", []),
            )

        if len(out_doc) == 0:
            out_doc.new_page(width=595.0, height=842.0)

        return out_doc.tobytes(deflate=True)
    finally:
        base_doc.close()
        for d in opened_extras.values():
            d.close()
        out_doc.close()
