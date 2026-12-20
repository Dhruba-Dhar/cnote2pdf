"""FastAPI web server for single-file and hierarchy-preserving batch CollaNote->PDF conversion."""

from __future__ import annotations

import gc
import io
import json
import shutil
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

import pymupdf
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

# Ensure src/ is importable when running `uvicorn web.app:app`
_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from cnote_converter.batch import (  # noqa: E402
    convert_archive_file_to_zip,
    convert_cnote_bytes_to_pdf,
    is_cnote_filename,
    to_pdf_relative_path,
)
from web.pdf_editor import (  # noqa: E402
    export_edited_pdf,
    inspect_pdf_bytes,
    render_pdf_page_png,
)

app = FastAPI(title="cnote2pdf", version="0.2.0")

_STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

_CHUNK_SIZE = 1024 * 1024  # 1 MB streaming read/write chunks
_BATCH_TTL_SECONDS = 2 * 60 * 60  # 2 hours
_MAX_REPORT_HEADER_BYTES = 8000
_BATCH_ROOT = Path(tempfile.gettempdir()) / "cnote2pdf_batches"
_BATCH_ROOT.mkdir(parents=True, exist_ok=True)
_BATCH_SESSIONS: dict[str, dict[str, object]] = {}


def _safe_remove_dir(path: Path) -> None:
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass


def _cleanup_stale_sessions() -> None:
    now = time.time()
    stale_ids = [
        sid
        for sid, meta in _BATCH_SESSIONS.items()
        if now - float(meta.get("created_at", now)) > _BATCH_TTL_SECONDS
    ]
    for sid in stale_ids:
        meta = _BATCH_SESSIONS.pop(sid, None)
        if meta:
            _safe_remove_dir(Path(str(meta["dir"])))


def _get_batch_session(session_id: str) -> dict[str, object]:
    _cleanup_stale_sessions()
    if not session_id or "/" in session_id or "\\" in session_id or ".." in session_id:
        raise HTTPException(status_code=400, detail="Invalid batch session id.")
    meta = _BATCH_SESSIONS.get(session_id)
    if meta is None:
        raise HTTPException(status_code=404, detail="Batch session not found or expired.")
    return meta


async def _save_upload_to_path(upload: UploadFile, dest: Path) -> None:
    with dest.open("wb") as out:
        while True:
            chunk = await upload.read(_CHUNK_SIZE)
            if not chunk:
                break
            out.write(chunk)


def _encode_report_header(report_payload: list[dict[str, object]]) -> dict[str, str]:
    raw = json.dumps(report_payload)
    if len(raw.encode("utf-8")) <= _MAX_REPORT_HEADER_BYTES:
        return {"X-Conversion-Report": raw}
    # Keep headers small for proxies/browsers when converting hundreds of files
    return {
        "X-Conversion-Report-Truncated": "true",
        "X-Conversion-Total": str(len(report_payload)),
        "X-Conversion-Succeeded": str(sum(1 for r in report_payload if r.get("success"))),
    }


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


@app.post("/api/batch/start")
def batch_start() -> dict[str, str]:
    """Create a disk-backed batch session for converting large folders (100 MB–1 GB+) one file at a time."""
    _cleanup_stale_sessions()
    session_id = uuid.uuid4().hex
    session_dir = _BATCH_ROOT / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    zip_path = session_dir / "converted_pdfs.zip"
    # Initialize an empty ZIP64 archive on disk
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True):
        pass
    _BATCH_SESSIONS[session_id] = {
        "dir": str(session_dir),
        "zip_path": str(zip_path),
        "created_at": time.time(),
        "results": [],
        "used_outputs": set(),
    }
    return {"session_id": session_id}


def _dedupe_output_path(rel_path: Path, used_outputs: set[str]) -> str:
    candidate = rel_path.as_posix()
    if candidate not in used_outputs:
        used_outputs.add(candidate)
        return candidate
    stem = rel_path.stem
    suffix = rel_path.suffix
    parent = rel_path.parent
    counter = 2
    while True:
        alt = (parent / f"{stem}_{counter}{suffix}").as_posix()
        if alt not in used_outputs:
            used_outputs.add(alt)
            return alt
        counter += 1


@app.post("/api/batch/add-file")
async def batch_add_file(
    session_id: str = Form(...),
    file: UploadFile = File(...),
    relative_path: str = Form(...),
) -> dict[str, object]:
    """Convert a single .cnote / .cnote.zip file and append its PDF directly to the on-disk session ZIP."""
    meta = _get_batch_session(session_id)
    rel_path = Path(relative_path.replace("\\", "/").lstrip("/"))
    if not is_cnote_filename(rel_path.name):
        return {
            "source": rel_path.as_posix(),
            "output": None,
            "success": False,
            "error": "Skipped non-CollaNote file.",
            "pages": 0,
        }

    session_dir = Path(str(meta["dir"]))
    zip_path = Path(str(meta["zip_path"]))
    tmp_in = session_dir / f"in_{uuid.uuid4().hex}"
    out_rel = to_pdf_relative_path(rel_path)

    try:
        await _save_upload_to_path(file, tmp_in)
        raw = tmp_in.read_bytes()
        tmp_in.unlink(missing_ok=True)
        pdf_bytes = convert_cnote_bytes_to_pdf(raw)
        del raw
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf_doc:
            page_count = len(pdf_doc)

        used_outputs: set[str] = meta["used_outputs"]  # type: ignore[assignment]
        out_posix = _dedupe_output_path(out_rel, used_outputs)

        with zipfile.ZipFile(
            zip_path,
            "a",
            compression=zipfile.ZIP_STORED,
            allowZip64=True,
        ) as out_zf:
            out_zf.writestr(out_posix, pdf_bytes)
        del pdf_bytes

        result: dict[str, object] = {
            "source": rel_path.as_posix(),
            "output": out_posix,
            "success": True,
            "error": None,
            "pages": page_count,
        }
    except Exception as exc:
        tmp_in.unlink(missing_ok=True)
        result = {
            "source": rel_path.as_posix(),
            "output": None,
            "success": False,
            "error": str(exc),
            "pages": 0,
        }
    finally:
        gc.collect()

    results: list[dict[str, object]] = meta["results"]  # type: ignore[assignment]
    results.append(result)
    meta["created_at"] = time.time()
    return result


@app.get("/api/batch/download/{session_id}")
def batch_download(session_id: str) -> FileResponse:
    """Stream the completed on-disk batch ZIP to the user without loading it into RAM."""
    meta = _get_batch_session(session_id)
    zip_path = Path(str(meta["zip_path"]))
    if not zip_path.is_file():
        raise HTTPException(status_code=404, detail="Batch archive not found.")
    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename="converted_pdfs.zip",
    )


@app.get("/api/batch/preview/{session_id}")
def batch_preview_entry(
    session_id: str,
    entry_path: str = Query(...),
) -> Response:
    """Extract and stream a single PDF entry from the server-side batch session ZIP."""
    meta = _get_batch_session(session_id)
    zip_path = Path(str(meta["zip_path"]))
    if not zip_path.is_file():
        raise HTTPException(status_code=404, detail="Batch archive not found.")
    try:
        with zipfile.ZipFile(zip_path, "r", allowZip64=True) as zf:
            if entry_path not in zf.namelist():
                raise HTTPException(status_code=404, detail="PDF entry not found in archive.")
            pdf_bytes = zf.read(entry_path)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Preview failed: {exc}") from exc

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


@app.post("/api/batch/cancel/{session_id}")
def batch_cancel(session_id: str) -> dict[str, str]:
    """Delete a batch session and free its temporary disk space immediately."""
    meta = _BATCH_SESSIONS.pop(session_id, None)
    if meta:
        _safe_remove_dir(Path(str(meta["dir"])))
    return {"status": "cancelled"}


@app.post("/api/convert/batch")
async def convert_batch(
    files: list[UploadFile] = File(...),
    relative_paths: list[str] | None = Form(default=None),
) -> Response:
    """Convert either a single .zip folder archive or multiple uploaded files using disk streaming."""
    work_dir = Path(tempfile.mkdtemp(prefix="cnote2pdf_job_"))
    out_zip_path = work_dir / "converted_pdfs.zip"

    try:
        if (
            len(files) == 1
            and (files[0].filename or "").lower().endswith(".zip")
            and not is_cnote_filename(files[0].filename or "")
        ):
            in_zip_path = work_dir / "input.zip"
            await _save_upload_to_path(files[0], in_zip_path)
            report = convert_archive_file_to_zip(in_zip_path, out_zip_path)
            in_zip_path.unlink(missing_ok=True)
            report_payload: list[dict[str, object]] = [
                {
                    "source": r.source_rel_path,
                    "output": r.output_rel_path,
                    "success": r.success,
                    "error": r.error,
                    "pages": r.page_count,
                }
                for r in report.results
            ]
        else:
            report_payload = []
            used_outputs: set[str] = set()
            with zipfile.ZipFile(
                out_zip_path,
                "w",
                compression=zipfile.ZIP_STORED,
                allowZip64=True,
            ) as out_zf:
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
                    tmp_in = work_dir / f"in_{idx}"
                    try:
                        await _save_upload_to_path(upload, tmp_in)
                        raw = tmp_in.read_bytes()
                        tmp_in.unlink(missing_ok=True)
                        pdf_bytes = convert_cnote_bytes_to_pdf(raw)
                        del raw
                        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf_doc:
                            page_count = len(pdf_doc)
                        out_posix = _dedupe_output_path(out_rel, used_outputs)
                        out_zf.writestr(out_posix, pdf_bytes)
                        del pdf_bytes
                        report_payload.append(
                            {
                                "source": rel_path.as_posix(),
                                "output": out_posix,
                                "success": True,
                                "error": None,
                                "pages": page_count,
                            }
                        )
                    except Exception as exc:
                        tmp_in.unlink(missing_ok=True)
                        report_payload.append(
                            {
                                "source": rel_path.as_posix(),
                                "output": None,
                                "success": False,
                                "error": str(exc),
                                "pages": 0,
                            }
                        )
                    finally:
                        gc.collect()

        headers = _encode_report_header(report_payload)
        return FileResponse(
            path=str(out_zip_path),
            media_type="application/zip",
            filename="converted_pdfs.zip",
            headers=headers,
            background=BackgroundTask(_safe_remove_dir, work_dir),
        )
    except Exception:
        _safe_remove_dir(work_dir)
        raise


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
