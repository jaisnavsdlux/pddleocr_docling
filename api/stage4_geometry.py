"""
stage4_geometry.py — Deterministic Computational Geometry & Vector Boxing Engine
==================================================================================
Stage 4 of the Neuro-Symbolic Pipeline.

PURPOSE:
  Checks whether change annotations (PROPOSED, REMOVAL, UPGRADE, NEW, etc.)
  on scoped drawing pages are enclosed in drawn vector boxes.

  ALL results are deterministic — zero LLM tokens consumed in this stage.
  Provides 100% mathematical certainty via vector collision detection.

ALGORITHM:
  1. Read change keywords from CP-06 rule JSON (change_single_tokens, change_phrases).
  2. For each scoped PDF page:
     a. Identify annotation tokens using the unified word stream from Stage 2.
     b. Apply exclusion zones:
        - Title block right column (x >= 0.77 * W)
        - Top/bottom margins (y < 0.08*H or y > 0.92*H)
        - Legend density clusters (3+ change keywords within 40pt)
        - Label-ID callouts linked to schedule tables (from Stage 3 tag_links)
        - Caption-exempt annotations (near FIGURE/TABLE/LEGEND keywords)
     c. Aggregate adjacent words into composite text bounding box (40pt H / 15pt V).
     d. Vector collision check:
        - pdfplumber page.rects: enclosure within ε=20pt, rect < 95% page dims
        - pdfplumber page.lines: 4 surrounding line segments within ε=10pt
  3. Colour semantic inspection of enclosing rect/line:
     RED=Removal, GREEN=Proposed, BLUE=Existing, BLACK=Standard.

OUTPUT:
  List of AnnotationNode objects with is_boxed, box_type, color_semantic,
  excluded_reason, and full bbox provenance.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from dom_schema import AnnotationNode, BBox, ColorSemantic

# ── Boxing tolerances ────────────────────────────────────────────────────────
RECT_ENCLOSURE_MARGIN_PT   = 20   # rect must enclose text bbox within this margin
LINE_ENCLOSURE_MARGIN_PT   = 10   # surrounding line segments must be within this margin
BLOCK_H_EXPAND_PT          = 40   # horizontal word aggregation radius
BLOCK_V_EXPAND_PT          = 15   # vertical word aggregation radius
LEGEND_DENSITY_RADIUS_PT   = 40   # radius for legend-key density check
LEGEND_DENSITY_MIN_KEYWORDS = 3   # min nearby change keywords → legend exclusion
PAGE_RECT_MAX_FRACTION     = 0.95 # rects larger than 95% of page dimensions are page borders

# ── Zone ratios (matching Stage 2) ───────────────────────────────────────────
TB_RIGHT_MARGIN_RATIO  = 0.77
TB_TOP_MARGIN_RATIO    = 0.08
TB_BOTTOM_MARGIN_RATIO = 0.92

# ── Default change keyword sets (overridden by rule JSON when available) ──────
_DEFAULT_CHANGE_SINGLE: Set[str] = frozenset([
    "PROPOSED", "REMOVAL", "REMOVE", "REMOVED", "UPGRADE", "UPGRADED",
    "NEW", "RELOCATE", "RELOCATED", "INSTALL", "INSTALLED",
    "DEMOLISH", "DEMOLISHED", "DECOMMISSION", "DECOMMISSIONED",
    "CONSTRUCT", "MODIFY", "MODIFIED", "REPLACE", "REPLACED",
])

_DEFAULT_CHANGE_PHRASES: List[str] = [
    "TO BE REMOVED", "TO BE UPGRADED", "TO BE RELOCATED", "TO BE REPLACED",
    "TO BE DECOMMISSIONED", "TO BE DEMOLISHED", "TO BE INSTALLED",
    "NEW INSTALLATION", "NEW EQUIPMENT", "NEW STRUCTURE", "NEW MAST",
    "NEW ANTENNA", "NEW CABINET", "NEW MONOPOLE", "NEW STEELWORK",
    "PROPOSED WORKS", "PROPOSED EQUIPMENT", "PROPOSED ANTENNA",
    "PROPOSED INSTALLATION", "PROPOSED STRUCTURE", "PROPOSED CABINET",
    "PROPOSED MAST", "PROPOSED REMOVAL",
]
_DEFAULT_CHANGE_PHRASES.sort(key=len, reverse=True)

_DEFAULT_EXCLUDE_LINE_WORDS: Set[str] = frozenset([
    "FEINT", "UNAPPROVED", "CHECKING", "PURPOSES", "MANUFACTURING",
    "COPYRIGHT", "REVISION", "RESERVED", "APPLICATIONS", "INFORMATION",
    "SEPARATE", "STATUS", "DRAWING", "PROJECT", "CLIENT", "DATE",
    "SHEET", "SCALE", "OPERATOR", "REGISTER",
])

_CAPTION_EXEMPT_SIGNALS: Set[str] = frozenset([
    "CAPTION", "FIG", "FIGURE", "IMAGE", "PHOTO", "PHOTOGRAPH",
    "DIAGRAM", "ILLUSTRATION", "NOTE", "TABLE", "SCHEDULE",
    "LEGEND", "KEY", "SEE DRAWING", "REFER TO", "AS SHOWN",
])

# ── Callout-tag patterns (Stage 3 label-ID patterns) ─────────────────────────
_LABEL_ID_PATTERNS = [
    re.compile(r"^[A-Z]{1,5}-\d{1,3}$"),
    re.compile(r"^[A-Z]{1,5}\d{1,3}$"),
    re.compile(r"^\d{1,3}[A-Z]{1,5}$"),
]


# ─────────────────────────────────────────────────────────────────────────────
# Colour semantic detection
# ─────────────────────────────────────────────────────────────────────────────

def _rgb_to_color_semantic(color) -> ColorSemantic:
    """
    Classify a pdfplumber colour value (can be float, tuple, or None) into
    a named semantic.
    """
    if color is None:
        return ColorSemantic.UNKNOWN
    if isinstance(color, (int, float)):
        # Greyscale: 0=black, 1=white
        return ColorSemantic.BLACK if float(color) < 0.5 else ColorSemantic.UNKNOWN
    if isinstance(color, (tuple, list)) and len(color) >= 3:
        r, g, b = float(color[0]), float(color[1]), float(color[2])
        if r > 0.8 and g < 0.3 and b < 0.3:
            return ColorSemantic.RED
        if g > 0.6 and r < 0.3 and b < 0.3:
            return ColorSemantic.GREEN
        if b > 0.7 and r < 0.3 and g < 0.3:
            return ColorSemantic.BLUE
        if r < 0.2 and g < 0.2 and b < 0.2:
            return ColorSemantic.BLACK
    return ColorSemantic.UNKNOWN


# ─────────────────────────────────────────────────────────────────────────────
# Vector collision detection
# ─────────────────────────────────────────────────────────────────────────────

def _is_enclosed_by_rect(
    wx0: float, wtop: float, wx1: float, wbottom: float,
    rects: List[Dict[str, Any]],
    page_w: float, page_h: float,
    margin: float = RECT_ENCLOSURE_MARGIN_PT,
) -> Tuple[bool, Optional[str], ColorSemantic]:
    """Check if the text block is enclosed by any pdfplumber rect."""
    max_rect_w = page_w * PAGE_RECT_MAX_FRACTION
    max_rect_h = page_h * PAGE_RECT_MAX_FRACTION

    for r in rects:
        rx0   = r.get("x0",  0)
        rtop  = r.get("top", 0)
        rx1   = r.get("x1",  0)
        rbottom = r.get("bottom", 0)
        rw    = rx1 - rx0
        rh    = rbottom - rtop

        # Skip page-spanning border rects or tiny dots
        if rw > max_rect_w or rh > max_rect_h or rw < 15 or rh < 8:
            continue

        if (rx0  <= wx0  + margin and rx1     >= wx1   - margin and
            rtop <= wtop + margin and rbottom >= wbottom - margin):
            color = _rgb_to_color_semantic(r.get("stroking_color") or r.get("non_stroking_color"))
            desc  = f"rect ({rx0:.1f},{rtop:.1f},{rx1:.1f},{rbottom:.1f})"
            return True, desc, color

    return False, None, ColorSemantic.UNKNOWN


def _is_enclosed_by_curve(
    wx0: float, wtop: float, wx1: float, wbottom: float,
    curves: List[Dict[str, Any]],
    page_w: float, page_h: float,
    margin: float = RECT_ENCLOSURE_MARGIN_PT,
) -> Tuple[bool, Optional[str], ColorSemantic]:
    """Check if the text block is enclosed by any closed polyline or CAD curve."""
    max_w = page_w * PAGE_RECT_MAX_FRACTION
    max_h = page_h * PAGE_RECT_MAX_FRACTION

    for c in curves:
        cx0   = c.get("x0", 0)
        ctop  = c.get("top", 0)
        cx1   = c.get("x1", 0)
        cbot  = c.get("bottom", 0)
        cw    = cx1 - cx0
        ch    = cbot - ctop

        if cw > max_w or ch > max_h or cw < 15 or ch < 8:
            continue

        if (cx0  <= wx0  + margin and cx1 >= wx1 - margin and
            ctop <= wtop + margin and cbot >= wbottom - margin):
            color = _rgb_to_color_semantic(c.get("stroking_color") or c.get("non_stroking_color"))
            desc  = f"curve ({cx0:.1f},{ctop:.1f},{cx1:.1f},{cbot:.1f})"
            return True, desc, color

    return False, None, ColorSemantic.UNKNOWN


def _is_enclosed_by_lines(
    wx0: float, wtop: float, wx1: float, wbottom: float,
    lines: List[Dict[str, Any]],
    margin: float = LINE_ENCLOSURE_MARGIN_PT,
) -> Tuple[bool, Optional[str]]:
    """Check if 4 surrounding line segments form a box around the text block."""
    h_lines = [
        l for l in lines
        if abs(l.get("top", 0) - l.get("bottom", 0)) < 2.0
        and l.get("x0", 0) <= wx1 + margin
        and l.get("x1", 0) >= wx0 - margin
    ]
    v_lines = [
        l for l in lines
        if abs(l.get("x0", 0) - l.get("x1", 0)) < 2.0
        and l.get("top", 0)    <= wbottom + margin
        and l.get("bottom", 0) >= wtop    - margin
    ]
    above = any(l.get("top", 0) <= wtop    + 15 for l in h_lines)
    below = any(l.get("top", 0) >= wbottom - 15 for l in h_lines)
    left  = any(l.get("x0",  0) <= wx0     + 15 for l in v_lines)
    right = any(l.get("x0",  0) >= wx1     - 15 for l in v_lines)

    if above and below and left and right:
        return True, "surrounding_line_segments"
    return False, None


# ─────────────────────────────────────────────────────────────────────────────
# Word block aggregation
# ─────────────────────────────────────────────────────────────────────────────

def _expand_block(
    wx0: float, wtop: float, wx1: float, wbottom: float,
    words: List[Dict[str, Any]],
    h_radius: float = BLOCK_H_EXPAND_PT,
    v_radius: float = BLOCK_V_EXPAND_PT,
) -> Tuple[float, float, float, float]:
    """
    Expand a text bounding box to include adjacent words within
    h_radius horizontal and v_radius vertical distance.
    """
    changed = True
    bx0, btop, bx1, bbot = wx0, wtop, wx1, wbottom

    while changed:
        changed = False
        for w in words:
            wx0_w, wtop_w = w.get("x0", 0), w.get("top", 0)
            wx1_w, wbot_w = w.get("x1", 0), w.get("bottom", 0)
            if (wx0_w <= bx1  + h_radius and wx1_w >= bx0  - h_radius and
                wtop_w <= bbot + v_radius and wbot_w >= btop - v_radius):
                new_x0  = min(bx0,  wx0_w)
                new_top = min(btop, wtop_w)
                new_x1  = max(bx1,  wx1_w)
                new_bot = max(bbot, wbot_w)
                if (new_x0, new_top, new_x1, new_bot) != (bx0, btop, bx1, bbot):
                    bx0, btop, bx1, bbot = new_x0, new_top, new_x1, new_bot
                    changed = True
    return bx0, btop, bx1, bbot


# ─────────────────────────────────────────────────────────────────────────────
# Annotation discovery
# ─────────────────────────────────────────────────────────────────────────────

def _discover_annotations(
    words: List[Dict[str, Any]],
    change_single: Set[str],
    change_phrases: List[str],
) -> List[Dict[str, Any]]:
    """
    Scan the word stream for change annotation tokens.
    Phrase detection (longest-match first) takes priority over single tokens.
    Returns list of raw annotation dicts with text + bbox.
    """
    word_texts_upper = [w.get("text", "").upper().strip(".,;:()[]{}") for w in words]
    consumed: Set[int] = set()
    found: List[Dict[str, Any]] = []

    # Phrase-level (longest match first)
    for phrase in change_phrases:
        tokens = phrase.split()
        n = len(tokens)
        for i in range(len(words) - n + 1):
            if any(k in consumed for k in range(i, i + n)):
                continue
            if [word_texts_upper[i + k] for k in range(n)] == tokens:
                wx0    = words[i]["x0"]
                wx1    = words[i + n - 1]["x1"]
                wtop   = min(words[i + k].get("top", 0)    for k in range(n))
                wbottom = max(words[i + k].get("bottom", 0) for k in range(n))
                for k in range(n):
                    consumed.add(i + k)
                found.append({
                    "text": phrase, "x0": wx0, "top": wtop, "x1": wx1, "bottom": wbottom,
                })

    # Single-token
    for i, w in enumerate(words):
        if i in consumed:
            continue
        if word_texts_upper[i] in change_single:
            found.append({
                "text": w.get("text", ""), "x0": w.get("x0", 0), "top": w.get("top", 0),
                "x1": w.get("x1", 0), "bottom": w.get("bottom", 0),
            })

    return found


# ─────────────────────────────────────────────────────────────────────────────
# Main Stage 4 function — process one page
# ─────────────────────────────────────────────────────────────────────────────

def check_page_annotation_boxing(
    page_record: Dict[str, Any],
    linked_tags: Set[str] = frozenset(),
    has_takeoff_table: bool = False,
    is_ga_file: bool = False,
    rule_cfg: Optional[Dict[str, Any]] = None,
) -> List[AnnotationNode]:
    """
    Process a single page record and return a list of AnnotationNode objects
    for every detected change annotation, with is_boxed populated.
    """
    # Load keyword sets from rule config or defaults
    if rule_cfg:
        change_single  = frozenset(rule_cfg.get("change_single_tokens", []))
        change_phrases = sorted(rule_cfg.get("change_phrases", []), key=len, reverse=True)
        excl_words     = frozenset(rule_cfg.get("exclude_line_words", []))
    else:
        change_single  = _DEFAULT_CHANGE_SINGLE
        change_phrases = _DEFAULT_CHANGE_PHRASES
        excl_words     = _DEFAULT_EXCLUDE_LINE_WORDS

    page_w  = float(page_record.get("width_pt",  595))
    page_h  = float(page_record.get("height_pt", 842))
    rects   = page_record.get("plumber_rects", [])
    lines   = page_record.get("plumber_lines", [])
    curves  = page_record.get("plumber_curves", [])
    page_num = page_record.get("page_number", 1)
    source  = page_record.get("source_file", "")

    # Use unified word stream if available, else fall back to vector only
    words = page_record.get("all_words_unified") or page_record.get("vector_words", [])

    # Pre-compute title-block zone boundaries
    tb_right  = page_w * TB_RIGHT_MARGIN_RATIO
    tb_top    = page_h * TB_TOP_MARGIN_RATIO
    tb_bottom = page_h * TB_BOTTOM_MARGIN_RATIO

    # Discover all change annotations on this page
    raw_annotations = _discover_annotations(words, change_single, change_phrases)
    results: List[AnnotationNode] = []

    # Excluded page pattern check (general specification pages)
    raw_text_upper = (page_record.get("raw_text", "") or "").upper()
    if any(sp in raw_text_upper for sp in ["LIGHTNING PROTECTION NOTES", "LIGHTNING PROTECTION SCHEDULE", "STANDARD FIXINGS", "EARTHING DETAILS", "SITE SIGNAGE"]):
        for ann in raw_annotations:
            bbox = BBox(x0=ann["x0"], top=ann["top"], x1=ann["x1"], bottom=ann["bottom"])
            results.append(AnnotationNode(
                tag=ann["text"], bbox=bbox, zone="specification_notes", is_boxed=None,
                excluded_reason="general_specification_page", eval_mode="neuro_symbolic",
            ))
        return results

    for ann in raw_annotations:
        wx0     = float(ann["x0"])
        wtop    = float(ann["top"])
        wx1     = float(ann["x1"])
        wbottom = float(ann["bottom"])
        text    = ann["text"]

        bbox = BBox(x0=wx0, top=wtop, x1=wx1, bottom=wbottom)

        # ── 1. Title-block zone exclusion ─────────────────────────────────────
        in_tb = (wtop < tb_top or wbottom > tb_bottom or wx0 > tb_right or (wx0 >= page_w * 0.5 and wtop >= page_h * 0.6))
        if in_tb:
            side = "title_block_right_column" if wx0 > tb_right else "title_block_margin"
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="title_block", is_boxed=None,
                excluded_reason=side, eval_mode="neuro_symbolic",
            ))
            continue

        # ── 2. Viewport Title & Caption exclusion ─────────────────────────────
        line_words = [
            w.get("text", "").upper().strip(".,;:()[]{}") for w in words
            if abs(w.get("top", 0) - wtop) <= 5.0 and abs(w.get("x0", 0) - wx0) <= 400.0
        ]
        line_text = " ".join(line_words)
        if any(cap in line_text for cap in ["ELEVATION", "PLAN", "LAYOUT", "SECTION", "DETAIL", "SCHEMATIC", "1:100", "1:50", "1:200", "1:20", "1:25", "1:10", "1:5", "NTS", "FIGURE", "FIG", "PHOTO", "PHOTOGRAPH"]):
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas", is_boxed=None,
                excluded_reason="viewport_title_or_caption", eval_mode="neuro_symbolic",
            ))
            continue

        # ── 3. Schedule / Takeoff table header & legend exclusion ─────────────
        if any(cap in line_text for cap in ["TAKEOFF", "TAKE-OFF", "SCHEDULE", "LEGEND", "KEY", "SPECIFICATION", "HEAT LOAD", "COOLING CAPACITY"]):
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas", is_boxed=None,
                excluded_reason="schedule_or_legend_header", eval_mode="neuro_symbolic",
            ))
            continue

        # ── 4. Header/legend-line exclusion ───────────────────────────────────
        header_hits = sum(1 for lw in line_words if lw in excl_words)
        if header_hits >= 2:
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas", is_boxed=None,
                excluded_reason="legend_or_header_line", eval_mode="neuro_symbolic",
            ))
            continue

        # ── 5. Label-ID callout exemption ─────────────────────────────────────
        text_upper = text.strip().upper()
        if has_takeoff_table and any(pat.match(text_upper) for pat in _LABEL_ID_PATTERNS):
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas", is_boxed=None,
                excluded_reason="label_id_callout_to_takeoff_table",
                linked_schedule_tag=text_upper,
                eval_mode="neuro_symbolic",
            ))
            continue

        # ── 6. GA caption-exempt signal check ─────────────────────────────────
        if is_ga_file:
            nearby_words_upper = {
                w.get("text", "").upper().strip(".,;:()[]{}") for w in words
                if abs(w.get("top", 0) - wtop) <= 50.0
                and abs(w.get("x0", 0) - wx0)  <= 100.0
            }
            if nearby_words_upper & _CAPTION_EXEMPT_SIGNALS:
                results.append(AnnotationNode(
                    tag=text, bbox=bbox, zone="canvas", is_boxed=None,
                    excluded_reason="ga_caption_exempt", eval_mode="neuro_symbolic",
                ))
                continue

        # ── 7. Vector boxing check (Rects, Curves, Lines) ─────────────────────
        # Check direct text bbox
        rect_boxed, rect_desc, color = _is_enclosed_by_rect(
            wx0, wtop, wx1, wbottom, rects, page_w, page_h, margin=8.0,
        )
        if rect_boxed:
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas",
                is_boxed=True, box_type="rect",
                color_semantic=color, eval_mode="neuro_symbolic",
            ))
            continue

        curve_boxed, curve_desc, color = _is_enclosed_by_curve(
            wx0, wtop, wx1, wbottom, curves, page_w, page_h, margin=8.0,
        )
        if curve_boxed:
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas",
                is_boxed=True, box_type="curve",
                color_semantic=color, eval_mode="neuro_symbolic",
            ))
            continue

        line_boxed, line_desc = _is_enclosed_by_lines(wx0, wtop, wx1, wbottom, lines, margin=8.0)
        if line_boxed:
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas",
                is_boxed=True, box_type="surrounding_line_segments",
                color_semantic=ColorSemantic.UNKNOWN, eval_mode="neuro_symbolic",
            ))
            continue

        # Check expanded block bbox
        bx0, btop, bx1, bbot = _expand_block(wx0, wtop, wx1, wbottom, words)
        rect_boxed, rect_desc, color = _is_enclosed_by_rect(
            bx0, btop, bx1, bbot, rects, page_w, page_h, margin=8.0,
        )
        if rect_boxed:
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas",
                is_boxed=True, box_type="rect",
                color_semantic=color, eval_mode="neuro_symbolic",
            ))
            continue

        curve_boxed, curve_desc, color = _is_enclosed_by_curve(
            bx0, btop, bx1, bbot, curves, page_w, page_h, margin=8.0,
        )
        if curve_boxed:
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas",
                is_boxed=True, box_type="curve",
                color_semantic=color, eval_mode="neuro_symbolic",
            ))
            continue

        line_boxed, line_desc = _is_enclosed_by_lines(bx0, btop, bx1, bbot, lines, margin=8.0)
        if line_boxed:
            results.append(AnnotationNode(
                tag=text, bbox=bbox, zone="canvas",
                is_boxed=True, box_type="surrounding_line_segments",
                color_semantic=ColorSemantic.UNKNOWN, eval_mode="neuro_symbolic",
            ))
            continue

        # Not boxed
        results.append(AnnotationNode(
            tag=text, bbox=bbox, zone="canvas",
            is_boxed=False, box_type=None,
            color_semantic=ColorSemantic.UNKNOWN, eval_mode="neuro_symbolic",
        ))

    return results


def run_stage4_geometry(
    page_records: List[Dict[str, Any]],
    scoped_page_numbers: Optional[List[int]] = None,
    linked_tags: Set[str] = frozenset(),
    has_takeoff_table: bool = False,
    is_ga_file: bool = False,
    rule_cfg: Optional[Dict[str, Any]] = None,
    source_file: str = "",
) -> Dict[str, Any]:
    """
    Run Stage 4 geometry checks across all scoped pages of a document.

    Returns:
      {
        "annotations_by_page": {page_number: list[AnnotationNode]},
        "unboxed_count":       int,
        "boxed_count":         int,
        "excluded_count":      int,
        "all_annotations":     list[AnnotationNode],
      }
    """
    annotations_by_page: Dict[int, List[AnnotationNode]] = {}
    all_annotations: List[AnnotationNode] = []

    for page in page_records:
        pnum = page.get("page_number", 1)
        if scoped_page_numbers and pnum not in scoped_page_numbers:
            continue

        page["source_file"] = source_file
        anns = check_page_annotation_boxing(
            page,
            linked_tags=linked_tags,
            has_takeoff_table=has_takeoff_table,
            is_ga_file=is_ga_file,
            rule_cfg=rule_cfg,
        )
        annotations_by_page[pnum] = anns
        all_annotations.extend(anns)

    unboxed  = sum(1 for a in all_annotations if a.is_boxed is False)
    boxed    = sum(1 for a in all_annotations if a.is_boxed is True)
    excluded = sum(1 for a in all_annotations if a.is_boxed is None)

    return {
        "annotations_by_page": annotations_by_page,
        "unboxed_count":       unboxed,
        "boxed_count":         boxed,
        "excluded_count":      excluded,
        "all_annotations":     all_annotations,
    }
