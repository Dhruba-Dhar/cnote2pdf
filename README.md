# CollaNote to PDF Converter

Convert `.cnote` and `.cnote.zip` files—or entire nested folder hierarchies—into PDFs while preserving pages, PDF backgrounds, paper templates, embedded images, typed text, and ink/highlighter strokes.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```

## Run Tests

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\pytest.exe -v
```

## Run the Web App

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\uvicorn.exe web.app:app --reload --port 8000
```

Then open `http://127.0.0.1:8000` in your browser to convert single `.cnote` files, folders, or `.zip` archives.

## Python Core API

```python
from pathlib import Path
from cnote_converter import convert_cnote_bytes_to_pdf, convert_directory

# Single file
pdf_bytes = convert_cnote_bytes_to_pdf(Path("note.cnote").read_bytes())
Path("note.pdf").write_bytes(pdf_bytes)

# Entire folder hierarchy
report = convert_directory(Path("input_notes"), Path("output_pdfs"))
```

## Documentation

- [Format Specification](docs/format_spec.md)
- [Architecture & iPad App Plan](docs/architecture_and_ipad_plan.md)
