"""PDF renderer for decoded CNoteDocument objects using PyMuPDF and Pillow."""

from __future__ import annotations

import io
import math
from typing import Any

import pymupdf
from PIL import Image

from cnote_converter.models import (
    CNoteDocument,
    CNotePage,
    ImageAttachment,
    InkStroke,
    TextAttachment,
)

_UIKIT_TO_PYMUPDF_ALIGN: dict[int, int] = {
    0: pymupdf.TEXT_ALIGN_LEFT,
    1: pymupdf.TEXT_ALIGN_CENTER,
    2: pymupdf.TEXT_ALIGN_RIGHT,
    3: pymupdf.TEXT_ALIGN_JUSTIFY,
    4: pymupdf.TEXT_ALIGN_LEFT,  # NSTextAlignmentNatural
}


def _draw_template_background(
    out_page: pymupdf.Page, template_name: str, w: float, h: float
) -> None:
    """Render a clean vector approximation of named CollaNote paper templates."""
    lower = template_name.lower()
    bg_color = (1.0, 1.0, 1.0)
    line_color = (0.82, 0.84, 0.88)

    if "dark blue" in lower:
        bg_color = (0.09, 0.14, 0.27)
        line_color = (0.22, 0.30, 0.48)
    elif "dark" in lower or "black" in lower:
        bg_color = (0.12, 0.12, 0.14)
        line_color = (0.28, 0.28, 0.32)
    elif "yellow" in lower or "cream" in lower:
        bg_color = (0.99, 0.97, 0.89)

    shape = out_page.new_shape()
    shape.draw_rect(pymupdf.Rect(0, 0, w, h))
    shape.finish(color=None, fill=bg_color)

    if "grid" in lower:
        step = 35.0 if "s " in lower or "small" in lower else 50.0
        stroke_w = 1.0 if "bold" in lower else 0.5
        x = step
        while x < w:
            shape.draw_line(pymupdf.Point(x, 0), pymupdf.Point(x, h))
            x += step
        y = step
        while y < h:
            shape.draw_line(pymupdf.Point(0, y), pymupdf.Point(w, y))
            y += step
        shape.finish(color=line_color, width=stroke_w)
    elif "line" in lower or "ruled" in lower:
        step = 42.0
        y = step * 2
        while y < h - step:
            shape.draw_line(pymupdf.Point(0, y), pymupdf.Point(w, y))
            y += step
        shape.finish(color=line_color, width=0.75)

    shape.commit()


def _render_image(
    out_page: pymupdf.Page, img: ImageAttachment, page_w: float, page_h: float
) -> None:
    cx = img.center_x_norm * page_w
    cy = img.center_y_norm * page_h
    w = img.width_norm * page_w
    h = img.height_norm * page_h
    if w <= 0 or h <= 0:
        return

    with Image.open(io.BytesIO(img.image_bytes)) as pil_img:
        if img.rotated_degree:
            pil_img = pil_img.rotate(-img.rotated_degree, expand=True)
        buf = io.BytesIO()
        pil_img.save(buf, format="PNG")
        png_bytes = buf.getvalue()

    rect = pymupdf.Rect(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)
    out_page.insert_image(rect, stream=png_bytes, keep_proportion=False)


def _map_font_name(font_name: str | None) -> str:
    """Map iOS/UIKit font names to PyMuPDF built-in Base-14 font codes."""
    if not font_name:
        return "helv"
    low = font_name.lower()
    is_bold = "bold" in low or "black" in low or "heavy" in low or "semibold" in low
    is_italic = (
        "italic" in low
        or "oblique" in low
        or "zapfino" in low
        or "snell" in low
        or "script" in low
        or "handwriting" in low
    )
    if any(k in low for k in ("courier", "menlo", "monaco", "mono", "consolas")):
        if is_bold and is_italic:
            return "cobi"
        if is_bold:
            return "cobo"
        if is_italic:
            return "coit"
        return "cour"
    if any(k in low for k in ("times", "georgia", "palatino", "baskerville", "garamond", "serif", "zapfino", "snell")):
        if is_bold and is_italic:
            return "tibi"
        if is_bold:
            return "tibo"
        if is_italic:
            return "tiit"
        return "tiro"
    if is_bold and is_italic:
        return "hebi"
    if is_bold:
        return "hebo"
    if is_italic:
        return "heit"
    return "helv"


def _render_text(
    out_page: pymupdf.Page, txt: TextAttachment, page_w: float, page_h: float
) -> None:
    if not txt.full_text:
        return
    cx = txt.center_x_norm * page_w
    cy = txt.center_y_norm * page_h
    w = max(txt.width_norm * page_w, 20.0)
    h = max(txt.height_norm * page_h, 20.0)
    rect = pymupdf.Rect(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)

    span = txt.spans[0] if txt.spans else None
    font_size = span.font_size if (span and span.font_size) else 24.0
    font_code = _map_font_name(span.font_name if span else None)
    color_tuple = (
        (span.color.r, span.color.g, span.color.b)
        if (span and span.color)
        else (0.0, 0.0, 0.0)
    )
    align = _UIKIT_TO_PYMUPDF_ALIGN.get(span.alignment if span else 0, pymupdf.TEXT_ALIGN_LEFT)

    # PyMuPDF's insert_textbox returns < 0 and draws nothing if text overflows rect.
    # Shrink font_size gently until it fits so typed text is never dropped.
    current_size = font_size
    while current_size >= 6.0:
        rc = out_page.insert_textbox(
            rect,
            txt.full_text,
            fontsize=current_size,
            fontname=font_code,
            color=color_tuple,
            align=align,
        )
        if rc >= 0:
            return
        current_size *= 0.9

    # Final fallback: expand rect vertically to guarantee visibility.
    expanded = pymupdf.Rect(rect.x0, rect.y0, rect.x1, page_h)
    out_page.insert_textbox(
        expanded,
        txt.full_text,
        fontsize=max(current_size, 12.0),
        fontname=font_code,
        color=color_tuple,
        align=align,
    )


def _draw_smooth_stroke(shape: pymupdf.Shape, pts: list[Any]) -> None:
    """Draw a smooth curve through stroke points using quadratic Bezier midpoints."""
    if len(pts) == 2:
        shape.draw_line(pymupdf.Point(pts[0].x, pts[0].y), pymupdf.Point(pts[1].x, pts[1].y))
        return

    p0 = pymupdf.Point(pts[0].x, pts[0].y)
    p1 = pymupdf.Point(pts[1].x, pts[1].y)
    mid01 = pymupdf.Point((p0.x + p1.x) / 2.0, (p0.y + p1.y) / 2.0)
    shape.draw_line(p0, mid01)

    prev_mid = mid01
    for i in range(1, len(pts) - 1):
        curr = pymupdf.Point(pts[i].x, pts[i].y)
        nxt = pymupdf.Point(pts[i + 1].x, pts[i + 1].y)
        next_mid = pymupdf.Point((curr.x + nxt.x) / 2.0, (curr.y + nxt.y) / 2.0)
        # Convert quadratic Bezier (prev_mid, curr, next_mid) to cubic Bezier
        c1 = pymupdf.Point(
            prev_mid.x + (2.0 / 3.0) * (curr.x - prev_mid.x),
            prev_mid.y + (2.0 / 3.0) * (curr.y - prev_mid.y),
        )
        c2 = pymupdf.Point(
            next_mid.x + (2.0 / 3.0) * (curr.x - next_mid.x),
            next_mid.y + (2.0 / 3.0) * (curr.y - next_mid.y),
        )
        shape.draw_bezier(prev_mid, c1, c2, next_mid)
        prev_mid = next_mid

    last = pymupdf.Point(pts[-1].x, pts[-1].y)
    shape.draw_line(prev_mid, last)


def _effective_stroke_style(stroke: InkStroke) -> tuple[float, float, str | None]:
    """Return (width, opacity, dashes) tuned for verified CollaNote ink_type values."""
    opacity = stroke.color.a
    width = stroke.width
    dashes: str | None = None

    if stroke.ink_type == 29:
        # Flat-nib highlighter: stored with a=1.0, rendered translucent in CollaNote
        opacity = min(opacity, 0.65)
    elif stroke.ink_type == 3:
        dashes = "[6 6] 0"
    elif stroke.ink_type == 4:
        dashes = "[1 4] 0"
    elif stroke.ink_type == 7:
        opacity = min(opacity, 0.35)
    elif stroke.ink_type == 31:
        opacity = min(opacity, 0.65)
    elif stroke.ink_type == 8:
        opacity = min(opacity, 0.15)
        if stroke.points:
            avg_w = sum(p.width for p in stroke.points) / len(stroke.points)
            width = max(width, min(avg_w, 160.0))

    return max(width, 0.5), opacity, dashes


def _draw_variable_width_stroke(
    out_page: pymupdf.Page,
    pts: list[Any],
    color_rgb: tuple[float, float, float],
    opacity: float,
) -> None:
    """Render an opaque variable-width stroke using per-segment smooth curves."""
    shape = out_page.new_shape()
    for i in range(len(pts) - 1):
        p0 = pymupdf.Point(pts[i].x, pts[i].y)
        p1 = pymupdf.Point(pts[i + 1].x, pts[i + 1].y)
        seg_w = max((pts[i].width + pts[i + 1].width) / 2.0, 0.5)
        shape.draw_line(p0, p1)
        shape.finish(
            color=color_rgb,
            width=seg_w,
            lineCap=1,
            lineJoin=1,
            stroke_opacity=opacity,
            closePath=False,
        )
    shape.commit()


def _render_strokes(out_page: pymupdf.Page, strokes: list[InkStroke]) -> None:
    if not strokes:
        return
    # Render highlighters underneath regular ink strokes
    ordered = sorted(strokes, key=lambda s: 0 if s.is_highlighter else 1)
    for stroke in ordered:
        pts = stroke.points
        if not pts:
            continue
        color_rgb = (stroke.color.r, stroke.color.g, stroke.color.b)
        width, opacity, dashes = _effective_stroke_style(stroke)

        if len(pts) == 1:
            p = pts[0]
            r = max((p.width or width) / 2.0, 0.5)
            shape = out_page.new_shape()
            shape.draw_circle(pymupdf.Point(p.x, p.y), r)
            shape.finish(
                color=None,
                fill=color_rgb,
                fill_opacity=opacity,
            )
            shape.commit()
            continue

        pt_widths = [p.width for p in pts if p.width > 0]
        is_var_width = (
            len(pt_widths) == len(pts)
            and (max(pt_widths) - min(pt_widths)) > 0.25
            and opacity >= 0.95
            and dashes is None
        )
        if is_var_width:
            _draw_variable_width_stroke(out_page, pts, color_rgb, opacity)
            continue

        line_cap = 1
        if stroke.is_highlighter:
            is_short_tap = (
                len(pts) == 2
                and math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y) < 4.0
            )
            line_cap = 2 if is_short_tap else 0

        shape = out_page.new_shape()
        _draw_smooth_stroke(shape, pts)
        finish_kwargs: dict[str, Any] = {
            "color": color_rgb,
            "width": width,
            "lineCap": line_cap,
            "lineJoin": 1,
            "stroke_opacity": opacity,
            "closePath": False,
        }
        if dashes is not None:
            finish_kwargs["dashes"] = dashes
        shape.finish(**finish_kwargs)
        shape.commit()


def render_document_to_pdf_bytes(doc: CNoteDocument) -> bytes:
    """Render a decoded CNoteDocument into PDF bytes."""
    out_pdf = pymupdf.open()
    opened_pdfs: dict[int, pymupdf.Document] = {}

    try:
        for pdf_idx, pdf_bytes in doc.embedded_pdfs.items():
            opened_pdfs[pdf_idx] = pymupdf.open(stream=pdf_bytes, filetype="pdf")

        for page in doc.pages:
            _render_page(out_pdf, page, opened_pdfs)

        if len(out_pdf) == 0:
            out_pdf.new_page(width=doc.page_width, height=doc.page_height)

        return out_pdf.tobytes(deflate=True)
    finally:
        for src in opened_pdfs.values():
            src.close()
        out_pdf.close()


def _render_page(
    out_pdf: pymupdf.Document,
    page: CNotePage,
    opened_pdfs: dict[int, pymupdf.Document],
) -> None:
    out_page = out_pdf.new_page(width=page.width, height=page.height)

    # Layer 1: Background PDF or template
    if page.pdf_pointer is not None and page.pdf_pointer.pdf_index in opened_pdfs:
        src_doc = opened_pdfs[page.pdf_pointer.pdf_index]
        p_idx = page.pdf_pointer.page_index
        if 0 <= p_idx < len(src_doc):
            out_page.show_pdf_page(out_page.rect, src_doc, p_idx)
    elif page.paper_or_template:
        _draw_template_background(out_page, page.paper_or_template, page.width, page.height)

    # Layer 2: Embedded images
    for img in page.images:
        _render_image(out_page, img, page.width, page.height)

    # Layer 3: Typed text boxes
    for txt in page.texts:
        _render_text(out_page, txt, page.width, page.height)

    # Layer 4: Ink & highlighter strokes
    _render_strokes(out_page, page.strokes)
