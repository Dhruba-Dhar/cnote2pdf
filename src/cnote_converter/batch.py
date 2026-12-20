"""Batch conversion utilities preserving exact folder hierarchy."""

from __future__ import annotations

import gc
import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from cnote_converter.parser import parse_cnote_bytes
from cnote_converter.renderer import render_document_to_pdf_bytes


def convert_cnote_bytes_to_pdf(data: bytes) -> bytes:
    """Convert raw .cnote or .cnote.zip bytes into PDF bytes."""
    doc = parse_cnote_bytes(data)
    return render_document_to_pdf_bytes(doc)


def is_cnote_filename(filename: str) -> bool:
    """Return True if filename is a .cnote or .cnote.zip file."""
    lower = filename.lower()
    return lower.endswith(".cnote.zip") or lower.endswith(".cnote")


def to_pdf_relative_path(rel_path: Path) -> Path:
    """Map `<dir>/<name>.cnote` or `<dir>/<name>.cnote.zip` to `<dir>/<name>.pdf`."""
    name = rel_path.name
    lower = name.lower()
    if lower.endswith(".cnote.zip"):
        stem = name[: -len(".cnote.zip")]
    elif lower.endswith(".cnote"):
        stem = name[: -len(".cnote")]
    else:
        stem = rel_path.stem
    return rel_path.with_name(f"{stem}.pdf")


@dataclass(slots=True)
class FileConversionResult:
    source_rel_path: str
    output_rel_path: str | None
    success: bool
    error: str | None = None
    page_count: int = 0


@dataclass(slots=True)
class BatchConversionReport:
    results: list[FileConversionResult] = field(default_factory=list)

    @property
    def succeeded(self) -> int:
        return sum(1 for r in self.results if r.success)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if not r.success)


def convert_directory(input_dir: Path, output_dir: Path) -> BatchConversionReport:
    """Recursively convert all .cnote / .cnote.zip files in input_dir into output_dir,
    preserving the exact relative folder hierarchy without mutating input_dir.
    """
    report = BatchConversionReport()
    for src_file in sorted(p for p in input_dir.rglob("*") if p.is_file()):
        rel = src_file.relative_to(input_dir)
        if not is_cnote_filename(src_file.name):
            continue
        out_rel = to_pdf_relative_path(rel)
        out_file = output_dir / out_rel
        try:
            doc = parse_cnote_bytes(src_file.read_bytes())
            pdf_bytes = render_document_to_pdf_bytes(doc)
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_bytes(pdf_bytes)
            report.results.append(
                FileConversionResult(
                    source_rel_path=rel.as_posix(),
                    output_rel_path=out_rel.as_posix(),
                    success=True,
                    page_count=len(doc.pages),
                )
            )
        except Exception as exc:
            report.results.append(
                FileConversionResult(
                    source_rel_path=rel.as_posix(),
                    output_rel_path=None,
                    success=False,
                    error=str(exc),
                )
            )
    return report


def convert_archive_file_to_zip(
    in_zip_path: Path,
    out_zip_path: Path,
) -> BatchConversionReport:
    """Stream-convert a ZIP archive on disk to a new ZIP on disk with minimal RAM usage.

    Uses ZIP_STORED (PDFs are already deflate-compressed internally) and allowZip64=True
    so archives from 100 MB to 1 GB+ convert quickly without exhausting memory.
    """
    report = BatchConversionReport()
    with (
        zipfile.ZipFile(in_zip_path, "r", allowZip64=True) as in_zf,
        zipfile.ZipFile(
            out_zip_path,
            "w",
            compression=zipfile.ZIP_STORED,
            allowZip64=True,
        ) as out_zf,
    ):
        for info in in_zf.infolist():
            if info.is_dir():
                continue
            rel = Path(info.filename)
            if not is_cnote_filename(rel.name):
                continue
            out_rel = to_pdf_relative_path(rel)
            try:
                raw_entry = in_zf.read(info.filename)
                doc = parse_cnote_bytes(raw_entry)
                del raw_entry
                page_count = len(doc.pages)
                pdf_bytes = render_document_to_pdf_bytes(doc)
                del doc
                out_zf.writestr(out_rel.as_posix(), pdf_bytes)
                del pdf_bytes
                report.results.append(
                    FileConversionResult(
                        source_rel_path=rel.as_posix(),
                        output_rel_path=out_rel.as_posix(),
                        success=True,
                        page_count=page_count,
                    )
                )
            except Exception as exc:
                report.results.append(
                    FileConversionResult(
                        source_rel_path=rel.as_posix(),
                        output_rel_path=None,
                        success=False,
                        error=str(exc),
                    )
                )
            finally:
                gc.collect()

    return report


def convert_archive_tree_bytes(archive_zip_bytes: bytes) -> tuple[bytes, BatchConversionReport]:
    """Convert a ZIP archive containing a nested folder hierarchy of .cnote / .cnote.zip
    files into a new ZIP archive containing the converted PDFs in the exact same hierarchy.
    """
    report = BatchConversionReport()
    out_buf = io.BytesIO()

    with (
        zipfile.ZipFile(io.BytesIO(archive_zip_bytes), "r", allowZip64=True) as in_zf,
        zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as out_zf,
    ):
        for info in in_zf.infolist():
            if info.is_dir():
                continue
            rel = Path(info.filename)
            if not is_cnote_filename(rel.name):
                continue
            out_rel = to_pdf_relative_path(rel)
            try:
                doc = parse_cnote_bytes(in_zf.read(info.filename))
                pdf_bytes = render_document_to_pdf_bytes(doc)
                out_zf.writestr(out_rel.as_posix(), pdf_bytes)
                report.results.append(
                    FileConversionResult(
                        source_rel_path=rel.as_posix(),
                        output_rel_path=out_rel.as_posix(),
                        success=True,
                        page_count=len(doc.pages),
                    )
                )
            except Exception as exc:
                report.results.append(
                    FileConversionResult(
                        source_rel_path=rel.as_posix(),
                        output_rel_path=None,
                        success=False,
                        error=str(exc),
                    )
                )

    return out_buf.getvalue(), report
