"""Parser for CollaNote (.cnote / .cnote.zip) archives."""

from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from typing import Any

from cnote_converter.bplist_text import decode_att_string_data
from cnote_converter.models import (
    CNoteDocument,
    CNotePage,
    ImageAttachment,
    InkStroke,
    PdfPointer,
    TextAttachment,
)
from cnote_converter.protobuf_decoder import decode_dk_drawing

_CPAGE_RE = re.compile(r"^(\d+)\.cpage$")
_PDF_RE = re.compile(r"^(\d+)\.pdf$")


def _parse_attachment(
    att: dict[str, Any],
) -> ImageAttachment | TextAttachment | None:
    att_id = str(att.get("id", ""))
    att_type = att.get("type", "")
    bound = att.get("bound", [[0.0, 0.0], [0.0, 0.0]])
    center = att.get("center", [0.0, 0.0])
    rotated_degree = float(att.get("rotatedDegree", 0.0))

    w_norm = float(bound[1][0]) if len(bound) > 1 and len(bound[1]) > 0 else 0.0
    h_norm = float(bound[1][1]) if len(bound) > 1 and len(bound[1]) > 1 else 0.0
    cx_norm = float(center[0]) if len(center) > 0 else 0.0
    cy_norm = float(center[1]) if len(center) > 1 else 0.0

    if att_type == "image":
        b64_img = att.get("imageInData") or ""
        if not b64_img:
            return None
        return ImageAttachment(
            attachment_id=att_id,
            width_norm=w_norm,
            height_norm=h_norm,
            center_x_norm=cx_norm,
            center_y_norm=cy_norm,
            rotated_degree=rotated_degree,
            image_bytes=base64.b64decode(b64_img),
        )

    if att_type == "text":
        b64_str = att.get("attStringData") or ""
        if not b64_str:
            return None
        full_text, spans = decode_att_string_data(base64.b64decode(b64_str))
        return TextAttachment(
            attachment_id=att_id,
            width_norm=w_norm,
            height_norm=h_norm,
            center_x_norm=cx_norm,
            center_y_norm=cy_norm,
            rotated_degree=rotated_degree,
            full_text=full_text,
            spans=spans,
        )

    return None


def _parse_cpage(
    index: int,
    page_json: dict[str, Any],
    default_width: float,
    default_height: float,
) -> CNotePage:
    strokes: list[InkStroke] = []
    for b64_chunk in page_json.get("_dkDrawing") or []:
        if not b64_chunk:
            continue
        strokes.extend(decode_dk_drawing(base64.b64decode(b64_chunk)))

    images: list[ImageAttachment] = []
    texts: list[TextAttachment] = []
    for raw_att in page_json.get("attachments") or []:
        parsed = _parse_attachment(raw_att)
        if isinstance(parsed, ImageAttachment):
            images.append(parsed)
        elif isinstance(parsed, TextAttachment):
            texts.append(parsed)

    raw_ptr = page_json.get("pdfPointer")
    pdf_pointer: PdfPointer | None = None
    if isinstance(raw_ptr, dict):
        pdf_pointer = PdfPointer(
            pdf_index=int(raw_ptr.get("pdfIndex", 0)),
            page_index=int(raw_ptr.get("pageIndex", 0)),
        )

    return CNotePage(
        index=index,
        page_id=str(page_json.get("id", "")),
        width=default_width,
        height=default_height,
        strokes=strokes,
        images=images,
        texts=texts,
        pdf_pointer=pdf_pointer,
        paper_or_template=page_json.get("paperOrTemplate"),
    )


def parse_cnote_bytes(data: bytes) -> CNoteDocument:
    """Parse raw .cnote or .cnote.zip bytes into a CNoteDocument."""
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise ValueError("Input bytes are not a valid .cnote / .cnote.zip ZIP archive.")

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = zf.namelist()
        meta_name = next((n for n in names if n.endswith(".cnote")), None)
        if meta_name is None:
            raise ValueError("Archive does not contain a .cnote metadata entry.")

        meta = json.loads(zf.read(meta_name).decode("utf-8"))
        size = meta.get("size") or [1050.0, 1485.0]
        page_width = float(size[0])
        page_height = float(size[1])

        embedded_pdfs: dict[int, bytes] = {}
        cpage_entries: list[tuple[int, str]] = []

        for name in names:
            base = name.rsplit("/", 1)[-1]
            pdf_match = _PDF_RE.match(base)
            if pdf_match:
                embedded_pdfs[int(pdf_match.group(1))] = zf.read(name)
                continue
            page_match = _CPAGE_RE.match(base)
            if page_match:
                cpage_entries.append((int(page_match.group(1)), name))

        cpage_entries.sort(key=lambda item: item[0])
        pages = [
            _parse_cpage(
                idx,
                json.loads(zf.read(entry_name).decode("utf-8")),
                page_width,
                page_height,
            )
            for idx, entry_name in cpage_entries
        ]

        return CNoteDocument(
            note_id=str(meta.get("id", "")),
            title=str(meta.get("name", "Untitled")),
            page_width=page_width,
            page_height=page_height,
            pages=pages,
            embedded_pdfs=embedded_pdfs,
        )
