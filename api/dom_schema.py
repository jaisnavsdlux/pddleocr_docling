"""
dom_schema.py — Unified Document Object Model (DOM) Data Contract
=================================================================
Pydantic v2 models implementing the strict structural hierarchy defined in the
Neuro-Symbolic & Dual-Stream Architecture spec (Section 5).

Hierarchy:
  ParsedDrawingPackage (Root)
    └── ParsedDrawingPage
          ├── PageDimensions
          ├── SheetMetadata
          ├── DrawingViewport  (1..N)
          │    └── AnnotationNode (0..N)
          └── ExtractedTable   (0..N)
               └── TableRow   (0..N)
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


# ─────────────────────────────────────────────────────────────────────────────
# Primitive geometry
# ─────────────────────────────────────────────────────────────────────────────

class BBox(BaseModel):
    """Bounding box in PDF point-space (origin = top-left of page)."""
    x0: float
    top: float
    x1: float
    bottom: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.bottom - self.top

    def to_list(self) -> list[float]:
        return [self.x0, self.top, self.x1, self.bottom]

    @classmethod
    def from_list(cls, v: list[float]) -> "BBox":
        return cls(x0=v[0], top=v[1], x1=v[2], bottom=v[3])


# ─────────────────────────────────────────────────────────────────────────────
# Colour semantics
# ─────────────────────────────────────────────────────────────────────────────

class ColorSemantic(str, Enum):
    RED    = "RED"        # RGB(1,0,0) — Removal / Decommissioning
    GREEN  = "GREEN"      # RGB(0,1,0) or RGB(0,0.8,0) — Proposed Works
    BLUE   = "BLUE"       # RGB(0,0,1) — Existing Infrastructure
    BLACK  = "BLACK"      # Standard drawing annotation
    UNKNOWN = "UNKNOWN"


# ─────────────────────────────────────────────────────────────────────────────
# Annotation node (canvas callout or change keyword)
# ─────────────────────────────────────────────────────────────────────────────

class AnnotationNode(BaseModel):
    """
    A text annotation discovered on the drawing canvas.
    May be a callout tag (e.g. [A1], [ERS1]) or a change keyword
    (e.g. PROPOSED, TO BE REMOVED).
    """
    tag: str                                   # Raw tag or keyword text
    raw_text: str = ""                         # Full surrounding text if available
    bbox: Optional[BBox] = None                # Position in PDF point-space
    zone: str = "canvas"                       # "canvas", "title_block", "schedule"
    source: str = "vector"                     # "vector", "paddleocr"
    angle: float = 0.0                         # Detected text angle (degrees)
    is_boxed: Optional[bool] = None            # True/False from geometry engine; None=not yet checked
    box_type: Optional[str] = None             # "rect" | "surrounding_lines" | None
    excluded_reason: Optional[str] = None      # Why it was excluded from boxing check
    color_semantic: ColorSemantic = ColorSemantic.UNKNOWN
    height_agl: Optional[str] = None          # e.g. "19.0m" — extracted from nearby text
    bearing: Optional[str] = None             # e.g. "0°"
    linked_schedule_tag: Optional[str] = None # FK → ExtractedTable primary key
    source_file: Optional[str] = None         # Source drawing file path
    page_number: Optional[int] = None         # 1-indexed page number
    eval_mode: str = "neuro_symbolic"


# ─────────────────────────────────────────────────────────────────────────────
# Drawing viewport
# ─────────────────────────────────────────────────────────────────────────────

class DrawingViewport(BaseModel):
    """
    A discrete visual canvas region on a drawing sheet
    (e.g. "Tower Elevation", "Cabin Base Layout", "Ring Headframe Plan Detail").
    """
    name: str
    bbox: Optional[BBox] = None                # In PDF point-space
    crop_path: Optional[str] = None            # Absolute path to 300 DPI PNG crop
    annotations: List[AnnotationNode] = Field(default_factory=list)


# ─────────────────────────────────────────────────────────────────────────────
# Table structures (TableFormer output)
# ─────────────────────────────────────────────────────────────────────────────

class TableRow(BaseModel):
    """A single data row from a reconstructed schedule table."""
    cells: Dict[str, str] = Field(default_factory=dict)  # column_header → cell_value

    def get(self, key: str, default: str = "") -> str:
        return self.cells.get(key, default)


class ExtractedTable(BaseModel):
    """
    A fully reconstructed multi-tier schedule grid (Antenna Schedule,
    Equipment Schedule, Drawing Register, Electrical Fault Report, etc.).
    """
    name: str                                  # e.g. "Antenna Schedule", "Drawing Register"
    bbox: Optional[BBox] = None                # Table region in PDF point-space
    headers: List[str] = Field(default_factory=list)
    rows: List[TableRow] = Field(default_factory=list)
    markdown: str = ""                         # Markdown-formatted table for LLM context
    source_page: int = 1
    source_file: str = ""

    def find_row_by_tag(self, tag: str) -> Optional[TableRow]:
        """Find a row where any cell exactly matches the given tag."""
        tag_upper = tag.strip().upper()
        for row in self.rows:
            for v in row.cells.values():
                if v.strip().upper() == tag_upper:
                    return row
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Sheet metadata
# ─────────────────────────────────────────────────────────────────────────────

class SheetMetadata(BaseModel):
    """
    Structured fields extracted from the title block and metadata column
    of a drawing sheet.
    """
    site_number: Optional[str] = None          # e.g. "UK-AN-000050"
    site_name: Optional[str] = None            # e.g. "WHITEHEAD (M)"
    project_number: Optional[str] = None       # e.g. "COL.MOD.UK.0009210"
    btee_number: Optional[str] = None          # e.g. "10023"
    mbnl_number: Optional[str] = None          # e.g. "ANT229"
    drawing_number: Optional[str] = None       # e.g. "02-150"
    sheet_category: Optional[str] = None       # e.g. "150" (Elevation), "300" (Antenna Schedule)
    revision: Optional[str] = None             # e.g. "A", "B"
    status: Optional[str] = None               # e.g. "PROPOSED", "CONSTRUCTION"
    operator: Optional[str] = None             # e.g. "BTEE LTD"
    scale: Optional[str] = None               # e.g. "1:100"
    icnirp_standard: Optional[str] = None     # e.g. "UK-DE-PRO-0020"
    prox5_date: Optional[str] = None          # e.g. "04/08/2025"
    feint_note_present: Optional[bool] = None
    skyline_number: Optional[str] = None


# ─────────────────────────────────────────────────────────────────────────────
# Page dimensions
# ─────────────────────────────────────────────────────────────────────────────

class PageDimensions(BaseModel):
    width_pt: float
    height_pt: float


# ─────────────────────────────────────────────────────────────────────────────
# Parsed drawing page
# ─────────────────────────────────────────────────────────────────────────────

class ParsedDrawingPage(BaseModel):
    """
    Fully parsed representation of one sheet of a telecom engineering drawing.
    Assembled by Stage 6 from all prior stage outputs.
    """
    page_number: int
    dimensions: Optional[PageDimensions] = None
    metadata: SheetMetadata = Field(default_factory=SheetMetadata)
    viewports: List[DrawingViewport] = Field(default_factory=list)
    tables: List[ExtractedTable] = Field(default_factory=list)

    # Raw text layers
    raw_text_vector: str = ""                  # Direct vector text (horizontal)
    raw_text_ocr: str = ""                     # PaddleOCR text (rotated margin ribbons)
    all_words: List[Dict[str, Any]] = Field(default_factory=list)  # unified word token stream

    # Image buffers (paths to cached raster files)
    image_150dpi_path: Optional[str] = None
    image_300dpi_path: Optional[str] = None

    # Provenance
    source_file: str = ""
    sheet_type: str = "general"               # "drawing", "schedule", "register", "schematic", "general"

    def get_all_annotations(self) -> List[AnnotationNode]:
        """Flatten all viewport annotations into a single list."""
        return [ann for vp in self.viewports for ann in vp.annotations]

    def get_all_change_annotations(self) -> List[AnnotationNode]:
        """Return only change-keyword annotations (PROPOSED, REMOVAL, etc.)."""
        CHANGE_TAGS = {
            "PROPOSED", "REMOVAL", "REMOVE", "REMOVED", "UPGRADE", "UPGRADED",
            "NEW", "RELOCATE", "RELOCATED", "INSTALL", "INSTALLED",
            "DEMOLISH", "DEMOLISHED", "DECOMMISSION", "DECOMMISSIONED",
            "CONSTRUCT", "MODIFY", "MODIFIED", "REPLACE", "REPLACED",
        }
        return [a for a in self.get_all_annotations() if a.tag.upper() in CHANGE_TAGS]


# ─────────────────────────────────────────────────────────────────────────────
# Root document package
# ─────────────────────────────────────────────────────────────────────────────

class ParsedDrawingPackage(BaseModel):
    """
    Root DOM node — represents a single PDF drawing file fully parsed.
    """
    document_id: str                           # UUID for this parse run
    file_path: str                             # Absolute path to source PDF
    file_name: str                             # Basename of source PDF
    source_category: str = "unknown"          # "proposed_dwg" | "existing_plans" | "references"
    pages: List[ParsedDrawingPage] = Field(default_factory=list)

    # CAD data (from Stream B DWG/DXF if available)
    dxf_layer_data: Dict[str, List[Dict[str, Any]]] = Field(default_factory=dict)

    def find_table_by_name(self, name_fragment: str) -> Optional[ExtractedTable]:
        """Search all pages for a table whose name contains the fragment."""
        frag = name_fragment.upper()
        for page in self.pages:
            for table in page.tables:
                if frag in table.name.upper():
                    return table
        return None

    def get_all_metadata(self) -> List[SheetMetadata]:
        return [p.metadata for p in self.pages]

    def get_all_annotations(self) -> List[AnnotationNode]:
        return [ann for page in self.pages for ann in page.get_all_annotations()]
