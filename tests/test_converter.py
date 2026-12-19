"""Unit tests for cnote_converter core parser, renderer, and batch hierarchy."""

from __future__ import annotations

import base64
import io
import json
import plistlib
import struct
import zipfile
from pathlib import Path

from cnote_converter import (
    convert_archive_tree_bytes,
    convert_cnote_bytes_to_pdf,
    convert_directory,
    parse_cnote_bytes,
)


def _encode_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_bytes(field: int, payload: bytes) -> bytes:
    return _encode_varint((field << 3) | 2) + _encode_varint(len(payload)) + payload


def _pb_f32(field: int, val: float) -> bytes:
    return _encode_varint((field << 3) | 5) + struct.pack("<f", val)


def _pb_varint(field: int, val: int) -> bytes:
    return _encode_varint((field << 3) | 0) + _encode_varint(val)


def _build_synthetic_dk_drawing() -> str:
    pt1 = _pb_f32(1, 100.0) + _pb_f32(2, 200.0) + _pb_f32(3, 2.0)
    pt2 = _pb_f32(1, 300.0) + _pb_f32(2, 400.0) + _pb_f32(3, 2.0)
    color = _pb_f32(1, 0.9) + _pb_f32(2, 0.1) + _pb_f32(3, 0.1) + _pb_f32(4, 1.0)
    style = _pb_f32(1, 3.0) + _pb_bytes(2, color) + _pb_varint(3, 1)
    stroke = (
        _pb_bytes(1, b"11111111-2222-3333-4444-555555555555")
        + _pb_bytes(2, pt1)
        + _pb_bytes(2, pt2)
        + _pb_bytes(3, style)
    )
    return base64.b64encode(_pb_bytes(1, stroke)).decode("ascii")


def _build_synthetic_cnote(name: str = "Test Note") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "note without pdf.cnote",
            json.dumps({"id": "note1", "name": name, "size": [1050, 1485]}),
        )
        zf.writestr(
            "0.cpage",
            json.dumps(
                {
                    "id": "page0",
                    "paperOrTemplate": "Gray Grid S Bold",
                    "_dkDrawing": [_build_synthetic_dk_drawing()],
                    "attachments": [],
                }
            ),
        )
    return buf.getvalue()


def test_parse_and_convert_synthetic_cnote() -> None:
    raw = _build_synthetic_cnote("Synthetic")
    doc = parse_cnote_bytes(raw)
    assert doc.title == "Synthetic"
    assert len(doc.pages) == 1
    assert len(doc.pages[0].strokes) == 1
    assert len(doc.pages[0].strokes[0].points) == 2

    pdf_bytes = convert_cnote_bytes_to_pdf(raw)
    assert pdf_bytes.startswith(b"%PDF-")


def test_batch_directory_preserves_hierarchy(tmp_path: Path) -> None:
    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    (in_dir / "Course" / "Week 1").mkdir(parents=True)
    (in_dir / "Course" / "Week 1" / "lecture.cnote.zip").write_bytes(_build_synthetic_cnote())
    (in_dir / "root.cnote").write_bytes(_build_synthetic_cnote())

    report = convert_directory(in_dir, out_dir)
    assert report.succeeded == 2
    assert report.failed == 0
    assert (out_dir / "Course" / "Week 1" / "lecture.pdf").is_file()
    assert (out_dir / "root.pdf").is_file()


def test_batch_archive_preserves_hierarchy() -> None:
    src_zip = io.BytesIO()
    with zipfile.ZipFile(src_zip, "w") as zf:
        zf.writestr("FolderA/SubB/note1.cnote.zip", _build_synthetic_cnote())
        zf.writestr("FolderA/note2.cnote", _build_synthetic_cnote())

    out_zip_bytes, report = convert_archive_tree_bytes(src_zip.getvalue())
    assert report.succeeded == 2
    assert report.failed == 0
    with zipfile.ZipFile(io.BytesIO(out_zip_bytes), "r") as out_zf:
        names = set(out_zf.namelist())
        assert "FolderA/SubB/note1.pdf" in names
        assert "FolderA/note2.pdf" in names


def test_brush_styles_and_font_mapping() -> None:
    from cnote_converter.models import ColorRGBA, InkStroke, StrokePoint
    from cnote_converter.renderer import _effective_stroke_style, _map_font_name

    assert _map_font_name("Zapfino") == "tiit"
    assert _map_font_name("Helvetica-Bold") == "hebo"
    assert _map_font_name("CourierNewPS-ItalicMT") == "coit"
    assert _map_font_name(None) == "helv"

    hl_flat = InkStroke("s1", [StrokePoint(0, 0, 50), StrokePoint(1, 1, 50)], 50.0, ColorRGBA(1, 0.8, 0, 1.0), 29)
    assert hl_flat.is_highlighter
    _, op_hl, dashes_hl = _effective_stroke_style(hl_flat)
    assert op_hl <= 0.65 and dashes_hl is None

    dashed = InkStroke("s2", [StrokePoint(0, 0, 2), StrokePoint(50, 0, 2)], 2.0, ColorRGBA(0, 0, 0, 1.0), 3)
    _, _, dashes_d = _effective_stroke_style(dashed)
    assert dashes_d == "[6 6] 0"

    dotted = InkStroke("s3", [StrokePoint(0, 0, 2), StrokePoint(50, 0, 2)], 2.0, ColorRGBA(0, 0, 0, 1.0), 4)
    _, _, dashes_dot = _effective_stroke_style(dotted)
    assert dashes_dot == "[1 4] 0"


def test_web_api_endpoints() -> None:
    import asyncio
    import sys
    from starlette.datastructures import UploadFile

    root_dir = str(Path(__file__).resolve().parent.parent)
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    from web.app import convert_batch, convert_single, extract_zip_entry, health, index

    assert health() == {"status": "ok"}
    index_resp = index()
    assert Path(index_resp.path).is_file()

    cnote_bytes = _build_synthetic_cnote("Web Note")

    async def _run() -> None:
        up_single = UploadFile(filename="lecture.cnote.zip", file=io.BytesIO(cnote_bytes))
        resp_single = await convert_single(file=up_single)
        assert resp_single.status_code == 200
        assert resp_single.media_type == "application/pdf"
        assert resp_single.body.startswith(b"%PDF-")

        # Batch archive upload
        arch_buf = io.BytesIO()
        with zipfile.ZipFile(arch_buf, "w") as zf:
            zf.writestr("Math/Unit1/hw.cnote", cnote_bytes)
        up_arch = UploadFile(filename="notes.zip", file=io.BytesIO(arch_buf.getvalue()))
        resp_arch = await convert_batch(files=[up_arch], relative_paths=None)
        assert resp_arch.status_code == 200
        with zipfile.ZipFile(io.BytesIO(resp_arch.body), "r") as out_zf:
            assert "Math/Unit1/hw.pdf" in out_zf.namelist()

        # Batch folder-tree multi-file upload
        up_tree = UploadFile(filename="note1.cnote", file=io.BytesIO(cnote_bytes))
        resp_tree = await convert_batch(
            files=[up_tree],
            relative_paths=["Physics/Ch1/note1.cnote"],
        )
        assert resp_tree.status_code == 200
        with zipfile.ZipFile(io.BytesIO(resp_tree.body), "r") as out_zf:
            assert "Physics/Ch1/note1.pdf" in out_zf.namelist()

        extracted = await extract_zip_entry(
            file=UploadFile(filename="converted_pdfs.zip", file=io.BytesIO(resp_tree.body)),
            entry_path="Physics/Ch1/note1.pdf",
        )
        assert extracted.status_code == 200
        assert extracted.body.startswith(b"%PDF-")

    asyncio.run(_run())


def test_pdf_editor_operations() -> None:
    import asyncio
    import sys
    import pymupdf
    from starlette.datastructures import UploadFile

    root_dir = str(Path(__file__).resolve().parent.parent)
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    from web.app import pdf_export, pdf_inspect, pdf_render_page

    base_pdf = convert_cnote_bytes_to_pdf(_build_synthetic_cnote("Edit Me"))
    extra_pdf = convert_cnote_bytes_to_pdf(_build_synthetic_cnote("Extra"))

    async def _run() -> None:
        info = await pdf_inspect(file=UploadFile(filename="base.pdf", file=io.BytesIO(base_pdf)))
        assert info["page_count"] == 1

        png = await pdf_render_page(
            file=UploadFile(filename="base.pdf", file=io.BytesIO(base_pdf)),
            page_index=0,
            dpi=72,
            rotation=90,
        )
        assert png.body.startswith(b"\x89PNG")

        ops = {
            "pages": [
                {
                    "kind": "source",
                    "src_index": 0,
                    "rotation": 90,
                    "strokes": [
                        {"tool": "pen", "color": "#ff0000", "widthNorm": 0.005, "points": [[0.1, 0.1], [0.5, 0.5]]},
                        {"tool": "rect", "color": "#00ff00", "widthNorm": 0.004, "x0": 0.2, "y0": 0.2, "x1": 0.4, "y1": 0.4},
                    ],
                    "texts": [{"text": "Added Note", "x": 0.2, "y": 0.3, "color": "#000000", "fontSizeNorm": 0.03}],
                },
                {"kind": "blank", "width": 595.0, "height": 842.0, "strokes": [], "texts": []},
                {"kind": "extra", "extra_id": "extra_1", "src_index": 0, "rotation": 0, "strokes": [], "texts": []},
            ]
        }
        edited = await pdf_export(
            file=UploadFile(filename="base.pdf", file=io.BytesIO(base_pdf)),
            operations_json=json.dumps(ops),
            extra_files=[UploadFile(filename="extra_1", file=io.BytesIO(extra_pdf))],
        )
        assert edited.status_code == 200
        with pymupdf.open(stream=edited.body, filetype="pdf") as out_doc:
            assert len(out_doc) == 3
            assert "Added Note" in out_doc[0].get_text()

    asyncio.run(_run())
