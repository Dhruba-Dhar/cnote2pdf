"""Typed intermediate models for decoded CollaNote documents."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class ColorRGBA:
    """Normalized RGBA color in [0.0, 1.0]."""

    r: float
    g: float
    b: float
    a: float = 1.0


@dataclass(frozen=True, slots=True)
class StrokePoint:
    """A single sampled point along an ink stroke in page coordinates."""

    x: float
    y: float
    width: float
    timestamp: float = 0.0


@dataclass(slots=True)
class InkStroke:
    """A decoded _dkDrawing stroke."""

    stroke_id: str
    points: list[StrokePoint]
    width: float
    color: ColorRGBA
    ink_type: int
    timestamp: float = 0.0

    @property
    def is_highlighter(self) -> bool:
        """Heuristic based on verified samples: ink_type 5, 27, 29 or alpha < 0.95."""
        return self.ink_type in (5, 27, 29) or self.color.a < 0.95


@dataclass(frozen=True, slots=True)
class PdfPointer:
    """Maps a .cpage to an embedded <pdfIndex>.pdf page."""

    pdf_index: int
    page_index: int


@dataclass(slots=True)
class ImageAttachment:
    """An embedded image attachment (WebP/PNG/JPEG) on a page."""

    attachment_id: str
    width_norm: float
    height_norm: float
    center_x_norm: float
    center_y_norm: float
    rotated_degree: float
    image_bytes: bytes


@dataclass(frozen=True, slots=True)
class TextSpan:
    """Styled text run extracted from NSAttributedString."""

    text: str
    font_name: str | None = None
    font_size: float | None = None
    color: ColorRGBA | None = None
    alignment: int | None = None


@dataclass(slots=True)
class TextAttachment:
    """A typed text box attachment on a page."""

    attachment_id: str
    width_norm: float
    height_norm: float
    center_x_norm: float
    center_y_norm: float
    rotated_degree: float
    full_text: str
    spans: list[TextSpan] = field(default_factory=list)


@dataclass(slots=True)
class CNotePage:
    """Represents a single decoded .cpage entry."""

    index: int
    page_id: str
    width: float
    height: float
    strokes: list[InkStroke] = field(default_factory=list)
    images: list[ImageAttachment] = field(default_factory=list)
    texts: list[TextAttachment] = field(default_factory=list)
    pdf_pointer: PdfPointer | None = None
    paper_or_template: str | None = None


@dataclass(slots=True)
class CNoteDocument:
    """Represents a decoded CollaNote (.cnote / .cnote.zip) note."""

    note_id: str
    title: str
    page_width: float
    page_height: float
    pages: list[CNotePage] = field(default_factory=list)
    embedded_pdfs: dict[int, bytes] = field(default_factory=dict)
