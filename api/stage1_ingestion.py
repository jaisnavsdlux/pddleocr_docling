"""
stage1_ingestion.py — Dual-Stream Ingestion Engine
====================================================
Stage 1 of the Neuro-Symbolic Pipeline.

STREAM A: Plotted Vector PDF (Primary Visual Truth)
  • PyMuPDF (fitz) — vector stream deconstruction, font tables, path commands
  • Two raster buffers: 150 DPI (OCR/segmentation) + 300 DPI (micro-crop viewports)
  • pdfplumber — vector geometry (rects, lines) for boxing checks

STREAM B: Native CAD DWG/DXF (Auxiliary CAD Geometry)
  • ODAFileConverter subprocess — .dwg → .dxf conversion
  • ezdxf — CAD layer isolation: TEXT_AND_DIMENSIONS, STEELWORK, BORDER, 0
  • Returns per-layer entity dicts with insertion coordinates

Memory: processes page-by-page with gc.collect() between pages.
CPU: 4 threads max, no GPU.
"""

from __future__ import annotations

import gc
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ── ODA File Converter path (configurable via env var) ───────────────────────
ODA_EXEC = os.environ.get(
    "STRELZA_ODA_EXEC",
    r"C:\Program Files\ODA\ODAFileConverter 27.1.0\ODAFileConverter.exe",
)

# CAD layers of interest (in order of priority)
CAD_LAYERS_OF_INTEREST = [
    "TEXT_AND_DIMENSIONS",
    "TEXT AND DIMENSIONS",
    "BORDER",
    "STEELWORK",
    "0",
    "CABIN",
]


# ─────────────────────────────────────────────────────────────────────────────
# Stream A helpers
# ─────────────────────────────────────────────────────────────────────────────

def _render_page_pil(page, dpi: int):
    """Render a fitz page to a PIL Image at the given DPI."""
    try:
        import fitz
        from PIL import Image as PILImage
        mat = fitz.Matrix(dpi / 72, dpi / 72)
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB, alpha=False)
        return PILImage.frombytes("RGB", [pix.width, pix.height], pix.samples)
    except Exception as exc:
        print(f"[Stage1] Page render error at {dpi} DPI: {exc}")
        return None


def ingest_pdf_stream_a(
    pdf_path: str,
    dpi_low: int = 150,
    dpi_high: int = 300,
) -> List[Dict[str, Any]]:
    """
    Stream A: Parse one PDF file page-by-page.

    Returns a list of page records, each containing:
      page_number      : int
      width_pt         : float   — page width in PDF points
      height_pt        : float   — page height in PDF points
      vector_words     : list[dict]  — {text, x0, top, x1, bottom} from fitz
      image_150dpi     : PIL.Image  — low-res buffer for OCR / zone detection
      image_300dpi     : PIL.Image  — high-res buffer for viewport crops
      plumber_rects    : list[dict]  — vector rectangles from pdfplumber
      plumber_lines    : list[dict]  — vector lines from pdfplumber
      plumber_curves   : list[dict]  — vector curves from pdfplumber
      raw_text         : str         — flat text from fitz for keyword search
    """
    try:
        import fitz
    except ImportError:
        raise RuntimeError("PyMuPDF is required: pip install pymupdf")

    try:
        import pdfplumber
    except ImportError:
        raise RuntimeError("pdfplumber is required: pip install pdfplumber")

    pages_out: List[Dict[str, Any]] = []
    fitz_doc = fitz.open(pdf_path)
    plumber_pdf = pdfplumber.open(pdf_path)

    try:
        for page_idx in range(len(fitz_doc)):
            fitz_page = fitz_doc[page_idx]
            plumber_page = plumber_pdf.pages[page_idx]

            page_w = float(fitz_page.rect.width)
            page_h = float(fitz_page.rect.height)

            # ── Vector word stream (exact float coords aligned with vector geometry) ──
            plumber_raw_words = plumber_page.extract_words() or []
            if plumber_raw_words:
                vector_words = [
                    {
                        "text":   str(w.get("text", "")).strip(),
                        "x0":     float(w.get("x0", 0)),
                        "top":    float(w.get("top", 0)),
                        "x1":     float(w.get("x1", 0)),
                        "bottom": float(w.get("bottom", 0)),
                        "block":  0,
                        "line":   0,
                        "source": "vector",
                        "angle":  0.0,
                    }
                    for w in plumber_raw_words if str(w.get("text", "")).strip()
                ]
            else:
                raw_words_fitz = fitz_page.get_text("words")
                vector_words = [
                    {
                        "text":   str(b[4]).strip(),
                        "x0":     float(b[0]),
                        "top":    float(b[1]),
                        "x1":     float(b[2]),
                        "bottom": float(b[3]),
                        "block":  int(b[5]),
                        "line":   int(b[6]),
                        "source": "vector",
                        "angle":  0.0,
                    }
                    for b in raw_words_fitz if str(b[4]).strip()
                ]

            # ── Flat text for keyword search ──────────────────────────────────
            raw_text = fitz_page.get_text("text") or ""

            # ── Render image buffers ──────────────────────────────────────────
            img_150 = _render_page_pil(fitz_page, dpi_low)
            img_300 = _render_page_pil(fitz_page, dpi_high)

            # ── Vector geometry (pdfplumber) ──────────────────────────────────
            rects  = plumber_page.rects  or []
            lines  = plumber_page.lines  or []
            curves = plumber_page.curves or []

            pages_out.append({
                "page_number":   page_idx + 1,
                "width_pt":      page_w,
                "height_pt":     page_h,
                "vector_words":  vector_words,
                "image_150dpi":  img_150,
                "image_300dpi":  img_300,
                "plumber_rects": rects,
                "plumber_lines": lines,
                "plumber_curves": curves,
                "raw_text":      raw_text,
            })

            gc.collect()

    finally:
        fitz_doc.close()
        plumber_pdf.close()

    return pages_out


# ─────────────────────────────────────────────────────────────────────────────
# Stream B helpers — DWG/DXF
# ─────────────────────────────────────────────────────────────────────────────

def _oda_convert_dwg(dwg_path: str, out_dir: str) -> Optional[str]:
    """
    Convert a .dwg file to .dxf using ODAFileConverter.
    Returns path to the converted .dxf, or None on failure.
    """
    if not Path(ODA_EXEC).exists():
        print(f"[Stage1] ODAFileConverter not found at: {ODA_EXEC}")
        return None

    dwg_path = Path(dwg_path).resolve()
    out_dir  = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # ODA CLI: ODAFileConverter <InputDir> <OutputDir> <Format> <Version> <Recurse> <Audit>
    cmd = [
        ODA_EXEC,
        str(dwg_path.parent),
        str(out_dir),
        "ACAD2018",  # output DXF version
        "DXF",
        "0",         # not recursive
        "0",         # no audit
        str(dwg_path.name),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        dxf_candidate = out_dir / (dwg_path.stem + ".dxf")
        if dxf_candidate.exists():
            return str(dxf_candidate)
        # Sometimes ODA outputs with uppercase extension
        for f in out_dir.glob(dwg_path.stem + "*.dxf"):
            return str(f)
        print(f"[Stage1] ODA conversion: DXF not found. stderr: {proc.stderr[:300]}")
    except Exception as exc:
        print(f"[Stage1] ODA conversion failed for {dwg_path.name}: {exc}")
    return None


def ingest_dwg_stream_b(dwg_path: str) -> Dict[str, List[Dict[str, Any]]]:
    """
    Stream B: Convert DWG → DXF then extract CAD entities grouped by layer.

    Returns:
      dict mapping layer_name → list of entity dicts:
        { type, text, insert, coordinates, block_name }
    """
    try:
        import ezdxf
    except ImportError:
        print("[Stage1] ezdxf not installed — DWG stream disabled.")
        return {}

    with tempfile.TemporaryDirectory() as tmp:
        dxf_path = _oda_convert_dwg(dwg_path, tmp)
        if not dxf_path:
            # Try to open directly as DXF if the file already has .dxf extension
            if dwg_path.lower().endswith(".dxf"):
                dxf_path = dwg_path
            else:
                return {}

        try:
            doc = ezdxf.readfile(dxf_path)
        except Exception as exc:
            print(f"[Stage1] ezdxf cannot read {dxf_path}: {exc}")
            return {}

        layer_data: Dict[str, List[Dict[str, Any]]] = {}

        # Iterate model space + all paper space layouts
        for layout_name in doc.layout_names():
            try:
                layout = doc.layouts.get(layout_name)
            except Exception:
                continue
            if layout is None:
                continue

            for entity in layout:
                try:
                    layer = (entity.dxf.layer or "0").strip()
                    layer_up = layer.upper()

                    # Only keep layers of interest
                    is_interesting = any(
                        loi.upper() in layer_up or layer_up in loi.upper()
                        for loi in CAD_LAYERS_OF_INTEREST
                    )
                    if not is_interesting:
                        continue

                    ent_type = entity.dxftype()
                    ent_dict: Dict[str, Any] = {
                        "type":       ent_type,
                        "layer":      layer,
                        "text":       "",
                        "insert":     None,
                        "coordinates": {},
                    }

                    # Extract text from TEXT, MTEXT, ATTRIB, ATTDEF
                    if ent_type in ("TEXT", "ATTRIB", "ATTDEF"):
                        ent_dict["text"] = (entity.dxf.text or "").strip()
                        if hasattr(entity.dxf, "insert"):
                            ins = entity.dxf.insert
                            ent_dict["insert"] = [float(ins.x), float(ins.y)]
                            ent_dict["coordinates"] = {"insert": ent_dict["insert"]}

                    elif ent_type == "MTEXT":
                        ent_dict["text"] = (entity.plain_mtext() or "").strip()
                        if hasattr(entity.dxf, "insert"):
                            ins = entity.dxf.insert
                            ent_dict["insert"] = [float(ins.x), float(ins.y)]
                            ent_dict["coordinates"] = {"insert": ent_dict["insert"]}

                    elif ent_type == "INSERT":
                        ent_dict["block_name"] = entity.dxf.name
                        if hasattr(entity.dxf, "insert"):
                            ins = entity.dxf.insert
                            ent_dict["insert"] = [float(ins.x), float(ins.y)]
                            ent_dict["coordinates"] = {"insert": ent_dict["insert"]}
                        # Extract attribs from block
                        attrib_texts = []
                        try:
                            for attrib in entity.attribs:
                                t = (attrib.dxf.text or "").strip()
                                if t:
                                    attrib_texts.append(t)
                        except Exception:
                            pass
                        ent_dict["text"] = " | ".join(attrib_texts)

                    elif ent_type in ("LINE",):
                        try:
                            s = entity.dxf.start
                            e = entity.dxf.end
                            ent_dict["coordinates"] = {
                                "start": [float(s.x), float(s.y)],
                                "end":   [float(e.x), float(e.y)],
                            }
                        except Exception:
                            pass

                    elif ent_type in ("LWPOLYLINE",):
                        try:
                            pts = [[float(p[0]), float(p[1])] for p in entity.get_points()]
                            ent_dict["coordinates"] = {"points": pts}
                        except Exception:
                            pass

                    layer_data.setdefault(layer, []).append(ent_dict)

                except Exception:
                    continue

        return layer_data


# ─────────────────────────────────────────────────────────────────────────────
# Public entry point
# ─────────────────────────────────────────────────────────────────────────────

def ingest_file(
    file_path: str,
    source_category: str = "unknown",
    dpi_low: int = 150,
    dpi_high: int = 300,
) -> Dict[str, Any]:
    """
    Top-level ingestion for a single file.
    Detects PDF vs DWG/DXF and invokes the appropriate stream(s).

    Returns:
      {
        file_path       : str,
        file_name       : str,
        source_category : str,
        ext             : str,
        pdf_pages       : list[dict],   # Stream A output (PDF only)
        dxf_layers      : dict,         # Stream B output (DWG/DXF; empty for PDF-only)
      }
    """
    path = Path(file_path)
    ext  = path.suffix.lower()
    out: Dict[str, Any] = {
        "file_path":       str(path.resolve()),
        "file_name":       path.name,
        "source_category": source_category,
        "ext":             ext,
        "pdf_pages":       [],
        "dxf_layers":      {},
    }

    if ext == ".pdf":
        print(f"[Stage1] Ingesting PDF: {path.name}")
        out["pdf_pages"] = ingest_pdf_stream_a(str(path.resolve()), dpi_low, dpi_high)
        print(f"[Stage1]   -> {len(out['pdf_pages'])} pages ingested")

    elif ext in (".dwg", ".dxf"):
        print(f"[Stage1] Ingesting CAD: {path.name}")
        out["dxf_layers"] = ingest_dwg_stream_b(str(path.resolve()))
        total_entities = sum(len(v) for v in out["dxf_layers"].values())
        print(f"[Stage1]   -> {len(out['dxf_layers'])} layers, {total_entities} entities")

    else:
        print(f"[Stage1] Unsupported file type: {ext} ({path.name}), skipping.")

    return out
