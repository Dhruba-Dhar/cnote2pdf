# Architecture & iPad App Extension Plan

## 1. Decoupled Core Architecture

The converter is structured so all `.cnote` / `.cpage` parsing and PDF rendering live in a pure-bytes core library (`src/cnote_converter`), completely independent of HTTP, filesystem UI, or web frameworks:

- `models.py`: Typed dataclasses (`CNoteDocument`, `CNotePage`, `InkStroke`, `StrokePoint`, `ImageAttachment`, `TextAttachment`, `PdfPointer`).
- `parser.py`: Reads `.cnote` / `.cnote.zip` archives in memory, resolves `note without pdf.cnote`, sorts `0.cpage`..`N.cpage`, and extracts `0.pdf`..`K.pdf`.
- `protobuf_decoder.py`: Zero-dependency Protobuf wire decoder for `_dkDrawing` strokes (coordinates, per-point widths, RGBA colors, `inkType`).
- `bplist_text.py`: `NSKeyedArchiver` (`bplist00`) decoder for `NSAttributedString` text attachments.
- `renderer.py`: 4-layer PyMuPDF + Pillow PDF renderer (PDF/template background -> images -> typed text -> highlighters & ink).
- `batch.py`: Hierarchy-preserving conversion for directories (`convert_directory`) and `.zip` folder trees (`convert_archive_tree_bytes`), plus `convert_cnote_bytes_to_pdf(data: bytes) -> bytes`.

## 2. Hosted Website (`web/`)

- `web/app.py`: Thin FastAPI wrapper exposing:
  - `GET /`: Web UI (`web/static/index.html`) supporting single-file, folder-tree (`webkitdirectory`), and `.zip` archive uploads.
  - `GET /api/health`: Health check.
  - `POST /api/convert/single`: Converts a single `.cnote` / `.cnote.zip` to PDF bytes.
  - `POST /api/convert/batch`: Converts a `.zip` folder archive or multi-file `relative_paths` upload into a hierarchy-preserving `converted_pdfs.zip` with an `X-Conversion-Report` header.

## 3. Extending to the iPad App Experience

Because `cnote_converter` operates on `bytes -> bytes` and preserves relative folder paths, there are two clean paths to an iPadOS app:

1. **Hosted API Client (Fastest Time-to-Market):**
   - SwiftUI iPad app uses `UIDocumentPickerViewController` (with `asCopy: false` + security-scoped URLs) to select individual `.cnote` files or entire folders.
   - The app walks the folder tree via `FileManager.enumerator`, sends either individual files to `POST /api/convert/single` or a zipped folder to `POST /api/convert/batch`, and writes the returned PDFs back into the user's chosen destination folder preserving the exact relative hierarchy.
2. **Fully Offline On-Device Core (Swift / PDFKit):**
   - Port the 4 core modules (`parser.py`, `protobuf_decoder.py`, `bplist_text.py`, `renderer.py`) directly to Swift using `ZIPFoundation` (for `.cnote` archives), `SwiftProtobuf` (or a small wire reader matching `docs/format_spec.md`), `NSKeyedUnarchiver` (native on iPadOS for `attStringData`!), and `CoreGraphics` / `PDFKit` (`UIGraphicsPDFRenderer`) for 4-layer rendering.
   - Having `docs/format_spec.md` and `tests/test_converter.py` as the reference specification ensures 1:1 parity between the web converter and the native iPad engine.
