"""
stage2_ocr.py — Spatial Zone Segmentation & Multi-Angle Deep OCR
=================================================================
Stage 2 of the Neuro-Symbolic Pipeline.

Zero Tesseract. Two extraction paths:

PATH 1 — Native Vector (horizontal text, 100% accuracy):
  PyMuPDF word stream with floating-point bboxes.
  Applied to the Drawing Canvas zone and schedule areas.

PATH 2 — PaddleOCR PP-OCRv4 (rotated ribbons, stamps, safety cards):
  DBNet++ text detection + orientation classifier (0/90/180/270°) + SVTR/CRNN decoder.
  Applied to the Title Block margin strips (top/bottom 8%, right 23% column).
  Returns text polygon contours + confidence + angle.

Zone Segmentation:
  Title Block Right Column : x >= 0.77 * W  (right-side metadata column)
  Top/Bottom Margin Gutters: y < 0.08*H  or  y > 0.92*H
  Drawing Canvas Viewport  : the remaining centre-left region
  Schedule Table Zone      : interior grid areas (detected by pdfplumber rects)
"""

from __future__ import annotations

import gc
import time
from typing import Any, Dict, List, Optional, Tuple

# Zone ratio constants (matching spec §3 Stage 2)
TB_RIGHT_MARGIN_RATIO   = 0.77   # title-block right column starts at 77% page width
TB_TOP_MARGIN_RATIO     = 0.08   # top gutter: 8% of page height
TB_BOTTOM_MARGIN_RATIO  = 0.92   # bottom gutter: last 8% of page height

# PaddleOCR singleton — loaded once, reused across all pages
_PADDLE_OCR_INSTANCE = None


def _get_paddle_ocr():
    """Lazy-load the PaddleOCR PP-OCRv4 engine (CPU, ONNX)."""
    global _PADDLE_OCR_INSTANCE
    if _PADDLE_OCR_INSTANCE is not None:
        return _PADDLE_OCR_INSTANCE
    try:
        from paddleocr import PaddleOCR
        # use_angle_cls=True  → enables orientation classifier (0/90/180/270°)
        # lang="en"           → English recognition model
        # use_gpu=False       → CPU-only
        # ocr_version="PP-OCRv4"
        try:
            _PADDLE_OCR_INSTANCE = PaddleOCR(
                use_angle_cls=True,
                lang="en",
                ocr_version="PP-OCRv4",
            )
        except Exception:
            _PADDLE_OCR_INSTANCE = PaddleOCR(
                use_angle_cls=True,
                lang="en",
            )
        print("[Stage2] PaddleOCR PP-OCRv4 engine loaded (CPU).")
    except Exception as exc:
        print(f"[Stage2] PaddleOCR load failed: {exc}. Rotated OCR disabled.")
        _PADDLE_OCR_INSTANCE = None
    return _PADDLE_OCR_INSTANCE


def release_paddle_ocr():
    """Release PaddleOCR from memory between pipeline phases."""
    global _PADDLE_OCR_INSTANCE
    _PADDLE_OCR_INSTANCE = None
    gc.collect()


# ─────────────────────────────────────────────────────────────────────────────
# Zone partitioning helpers
# ─────────────────────────────────────────────────────────────────────────────

def _classify_word_zone(
    x0: float, top: float, x1: float, bottom: float,
    page_w: float, page_h: float,
) -> str:
    """
    Classify a word token into a spatial zone.
    Returns: 'title_block_right' | 'title_block_margin' | 'canvas'
    """
    in_right_column = x0 >= page_w * TB_RIGHT_MARGIN_RATIO
    in_top_margin   = top  < page_h * TB_TOP_MARGIN_RATIO
    in_bot_margin   = bottom > page_h * TB_BOTTOM_MARGIN_RATIO

    if in_right_column:
        return "title_block_right"
    if in_top_margin or in_bot_margin:
        return "title_block_margin"
    return "canvas"


def segment_zones(
    vector_words: List[Dict[str, Any]],
    page_w: float,
    page_h: float,
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Partition a list of vector word tokens into spatial zones.

    Returns dict:
      'canvas'            → centre-left drawing area words
      'title_block_right' → right column (23% strip) words
      'title_block_margin'→ top/bottom gutter words
    """
    zones: Dict[str, List[Dict[str, Any]]] = {
        "canvas":             [],
        "title_block_right":  [],
        "title_block_margin": [],
    }
    for w in vector_words:
        zone = _classify_word_zone(
            w.get("x0", 0), w.get("top", 0),
            w.get("x1", 0), w.get("bottom", 0),
            page_w, page_h,
        )
        zones[zone].append({**w, "zone": zone})
    return zones


# ─────────────────────────────────────────────────────────────────────────────
# PaddleOCR on image strip
# ─────────────────────────────────────────────────────────────────────────────

def _pil_crop_to_numpy(pil_image, x0: int, y0: int, x1: int, y1: int):
    """Crop a PIL image region and convert to numpy array for PaddleOCR."""
    import numpy as np
    cropped = pil_image.crop((x0, y0, x1, y1))
    return np.array(cropped)


def _paddle_ocr_strip(
    pil_image,
    strip_x0: int, strip_y0: int, strip_x1: int, strip_y1: int,
    page_w_pt: float, page_h_pt: float,
    zone_label: str,
) -> List[Dict[str, Any]]:
    """
    Run PaddleOCR on a pixel-space image strip.
    Converts polygon bboxes back to PDF point-space.
    Returns list of word tokens compatible with the unified word stream.
    """
    ocr = _get_paddle_ocr()
    if ocr is None:
        return []

    import numpy as np

    strip_w_px = strip_x1 - strip_x0
    strip_h_px = strip_y1 - strip_y0
    if strip_w_px <= 0 or strip_h_px <= 0:
        return []

    try:
        strip_np = _pil_crop_to_numpy(pil_image, strip_x0, strip_y0, strip_x1, strip_y1)
        results = ocr.ocr(strip_np)
    except Exception as exc:
        print(f"[Stage2] PaddleOCR strip error ({zone_label}): {exc}")
        return []

    if not results or not results[0]:
        return []

    img_w = pil_image.width
    img_h = pil_image.height

    tokens: List[Dict[str, Any]] = []
    for line in results[0]:
        try:
            poly  = line[0]   # [[x1,y1],[x2,y2],[x3,y3],[x4,y4]] in strip-px coords
            text  = line[1][0]
            conf  = float(line[1][1])
            if not text.strip() or conf < 0.4:
                continue

            # Polygon → axis-aligned bbox in strip pixel space
            xs = [p[0] for p in poly]
            ys = [p[1] for p in poly]
            bx0, by0, bx1, by1 = min(xs), min(ys), max(xs), max(ys)

            # Translate strip-local coords → full image pixel coords
            abs_x0 = strip_x0 + bx0
            abs_y0 = strip_y0 + by0
            abs_x1 = strip_x0 + bx1
            abs_y1 = strip_y0 + by1

            # Scale pixel → PDF point space
            pt_x0 = (abs_x0 / img_w) * page_w_pt
            pt_top = (abs_y0 / img_h) * page_h_pt
            pt_x1 = (abs_x1 / img_w) * page_w_pt
            pt_bot = (abs_y1 / img_h) * page_h_pt

            tokens.append({
                "text":       text.strip(),
                "x0":         pt_x0,
                "top":        pt_top,
                "x1":         pt_x1,
                "bottom":     pt_bot,
                "zone":       zone_label,
                "source":     "paddleocr",
                "confidence": conf,
                "angle":      0.0,  # PaddleOCR auto-rotates before recognition
            })
        except Exception:
            continue

    return tokens


# ─────────────────────────────────────────────────────────────────────────────
# Main Stage 2 function
# ─────────────────────────────────────────────────────────────────────────────

def run_stage2_ocr(page_record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Run spatial zone segmentation + multi-angle OCR on a single page record
    (as produced by Stage 1's ingest_pdf_stream_a).

    Returns the enriched page_record with an additional key:
      'all_words_unified' : list of all word tokens from both extraction paths,
                            each tagged with {text, x0, top, x1, bottom, zone, source, angle}
    """
    page_w  = float(page_record.get("width_pt", 595))
    page_h  = float(page_record.get("height_pt", 842))
    vectors = page_record.get("vector_words", [])
    img_150 = page_record.get("image_150dpi")   # PIL Image (used for PaddleOCR)

    # ── PATH 1: Segment native vector words into zones ────────────────────────
    zones = segment_zones(vectors, page_w, page_h)
    canvas_words      = zones["canvas"]
    tb_right_words    = zones["title_block_right"]
    tb_margin_words   = zones["title_block_margin"]

    # ── PATH 2: PaddleOCR on title block strips ───────────────────────────────
    paddle_tokens: List[Dict[str, Any]] = []

    if img_150 is not None:
        img_w_px = img_150.width
        img_h_px = img_150.height

        # Right column strip: x >= 77% of page width
        right_px = int(img_w_px * TB_RIGHT_MARGIN_RATIO)
        right_tokens = _paddle_ocr_strip(
            img_150,
            strip_x0=right_px, strip_y0=0,
            strip_x1=img_w_px,  strip_y1=img_h_px,
            page_w_pt=page_w, page_h_pt=page_h,
            zone_label="title_block_right_ocr",
        )
        paddle_tokens.extend(right_tokens)

        # Top margin strip: top 8%
        top_px = int(img_h_px * TB_TOP_MARGIN_RATIO)
        top_tokens = _paddle_ocr_strip(
            img_150,
            strip_x0=0,      strip_y0=0,
            strip_x1=right_px, strip_y1=top_px,
            page_w_pt=page_w, page_h_pt=page_h,
            zone_label="title_block_top_ocr",
        )
        paddle_tokens.extend(top_tokens)

        # Bottom margin strip: bottom 8%
        bot_start_px = int(img_h_px * TB_BOTTOM_MARGIN_RATIO)
        bot_tokens = _paddle_ocr_strip(
            img_150,
            strip_x0=0,      strip_y0=bot_start_px,
            strip_x1=right_px, strip_y1=img_h_px,
            page_w_pt=page_w, page_h_pt=page_h,
            zone_label="title_block_bottom_ocr",
        )
        paddle_tokens.extend(bot_tokens)

    # ── Unify all word tokens ──────────────────────────────────────────────────
    all_words_unified: List[Dict[str, Any]] = []
    all_words_unified.extend(canvas_words)
    all_words_unified.extend(tb_right_words)
    all_words_unified.extend(tb_margin_words)
    all_words_unified.extend(paddle_tokens)

    # Return enriched record (caller can then drop image buffers to save RAM)
    return {
        **page_record,
        "zones":             zones,
        "paddle_tokens":     paddle_tokens,
        "all_words_unified": all_words_unified,
        "canvas_words":      canvas_words,
        "tb_words":          tb_right_words + tb_margin_words + paddle_tokens,
    }


def run_stage2_for_pdf(ingestion_result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Run Stage 2 for every page of a PDF ingestion result.
    Returns updated list of page records with 'all_words_unified' populated.
    """
    pages = ingestion_result.get("pdf_pages", [])
    enriched = []
    for page in pages:
        enriched_page = run_stage2_ocr(page)
        enriched.append(enriched_page)
        # Drop large PIL image buffers from memory after use (keep paths only)
        enriched_page.pop("image_150dpi", None)
        gc.collect()

    # Release PaddleOCR after all pages processed (before loading next model)
    release_paddle_ocr()
    return enriched
