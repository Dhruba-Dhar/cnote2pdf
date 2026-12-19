"""FastAPI web server for single-file and hierarchy-preserving batch CollaNote->PDF conversion."""

from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import pymupdf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

# Ensure src/ is importable when running `uvicorn web.app:app`
_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from cnote_converter.batch import (  # noqa: E402
    convert_archive_tree_bytes,
    convert_cnote_bytes_to_pdf,
    is_cnote_filename,
    to_pdf_relative_path,
)
from web.pdf_editor import (  # noqa: E402
    export_edited_pdf,
    inspect_pdf_bytes,
    render_pdf_page_png,
)

app = FastAPI(title="cnote2pdf", version="0.1.0")

_STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(_STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/robots.txt")
def robots_txt() -> Response:
    return Response(content="User-agent: *\nAllow: /\n", media_type="text/plain")


@app.get("/google24ab6f9d508af1dd.html")
def google_verification() -> Response:
    return Response(
        content="google-site-verification: google24ab6f9d508af1dd.html",
        media_type="text/html",
    )


@app.post("/api/convert/single")
async def convert_single(file: UploadFile = File(...)) -> Response:
    filename = file.filename or "note.cnote"
    if not is_cnote_filename(filename):
        raise HTTPException(status_code=400, detail="Expected a .cnote or .cnote.zip file.")
    raw = await file.read()
    try:
        pdf_bytes = convert_cnote_bytes_to_pdf(raw)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Conversion failed: {exc}") from exc

    out_name = to_pdf_relative_path(Path(filename)).name
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf_doc:
        page_count = len(pdf_doc)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{out_name}"',
            "X-Page-Count": str(page_count),
        },
    )


@app.post("/api/convert/batch")
async def convert_batch(
    files: list[UploadFile] = File(...),
    relative_paths: list[str] | None = Form(default=None),
) -> Response:
    """Convert either a single .zip folder archive or multiple uploaded files with relative_paths."""
    if len(files) == 1 and (files[0].filename or "").lower().endswith(".zip") and not is_cnote_filename(files[0].filename or ""):
        archive_bytes = await files[0].read()
        out_zip_bytes, report = convert_archive_tree_bytes(archive_bytes)
        report_payload = [
            {
                "source": r.source_rel_path,
                "output": r.output_rel_path,
                "success": r.success,
                "error": r.error,
                "pages": r.page_count,
            }
            for r in report.results
        ]
        return Response(
            content=out_zip_bytes,
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="converted_pdfs.zip"',
                "X-Conversion-Report": json.dumps(report_payload),
            },
        )

    out_buf = io.BytesIO()
    report_payload: list[dict[str, object]] = []
    with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as out_zf:
        for idx, upload in enumerate(files):
            rel_str = (
                relative_paths[idx]
                if relative_paths and idx < len(relative_paths)
                else (upload.filename or f"note_{idx}.cnote")
            )
            rel_path = Path(rel_str)
            if not is_cnote_filename(rel_path.name):
                continue
            out_rel = to_pdf_relative_path(rel_path)
            try:
                raw = await upload.read()
                pdf_bytes = convert_cnote_bytes_to_pdf(raw)
                with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf_doc:
                    page_count = len(pdf_doc)
                out_zf.writestr(out_rel.as_posix(), pdf_bytes)
                report_payload.append(
                    {
                        "source": rel_path.as_posix(),
                        "output": out_rel.as_posix(),
                        "success": True,
                        "error": None,
                        "pages": page_count,
                    }
                )
            except Exception as exc:
                report_payload.append(
                    {
                        "source": rel_path.as_posix(),
                        "output": None,
                        "success": False,
                        "error": str(exc),
                        "pages": 0,
                    }
                )

    return Response(
        content=out_buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="converted_pdfs.zip"',
            "X-Conversion-Report": json.dumps(report_payload),
        },
    )


@app.post("/api/pdf/inspect")
async def pdf_inspect(file: UploadFile = File(...)) -> dict[str, object]:
    raw = await file.read()
    try:
        return inspect_pdf_bytes(raw)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid PDF: {exc}") from exc


@app.post("/api/pdf/render-page")
async def pdf_render_page(
    file: UploadFile = File(...),
    page_index: int = Form(...),
    dpi: int = Form(144),
    rotation: int = Form(0),
) -> Response:
    raw = await file.read()
    try:
        png_bytes = render_pdf_page_png(raw, page_index=page_index, dpi=dpi, extra_rotation=rotation)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Render failed: {exc}") from exc
    return Response(content=png_bytes, media_type="image/png")


@app.post("/api/pdf/export")
async def pdf_export(
    file: UploadFile = File(...),
    operations_json: str = Form(...),
    extra_files: list[UploadFile] = File(default=[]),
) -> Response:
    base_bytes = await file.read()
    extras: dict[str, bytes] = {}
    for ef in extra_files:
        if ef.filename:
            extras[ef.filename] = await ef.read()
    try:
        edited_bytes = export_edited_pdf(base_bytes, operations_json, extras)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Export failed: {exc}") from exc

    out_name = (Path(file.filename or "document.pdf").stem) + "_edited.pdf"
    return Response(
        content=edited_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{out_name}"'},
    )


@app.post("/api/zip/extract")
async def extract_zip_entry(
    file: UploadFile = File(...),
    entry_path: str = Form(...),
) -> Response:
    """Extract a single PDF entry from a converted batch ZIP for in-browser preview."""
    raw = await file.read()
    try:
        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            if entry_path not in zf.namelist():
                raise HTTPException(status_code=404, detail="PDF entry not found in archive.")
            pdf_bytes = zf.read(entry_path)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid ZIP archive: {exc}") from exc

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf_doc:
        page_count = len(pdf_doc)
    out_name = Path(entry_path).name
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{out_name}"',
            "X-Page-Count": str(page_count),
        },
    )
