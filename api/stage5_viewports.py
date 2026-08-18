"""
stage5_viewports.py — Dynamic Multi-Scale Viewport Slicing & Visual Patching
=============================================================================
Stage 5 of the Neuro-Symbolic Pipeline.

PURPOSE:
  Sending a full A3/A1 CAD page (~4960×3508 px) to a VLM forces the model to
  downsample, making small callouts illegible.

  Instead, this stage:
  1. Detects discrete named drawing viewports on each sheet using anchor keyword
     detection (ELEVATION, TOWER PLAN, CABIN LAYOUT, etc.) from the vector word
     stream.
  2. Extracts each viewport from the cached 300 DPI high-resolution image buffer.
  3. Saves the crop as an uncompressed PNG to:
       api/projects/<pid>/crops/p{page}_{name}.png
  4. Populates DrawingViewport.crop_path in the DOM.
  5. Maps local crop pixel coordinates back to global PDF Page Space coordinates
     (for provenance citation in verdicts).

VIEWPORT BOUNDARY DETECTION:
  Uses a heuristic approach:
  - Large text tokens in canvas zone that match VIEWPORT_ANCHOR_KEYWORDS
    are treated as viewport heading anchors.
  - The viewport bounding box is estimated as the bounding box of all canvas
    content in the same horizontal band as the anchor, extending downward until
    the next anchor or page end.
  - Minimum viewport size: 150 × 150 pt. Tiny regions are discarded.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dom_schema import DrawingViewport, BBox

# ── Viewport anchor keywords ─────────────────────────────────────────────────
VIEWPORT_ANCHOR_KEYWORDS = [
    # Primary layout views
    "ELEVATION", "TOWER ELEVATION", "PROPOSED ELEVATION", "ICNIRP ELEVATION",
    "SITE PLAN", "PROPOSED SITE PLAN", "ICNIRP PLAN",
    "CABIN LAYOUT", "CABINET LAYOUT",
    "TOWER PLAN", "TOWER SPLAY PLAN",
    "FEEDER & FIBRE ROUTE PLAN", "FEEDER ROUTE PLAN",
    "ACCESS PLAN", "LEASE PLAN", "SIGNAGE PLAN",
    "RING HEADFRAME PLAN DETAIL", "RING HEADFRAME ELEVATION DETAIL",
    "GPS FIXING DETAIL", "AIRI CABINET DETAIL",
    "ERS MOUNTING DETAIL", "BOB FIXING DETAIL",
    "FEEDER BRACKET DETAIL", "POWER LIGHTNING PROTECTION",
    "DROP ZONE", "ICNIRP",
    # Generic
    "DETAIL", "PLAN", "SECTION", "ELEVATION DETAIL",
]

# Minimum viewport dimensions to be worth cropping (in PDF points)
MIN_VIEWPORT_PT = 150

# Standard page margin exclusion (don't crop into title block right column)
TB_RIGHT_MARGIN_RATIO = 0.77


def _normalize_text(s: str) -> str:
    return re.sub(r"\s+", " ", s.upper()).strip()


def _text_matches_anchor(text: str) -> Optional[str]:
    """Return the matched anchor keyword string if the word text is an anchor, else None."""
    norm = _normalize_text(text)
    for anchor in sorted(VIEWPORT_ANCHOR_KEYWORDS, key=len, reverse=True):
        if anchor in norm:
            return anchor
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Viewport boundary detection
# ─────────────────────────────────────────────────────────────────────────────

def detect_viewports(
    page_record: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Detect drawing viewports on a page using anchor keyword detection.

    Returns list of raw viewport dicts:
      { name, bbox_pt: BBox, approx_canvas_box }
    """
    page_w = float(page_record.get("width_pt",  595))
    page_h = float(page_record.get("height_pt", 842))

    # Use canvas words only (exclude title block)
    canvas_words = page_record.get("canvas_words") or [
        w for w in (page_record.get("all_words_unified") or page_record.get("vector_words", []))
        if w.get("x0", 0) < page_w * TB_RIGHT_MARGIN_RATIO
    ]

    if not canvas_words:
        return []

    # Identify anchor words (large text headings that name a viewport)
    anchors: List[Dict[str, Any]] = []
    seen_anchors: set = set()

    # Group words by Y proximity to find multi-word headings
    words_sorted_y = sorted(canvas_words, key=lambda w: w.get("top", 0))

    i = 0
    while i < len(words_sorted_y):
        w = words_sorted_y[i]
        text = w.get("text", "").strip()
        if not text:
            i += 1
            continue

        # Try to build a multi-word heading by grouping words on the same line
        line_y = w.get("top", 0)
        line_words = [w]
        j = i + 1
        while j < len(words_sorted_y):
            wj = words_sorted_y[j]
            if abs(wj.get("top", 0) - line_y) < 6:  # same line tolerance
                line_words.append(wj)
                j += 1
            else:
                break

        heading_text = " ".join(lw.get("text", "") for lw in line_words).strip()
        matched = _text_matches_anchor(heading_text)
        if matched and matched not in seen_anchors:
            # Compute anchor bbox
            ax0    = min(lw.get("x0", 0) for lw in line_words)
            ax1    = max(lw.get("x1", 0) for lw in line_words)
            atop   = min(lw.get("top", 0) for lw in line_words)
            abottom = max(lw.get("bottom", 0) for lw in line_words)
            anchors.append({
                "name":    heading_text.strip()[:80],
                "matched": matched,
                "y_start": atop,
                "y_end":   abottom,
                "x0":      ax0,
                "x1":      ax1,
            })
            seen_anchors.add(matched)

        i = j if j > i else i + 1

    if not anchors:
        # No named viewports detected — treat entire canvas as one viewport
        return [{
            "name":     "Drawing Canvas",
            "bbox_pt":  BBox(
                x0=0, top=page_h * 0.08,
                x1=page_w * TB_RIGHT_MARGIN_RATIO,
                bottom=page_h * 0.92,
            ),
        }]

    # Build viewport boxes: each viewport spans from its anchor top to the next anchor top
    anchors_sorted = sorted(anchors, key=lambda a: a["y_start"])
    viewports: List[Dict[str, Any]] = []

    for idx, anchor in enumerate(anchors_sorted):
        y_top   = anchor["y_start"]
        y_bottom = (
            anchors_sorted[idx + 1]["y_start"] - 5
            if idx + 1 < len(anchors_sorted)
            else page_h * 0.92
        )
        vp_bbox = BBox(
            x0=0,
            top=y_top,
            x1=page_w * TB_RIGHT_MARGIN_RATIO,
            bottom=y_bottom,
        )
        if vp_bbox.width >= MIN_VIEWPORT_PT and vp_bbox.height >= MIN_VIEWPORT_PT:
            viewports.append({
                "name":    anchor["name"],
                "bbox_pt": vp_bbox,
            })

    return viewports


# ─────────────────────────────────────────────────────────────────────────────
# 300 DPI viewport cropping
# ─────────────────────────────────────────────────────────────────────────────

def _pt_to_px(pt_val: float, page_pt: float, img_px: int) -> int:
    """Convert a PDF point coordinate to pixel coordinate on a rendered image."""
    return max(0, min(img_px, int((pt_val / page_pt) * img_px)))


def crop_viewport_300dpi(
    img_300dpi,               # PIL Image at 300 DPI
    viewport_bbox_pt: BBox,
    page_w_pt: float,
    page_h_pt: float,
    out_path: str,
) -> Optional[str]:
    """
    Crop the viewport region from the 300 DPI page image and save as PNG.
    Returns the saved file path, or None on error.
    """
    try:
        from PIL import Image as PILImage
        img_w_px = img_300dpi.width
        img_h_px = img_300dpi.height

        x0_px = _pt_to_px(viewport_bbox_pt.x0,     page_w_pt, img_w_px)
        y0_px = _pt_to_px(viewport_bbox_pt.top,     page_h_pt, img_h_px)
        x1_px = _pt_to_px(viewport_bbox_pt.x1,      page_w_pt, img_w_px)
        y1_px = _pt_to_px(viewport_bbox_pt.bottom,  page_h_pt, img_h_px)

        # Clamp
        x0_px = max(0, x0_px)
        y0_px = max(0, y0_px)
        x1_px = min(img_w_px, x1_px)
        y1_px = min(img_h_px, y1_px)

        if x1_px <= x0_px or y1_px <= y0_px:
            return None

        crop = img_300dpi.crop((x0_px, y0_px, x1_px, y1_px))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        crop.save(out_path, format="PNG", optimize=False)
        return out_path
    except Exception as exc:
        print(f"[Stage5] Crop error for {out_path}: {exc}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Public entry point
# ─────────────────────────────────────────────────────────────────────────────

def run_stage5_viewports(
    page_record: Dict[str, Any],
    crops_dir: str,
) -> List[DrawingViewport]:
    """
    Run Stage 5 viewport detection + 300 DPI crop saving for one page.

    Args:
      page_record : Stage 1+2 page dict (must still contain 'image_300dpi' PIL Image)
      crops_dir   : directory to save PNG crops (api/projects/<pid>/crops/)

    Returns list of DrawingViewport objects with crop_path populated.
    """
    img_300 = page_record.get("image_300dpi")
    page_num = page_record.get("page_number", 1)
    page_w  = float(page_record.get("width_pt",  595))
    page_h  = float(page_record.get("height_pt", 842))
    source  = Path(page_record.get("source_file", "unknown")).stem

    raw_viewports = detect_viewports(page_record)
    dom_viewports: List[DrawingViewport] = []

    for vp in raw_viewports:
        vp_bbox = vp["bbox_pt"]
        vp_name = vp["name"]

        # Build safe filename
        safe_name = re.sub(r"[^A-Za-z0-9_]", "_", vp_name)[:40]
        out_filename = f"p{page_num:02d}_{safe_name}_300dpi.png"
        out_path = str(Path(crops_dir) / out_filename)

        crop_path: Optional[str] = None
        if img_300 is not None:
            crop_path = crop_viewport_300dpi(
                img_300, vp_bbox, page_w, page_h, out_path,
            )

        dom_viewports.append(DrawingViewport(
            name=vp_name,
            bbox=vp_bbox,
            crop_path=crop_path,
        ))

    return dom_viewports


def run_stage5_for_pdf(
    page_records: List[Dict[str, Any]],
    crops_dir: str,
) -> Dict[int, List[DrawingViewport]]:
    """
    Run Stage 5 for all pages of a PDF ingestion result.

    Returns:
      dict mapping page_number → list of DrawingViewport objects
    """
    viewports_by_page: Dict[int, List[DrawingViewport]] = {}
    for page in page_records:
        pnum = page.get("page_number", 1)
        vps  = run_stage5_viewports(page, crops_dir)
        viewports_by_page[pnum] = vps
        # Release 300 DPI buffer after cropping
        page.pop("image_300dpi", None)

    return viewports_by_page
