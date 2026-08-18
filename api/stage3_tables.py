"""
stage3_tables.py — Table Grid Reconstruction & Relational Entity Linking
=========================================================================
Stage 3 of the Neuro-Symbolic Pipeline.

TWO COMPONENTS:

1. DOCLING TABLEFORMER
   For each detected schedule table region:
   - TableFormer analyses intersecting vector grid lines + cell text
   - Predicts row dividers, column boundaries, merged cell spans (N×M)
   - Outputs clean row-column grid + Markdown table string
   - Handles complex multi-tier merged headers:
       "MAIN FEEDER TOP TAIL LENGTH", "OVERALL SYSTEM LOSS", etc.

2. RELATIONAL ENTITY LINKER
   - Scans Drawing Canvas words for callout tag patterns:
       ^[A-Z]{1,4}-\d{1,3}$  (e.g. PFC-01, ERS-01, CAB-01)
       ^[A-Z]{1,4}\d{1,3}$   (e.g. A1, A2, ERS1)
       ^CAB\d+$               (e.g. CAB01)
   - Searches all table primary keys (Tag, ID, Item, Equipment Code)
   - Creates bidirectional link: AnnotationNode.linked_schedule_tag → TableRow

Fallback (if Docling not available):
   Plain text table heuristic using pdfplumber words + line geometry.
"""

from __future__ import annotations

import gc
import re
from typing import Any, Dict, List, Optional, Tuple

from dom_schema import ExtractedTable, TableRow, BBox

# ── Callout tag regex patterns (from CP-06 rule spec) ────────────────────────
_TAG_PATTERNS = [
    re.compile(r"^[A-Z]{1,5}-\d{1,3}$"),    # PFC-01, ERS-01, CAB-01
    re.compile(r"^[A-Z]{1,5}\d{1,3}$"),     # A1, A2, ERS1, CAB01
    re.compile(r"^\d{1,3}[A-Z]{1,5}$"),     # 01A, 12B
]

# ── Schedule table name keywords (used to name detected tables) ───────────────
_SCHEDULE_KEYWORDS = [
    "ANTENNA SCHEDULE",
    "EQUIPMENT SCHEDULE",
    "DRAWING REGISTER",
    "ELECTRICAL FAULT REPORT",
    "COOLING CALCULATOR",
    "FEEDER SCHEDULE",
    "CABLE SCHEDULE",
    "PROPOSED TAKEOFF",
    "TAKEOFF TABLE",
    "SIGNAGE KEY",
]

# ── Docling singleton ─────────────────────────────────────────────────────────
_DOCLING_CONVERTER = None


def _get_docling_converter():
    global _DOCLING_CONVERTER
    if _DOCLING_CONVERTER is not None:
        return _DOCLING_CONVERTER
    try:
        from docling.document_converter import DocumentConverter
        _DOCLING_CONVERTER = DocumentConverter()
        print("[Stage3] Docling DocumentConverter loaded.")
    except Exception as exc:
        print(f"[Stage3] Docling not available: {exc}. Using fallback table parser.")
        _DOCLING_CONVERTER = None
    return _DOCLING_CONVERTER


def release_docling():
    global _DOCLING_CONVERTER
    _DOCLING_CONVERTER = None
    gc.collect()


# ─────────────────────────────────────────────────────────────────────────────
# Docling table extraction (primary path)
# ─────────────────────────────────────────────────────────────────────────────

def _docling_extract_tables(pdf_path: str) -> List[ExtractedTable]:
    """
    Use Docling TableFormer to extract all tables from a PDF file.
    Returns a list of ExtractedTable objects with full Markdown representation.
    """
    conv = _get_docling_converter()
    if conv is None:
        return []

    tables: List[ExtractedTable] = []
    try:
        result = conv.convert(pdf_path)
        doc = result.document

        for table_idx, table in enumerate(doc.tables):
            try:
                # Export table to Markdown
                md = table.export_to_markdown()

                # Parse markdown table into headers + rows
                headers, rows = _parse_markdown_table(md)
                if not headers and not rows:
                    continue

                # Determine table name from nearby text or fallback
                name = _infer_table_name(table, table_idx, doc)

                # Get table bounding box from docling metadata
                bbox = None
                try:
                    prov = table.prov[0] if table.prov else None
                    if prov:
                        bb = prov.bbox
                        page_num = prov.page_no
                        bbox = BBox(x0=bb.l, top=bb.t, x1=bb.r, bottom=bb.b)
                except Exception:
                    pass

                tables.append(ExtractedTable(
                    name=name,
                    bbox=bbox,
                    headers=headers,
                    rows=[TableRow(cells=dict(zip(headers, r))) for r in rows],
                    markdown=md,
                    source_page=getattr(table.prov[0], "page_no", 1) if table.prov else 1,
                    source_file=pdf_path,
                ))
            except Exception as exc:
                print(f"[Stage3] Table {table_idx} parse error: {exc}")
                continue

    except Exception as exc:
        print(f"[Stage3] Docling conversion error for {pdf_path}: {exc}")

    return tables


def _infer_table_name(table, idx: int, doc) -> str:
    """
    Heuristic: look for a heading element immediately preceding the table
    in the document element list.
    Falls back to "Table N".
    """
    # Try to find a section heading in docling's element list
    try:
        all_texts = [el.text for el in doc.texts if el.text]
        for text in all_texts:
            for kw in _SCHEDULE_KEYWORDS:
                if kw in text.upper():
                    return text.strip()[:80]
    except Exception:
        pass
    return f"Table {idx + 1}"


def _parse_markdown_table(md: str) -> Tuple[List[str], List[List[str]]]:
    """
    Parse a markdown table string into (headers, rows).
    Handles simple | cell | cell | format and collapsed merged headers.
    """
    lines = [ln.strip() for ln in md.strip().splitlines() if ln.strip()]
    if not lines:
        return [], []

    # Locate the separator line (---|---|...)
    sep_idx = None
    for i, ln in enumerate(lines):
        if re.match(r"^\|?[\s\-:]+[\|\-:]+\s*\|?\s*$", ln):
            sep_idx = i
            break

    if sep_idx is None or sep_idx == 0:
        return [], []

    def _parse_row(line: str) -> List[str]:
        parts = [c.strip() for c in line.strip("|").split("|")]
        return parts

    # Headers = everything above the separator (may be multiple header rows for merged)
    header_rows = lines[:sep_idx]
    # Merge multi-row headers by concatenating with space
    if len(header_rows) == 1:
        headers = _parse_row(header_rows[0])
    else:
        parsed_heads = [_parse_row(r) for r in header_rows]
        max_cols = max(len(r) for r in parsed_heads)
        headers = []
        for col in range(max_cols):
            parts = []
            for row in parsed_heads:
                if col < len(row) and row[col]:
                    parts.append(row[col])
            headers.append(" ".join(parts).strip() or f"Col{col+1}")

    # Data rows = everything after separator
    rows = [_parse_row(ln) for ln in lines[sep_idx + 1:] if "|" in ln]

    # Pad or trim rows to match header count
    n_cols = len(headers)
    rows = [
        (r + [""] * n_cols)[:n_cols]
        for r in rows
        if any(c.strip() for c in r)
    ]
    return headers, rows


# ─────────────────────────────────────────────────────────────────────────────
# Fallback: heuristic table parser from pdfplumber word stream
# ─────────────────────────────────────────────────────────────────────────────

def _fallback_heuristic_tables(
    page_records: List[Dict[str, Any]],
) -> List[ExtractedTable]:
    """
    When Docling is unavailable: detect schedule tables from vector word streams
    by identifying dense horizontal-row clusters near grid lines.
    Produces simpler but still functional ExtractedTable objects.
    """
    tables: List[ExtractedTable] = []

    for page in page_records:
        raw_text = page.get("raw_text", "")
        page_num = page.get("page_number", 1)
        source   = page.get("source_file", "")

        # Detect schedule table presence by keyword density
        raw_upper = raw_text.upper()
        matched_kw: List[str] = [kw for kw in _SCHEDULE_KEYWORDS if kw in raw_upper]
        if not matched_kw:
            continue

        # Simple row-detection: group words by Y coordinate proximity
        words = page.get("all_words_unified") or page.get("vector_words", [])
        if not words:
            continue

        rows_by_y: Dict[int, List[str]] = {}
        for w in words:
            y_bucket = int(round(w.get("top", 0) / 10)) * 10
            rows_by_y.setdefault(y_bucket, []).append(w.get("text", ""))

        sorted_ys = sorted(rows_by_y.keys())
        if len(sorted_ys) < 3:
            continue

        # First row → headers; rest → data rows
        headers = rows_by_y[sorted_ys[0]][:16]  # cap at 16 columns
        data_rows: List[TableRow] = []
        for y in sorted_ys[1:]:
            cells = rows_by_y[y][:len(headers)]
            cells += [""] * (len(headers) - len(cells))
            if any(c.strip() for c in cells):
                data_rows.append(TableRow(cells=dict(zip(headers, cells))))

        name = matched_kw[0]
        # Build simple markdown
        md_lines = ["| " + " | ".join(headers) + " |"]
        md_lines.append("| " + " | ".join(["---"] * len(headers)) + " |")
        for dr in data_rows:
            md_lines.append("| " + " | ".join(dr.cells.get(h, "") for h in headers) + " |")

        tables.append(ExtractedTable(
            name=name,
            headers=headers,
            rows=data_rows,
            markdown="\n".join(md_lines),
            source_page=page_num,
            source_file=source,
        ))

    return tables


# ─────────────────────────────────────────────────────────────────────────────
# Relational Entity Linker
# ─────────────────────────────────────────────────────────────────────────────

def is_callout_tag(text: str) -> bool:
    """Return True if the text matches a callout/label-ID pattern."""
    t = text.strip().upper()
    return any(pat.match(t) for pat in _TAG_PATTERNS)


def link_canvas_tags_to_tables(
    canvas_words: List[Dict[str, Any]],
    tables: List[ExtractedTable],
) -> Dict[str, Optional[Dict[str, str]]]:
    """
    For each callout tag found in canvas_words, search all ExtractedTable rows
    for a matching primary key cell.

    Returns dict: tag_text → matched row cells dict (or None if no match).
    """
    links: Dict[str, Optional[Dict[str, str]]] = {}

    callout_tags = [
        w for w in canvas_words
        if is_callout_tag(w.get("text", ""))
    ]

    for w in callout_tags:
        tag = w["text"].strip().upper()
        if tag in links:
            continue
        matched = None
        for table in tables:
            row = table.find_row_by_tag(tag)
            if row:
                matched = row.cells
                break
        links[tag] = matched

    return links


# ─────────────────────────────────────────────────────────────────────────────
# Public entry point
# ─────────────────────────────────────────────────────────────────────────────

def run_stage3_tables(
    pdf_path: str,
    page_records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Run table reconstruction + entity linking for one PDF file.

    Args:
      pdf_path     : absolute path to the PDF (for Docling)
      page_records : Stage 1+2 output for this file (list of page dicts)

    Returns:
      {
        tables        : list[ExtractedTable],
        tag_links     : dict[str, Optional[dict]],   # tag → row cells
        table_backend : str,                          # "docling" | "heuristic"
      }
    """
    # Try Docling first
    tables = _docling_extract_tables(pdf_path)
    backend = "docling"

    if not tables:
        print(f"[Stage3] Docling returned 0 tables for {pdf_path}. Using heuristic fallback.")
        tables = _fallback_heuristic_tables(page_records)
        backend = "heuristic"

    print(f"[Stage3] Extracted {len(tables)} table(s) from {pdf_path} [{backend}]")

    # Gather all canvas words across all pages
    all_canvas_words: List[Dict[str, Any]] = []
    for page in page_records:
        all_canvas_words.extend(page.get("canvas_words", []))

    tag_links = link_canvas_tags_to_tables(all_canvas_words, tables)
    print(f"[Stage3] Linked {len(tag_links)} canvas callout tag(s) to schedule rows.")

    release_docling()
    return {
        "tables":        tables,
        "tag_links":     tag_links,
        "table_backend": backend,
    }
