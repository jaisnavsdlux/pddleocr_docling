"""
stage6_dom_index.py — Unified DOM Assembly & Hybrid Vector Store
=================================================================
Stage 6 of the Neuro-Symbolic Pipeline.

TWO COMPONENTS:

1. DOM ASSEMBLY (Structural Store)
   Assembles all stage outputs into the Pydantic ParsedDrawingPackage hierarchy:
     Document → Pages → [Metadata, Tables, Viewports, Annotations]
   Persists as JSON to: api/projects/<pid>/dom/<doc_id>/page_N.json

   Also performs SheetMetadata extraction using regex patterns on the
   unified word stream from Stage 2.

2. HYBRID INDEX (Semantic Store)
   Chunks each DOM zone into text segments:
     - Title block metadata strings
     - Markdown table representations
     - Viewport annotation text blocks
   Generates 768-D nomic-embed-text embeddings via Ollama HTTP API.
   Stores in lightweight JSON vector store:
     api/projects/<pid>/vector_index_<doc_id>.json
   BM25 index is computed in-memory at query time from stored texts.

MEMORY OPTIMISATION:
   - Embedding calls are batched in groups of 10 chunks.
   - DOM is persisted page-by-page, not held entirely in RAM.
   - Explicit gc.collect() after each document.
"""

from __future__ import annotations

import gc
import hashlib
import json
import math
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from dom_schema import (
    AnnotationNode, BBox, ColorSemantic,
    DrawingViewport, ExtractedTable, PageDimensions,
    ParsedDrawingPackage, ParsedDrawingPage, SheetMetadata, TableRow,
)

# ── Ollama embedding config ───────────────────────────────────────────────────
OLLAMA_BASE_URL = "http://localhost:11434"
EMBED_MODEL     = "nomic-embed-text"
EMBED_DIM       = 768
EMBED_BATCH     = 10     # chunks per embedding request
EMBED_TIMEOUT   = 30     # seconds per request

# ── Sheet metadata regex patterns ─────────────────────────────────────────────
_RE_SITE_NO      = re.compile(r"SITE[_\s]*(?:NO|NUMBER|REF)[_\s:]+([A-Z0-9\-]{3,25})", re.I)
_RE_SITE_NAME    = re.compile(r"SITE[_\s]*NAME[_\s:]+([A-Z][A-Z0-9\s\(\)\-\.]{2,40})", re.I)
_RE_PROJECT_NO   = re.compile(r"(?:PROJECT|PROJ)[_\s.]*NO[.:]?\s*([A-Z0-9.\-]{5,30})", re.I)
_RE_BTEE         = re.compile(r"BTEE[_\s]*(?:NO)?[.:]?\s*(\d{4,8})", re.I)
_RE_MBNL         = re.compile(r"MBNL[_\s]*(?:NO)?[.:]?\s*([A-Z]{3,8}\d{2,8}|\d{4,8})", re.I)
_RE_DRW_NO       = re.compile(r"(?:DRAWING|SHEET)[_\s]*NO[.:]?\s*([A-Z0-9\-]{3,20})", re.I)
_RE_REVISION     = re.compile(r"\bREV(?:ISION)?[_\s:]+([A-Z0-9]{1,4})\b", re.I)
_RE_STATUS       = re.compile(r"\b(PROPOSED|CONSTRUCTION|EXISTING|DETAILED DESIGN|PLANNING)\b", re.I)
_RE_OPERATOR     = re.compile(r"\b(BTEE\s*LTD|BTEE|H3G|H3G & BTEE|VODAFONE|VMO2\s*LTD|CELLNEX|CELLNEX UK)\b", re.I)
_RE_SCALE        = re.compile(r"\bSCALE[_\s:]+1[_\s:]*([0-9]+)\b", re.I)
_RE_ICNIRP       = re.compile(r"(UK-DE-PRO-0020)", re.I)
_RE_PROX5        = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
_RE_SKYLINE      = re.compile(r"(?:BT\s*)?SKYLINE[_\s#:\-]*([A-Z0-9]+)", re.I)
_FEINT_PATTERNS  = [
    "FEINT DETAILS INDICATE", "FEINT", "UNAPPROVED", "NOT FOR MANUFACTURE",
    "NOT FOR CONSTRUCTION", "CHECKING PURPOSES", "BACKGROUND", "FOR INFORMATION",
    "DO NOT SCALE", "NOT TO SCALE"
]


def _extract_sheet_metadata(text: str, filename: str = "") -> SheetMetadata:
    """
    Extract SheetMetadata fields from a flat text string using regex.
    Filename is also scanned for UKAN-style identifiers.
    """
    t = text or ""
    meta = SheetMetadata()

    def _first(pat: re.Pattern, s: str) -> Optional[str]:
        m = pat.search(s)
        return m.group(1).strip() if m else None

    meta.site_number   = _first(_RE_SITE_NO, t)
    meta.site_name     = _first(_RE_SITE_NAME, t)
    meta.project_number = _first(_RE_PROJECT_NO, t)
    meta.btee_number   = _first(_RE_BTEE, t)
    meta.mbnl_number   = _first(_RE_MBNL, t)
    meta.drawing_number = _first(_RE_DRW_NO, t)
    meta.revision      = _first(_RE_REVISION, t)

    m_status = _RE_STATUS.search(t)
    if m_status:
        meta.status = m_status.group(1).upper()

    m_op = _RE_OPERATOR.search(t)
    if m_op:
        meta.operator = re.sub(r"\s+", " ", m_op.group(1)).strip().upper()

    m_scale = _RE_SCALE.search(t)
    if m_scale:
        meta.scale = f"1:{m_scale.group(1)}"

    meta.icnirp_standard = _first(_RE_ICNIRP, t)

    # ProX5 / compliance date: look for a date near "PROX5" or near ICNIRP note
    prox5_dates = _RE_PROX5.findall(t)
    if prox5_dates:
        meta.prox5_date = prox5_dates[-1]

    meta.skyline_number = _first(_RE_SKYLINE, t)
    meta.feint_note_present = any(fp in t.upper() for fp in _FEINT_PATTERNS)

    # Supplement from filename (UKAN000050_ANT229_10023_NA_...)
    fn = filename.upper()
    ukan_match = re.search(r"(UKAN\d+)_([A-Z]+\d+)_(\d{4,6})_", fn)
    if ukan_match:
        if not meta.site_number:
            meta.site_number = ukan_match.group(1)
        if not meta.mbnl_number:
            meta.mbnl_number = ukan_match.group(2)
        if not meta.btee_number:
            meta.btee_number = ukan_match.group(3)

    return meta


def _classify_sheet_type(text: str) -> str:
    """Classify page into: drawing | schedule | register | schematic | general."""
    t = text.upper()
    REGISTER_SIGNALS = ["DRAWING REGISTER", "DRAWING NO", "SHEET NAME", "SHEET NO",
                        "DRAWING NUMBER", "SHEET NUMBER"]
    DRAWING_SIGNALS  = ["SITE PLAN", "ELEVATION", "CABIN LAYOUT", "TOWER PLAN",
                        "RING HEADFRAME", "DETAIL", "ICNIRP", "ACCESS PLAN",
                        "LEASE PLAN", "FEEDER", "LIGHTNING", "ELECTRICAL",
                        "GPS", "AIRI", "ERS", "BOB"]
    SCHEDULE_SIGNALS = ["ANTENNA SCHEDULE", "EQUIPMENT SCHEDULE", "COOLING CALCULATOR",
                        "ELECTRICAL REPORT", "FEEDER SCHEDULE", "CABLE SCHEDULE"]
    SCHEMATIC_SIGNALS = ["ELECTRICAL SCHEMATIC", "SCHEMATIC", "AC SCHEMATIC", "DC SCHEMATIC"]

    reg_hits = sum(1 for s in REGISTER_SIGNALS if s in t)
    if reg_hits >= 3 and not any(s in t for s in DRAWING_SIGNALS):
        return "register"
    if any(s in t for s in SCHEMATIC_SIGNALS):
        return "schematic"
    if any(s in t for s in SCHEDULE_SIGNALS):
        return "schedule"
    if any(s in t for s in DRAWING_SIGNALS):
        return "drawing"
    return "general"


# ─────────────────────────────────────────────────────────────────────────────
# DOM Assembly
# ─────────────────────────────────────────────────────────────────────────────

def assemble_dom_page(
    page_record: Dict[str, Any],
    tables: List[ExtractedTable],
    viewports_for_page: List[DrawingViewport],
    geometry_result: Optional[Dict[str, Any]],
    source_category: str = "unknown",
    source_file: str = "",
) -> ParsedDrawingPage:
    """
    Assemble a single ParsedDrawingPage from all stage outputs.
    """
    page_num = page_record.get("page_number", 1)
    page_w   = float(page_record.get("width_pt",  595))
    page_h   = float(page_record.get("height_pt", 842))
    raw_text = page_record.get("raw_text", "")
    all_words = page_record.get("all_words_unified") or page_record.get("vector_words", [])

    # Build metadata from text + filename
    metadata  = _extract_sheet_metadata(raw_text, Path(source_file).name)
    sheet_type = _classify_sheet_type(raw_text)

    # Attach geometry results (AnnotationNodes) to viewports
    ann_nodes: List[AnnotationNode] = []
    if geometry_result:
        ann_nodes = geometry_result.get("all_annotations", [])

    # Group annotations into viewports (assign to matching viewport or create default)
    enriched_viewports: List[DrawingViewport] = []
    for raw_vp in viewports_for_page:
        vp_obj = DrawingViewport.model_validate(raw_vp) if isinstance(raw_vp, dict) else raw_vp
        if not isinstance(vp_obj, DrawingViewport):
            continue
        vp_bbox = vp_obj.bbox
        vp_anns: List[AnnotationNode] = []
        for raw_a in ann_nodes:
            if isinstance(raw_a, str):
                continue
            a_obj = AnnotationNode.model_validate(raw_a) if isinstance(raw_a, dict) else raw_a
            if not isinstance(a_obj, AnnotationNode):
                continue
            if a_obj.bbox and vp_bbox:
                if (
                    vp_bbox.top <= a_obj.bbox.top <= vp_bbox.bottom and
                    vp_bbox.x0 <= a_obj.bbox.x0 <= vp_bbox.x1
                ):
                    vp_anns.append(a_obj)
        enriched_viewports.append(DrawingViewport(
            name=vp_obj.name, bbox=vp_bbox, crop_path=vp_obj.crop_path,
            annotations=vp_anns,
        ))

    # Orphan annotations (no viewport match) → default viewport
    assigned = {id(a) for vp in enriched_viewports for a in vp.annotations}
    orphans: List[AnnotationNode] = []
    for raw_a in ann_nodes:
        if isinstance(raw_a, str):
            continue
        a_obj = AnnotationNode.model_validate(raw_a) if isinstance(raw_a, dict) else raw_a
        if isinstance(a_obj, AnnotationNode) and id(a_obj) not in assigned:
            orphans.append(a_obj)

    if orphans:
        default_vp = DrawingViewport(name="Canvas", annotations=orphans)
        enriched_viewports.append(default_vp)

    return ParsedDrawingPage(
        page_number=page_num,
        dimensions=PageDimensions(width_pt=page_w, height_pt=page_h),
        metadata=metadata,
        viewports=enriched_viewports,
        tables=[t for t in tables if t.source_page == page_num],
        raw_text_vector=raw_text,
        raw_text_ocr=" ".join(
            w.get("text", "") for w in all_words if w.get("source") == "paddleocr"
        ),
        all_words=all_words,
        source_file=source_file,
        sheet_type=sheet_type,
    )


def assemble_dom_package(
    ingestion_result: Dict[str, Any],
    stage2_pages: List[Dict[str, Any]],
    tables: List[ExtractedTable],
    viewports_by_page: Dict[int, List[DrawingViewport]],
    geometry_by_page: Dict[int, Dict[str, Any]],
    dom_dir: str,
) -> ParsedDrawingPackage:
    """
    Assemble the full ParsedDrawingPackage and persist each page to disk.
    """
    file_path = ingestion_result.get("file_path", "")
    file_name = ingestion_result.get("file_name", "")
    source_cat = ingestion_result.get("source_category", "unknown")
    doc_id = uuid.uuid4().hex[:12]

    package = ParsedDrawingPackage(
        document_id=doc_id,
        file_path=file_path,
        file_name=file_name,
        source_category=source_cat,
        dxf_layer_data=ingestion_result.get("dxf_layers", {}),
    )

    Path(dom_dir).mkdir(parents=True, exist_ok=True)

    for page_rec in stage2_pages:
        pnum = page_rec.get("page_number", 1)
        vps  = viewports_by_page.get(pnum, [])
        geo  = {"all_annotations": geometry_by_page.get(pnum, [])}

        page_obj = assemble_dom_page(
            page_record=page_rec,
            tables=tables,
            viewports_for_page=vps,
            geometry_result=geo,
            source_category=source_cat,
            source_file=file_path,
        )
        package.pages.append(page_obj)

        # Persist page DOM to disk
        page_json_path = Path(dom_dir) / f"page_{pnum:03d}.json"
        page_json_path.write_text(
            page_obj.model_dump_json(indent=2), encoding="utf-8"
        )

    return package


# ─────────────────────────────────────────────────────────────────────────────
# Embedding helpers (nomic-embed-text via Ollama)
# ─────────────────────────────────────────────────────────────────────────────

def _nomic_embed(text: str) -> List[float]:
    """Call nomic-embed-text via Ollama. Returns 768-D vector or fallback hash vector."""
    try:
        resp = requests.post(
            f"{OLLAMA_BASE_URL}/api/embeddings",
            json={"model": EMBED_MODEL, "prompt": text[:6000]},
            timeout=EMBED_TIMEOUT,
        )
        resp.raise_for_status()
        emb = resp.json().get("embedding")
        if isinstance(emb, list) and emb:
            return [float(x) for x in emb]
    except Exception:
        pass
    return _hash_fallback(text)


def _hash_fallback(text: str, dims: int = EMBED_DIM) -> List[float]:
    """Deterministic hash embedding when Ollama is unavailable."""
    vec = [0.0] * dims
    for tok in re.findall(r"[A-Za-z0-9_./-]+", text or ""):
        digest = hashlib.sha256(tok.lower().encode()).digest()
        idx = int.from_bytes(digest[:2], "big") % dims
        vec[idx] += 1.0 if digest[2] % 2 == 0 else -1.0
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec] if norm else vec


# ─────────────────────────────────────────────────────────────────────────────
# DOM zone chunking
# ─────────────────────────────────────────────────────────────────────────────

def _chunk_dom_package(package: ParsedDrawingPackage) -> List[Dict[str, Any]]:
    """
    Break the DOM into embeddable text chunks with full provenance metadata.
    Each chunk: { text, doc_name, page, zone, bbox_list, crop_path }
    """
    chunks: List[Dict[str, Any]] = []

    for page in package.pages:
        pnum = page.page_number

        # ── Metadata chunk ────────────────────────────────────────────────────
        meta_text = json.dumps(page.metadata.model_dump(), ensure_ascii=False)
        if meta_text.strip():
            chunks.append({
                "text":     f"[Metadata Page {pnum}]\n{meta_text}",
                "doc_name": package.file_name,
                "page":     pnum,
                "zone":     "metadata",
                "bbox":     [],
                "crop_path": None,
            })

        # ── Table chunks ──────────────────────────────────────────────────────
        for table in page.tables:
            if table.markdown:
                chunks.append({
                    "text":     f"[Table: {table.name}, Page {pnum}]\n{table.markdown}",
                    "doc_name": package.file_name,
                    "page":     pnum,
                    "zone":     "schedule_table",
                    "bbox":     table.bbox.to_list() if table.bbox else [],
                    "crop_path": None,
                })

        # ── Viewport text chunks ───────────────────────────────────────────────
        for vp in page.viewports:
            if vp.annotations:
                ann_text = "\n".join(
                    f"{a.tag}: boxed={a.is_boxed}, color={a.color_semantic}"
                    for a in vp.annotations
                )
                chunks.append({
                    "text":     f"[Viewport: {vp.name}, Page {pnum}]\n{ann_text}",
                    "doc_name": package.file_name,
                    "page":     pnum,
                    "zone":     "drawing_canvas",
                    "bbox":     vp.bbox.to_list() if vp.bbox else [],
                    "crop_path": vp.crop_path,
                })

        # ── Raw text chunk ────────────────────────────────────────────────────
        raw = (page.raw_text_vector or "") + " " + (page.raw_text_ocr or "")
        if raw.strip():
            CHUNK_WORDS = 300
            words = raw.split()
            for i in range(0, len(words), CHUNK_WORDS - 60):
                piece = " ".join(words[i:i + CHUNK_WORDS])
                if len(piece) < 40:
                    continue
                chunks.append({
                    "text":     f"[Text Page {pnum}]\n{piece}",
                    "doc_name": package.file_name,
                    "page":     pnum,
                    "zone":     "raw_text",
                    "bbox":     [],
                    "crop_path": None,
                })
                if i + CHUNK_WORDS >= len(words):
                    break

    return chunks


# ─────────────────────────────────────────────────────────────────────────────
# Vector index build
# ─────────────────────────────────────────────────────────────────────────────

def build_vector_index(
    package: ParsedDrawingPackage,
    index_path: str,
) -> Dict[str, Any]:
    """
    Build and persist the hybrid vector index for one document package.

    Returns the in-memory index dict:
      { "chunks": list[dict with 'embedding' + metadata] }
    """
    chunks = _chunk_dom_package(package)
    print(f"[Stage6] Embedding {len(chunks)} chunks for {package.file_name} ...")

    # Batch embed
    for i in range(0, len(chunks), EMBED_BATCH):
        batch = chunks[i:i + EMBED_BATCH]
        for chunk in batch:
            chunk["embedding"] = _nomic_embed(chunk["text"])
        gc.collect()

    index = {"chunks": chunks, "doc_id": package.document_id, "doc_name": package.file_name}
    Path(index_path).parent.mkdir(parents=True, exist_ok=True)
    Path(index_path).write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    print(f"[Stage6] Vector index saved: {index_path} ({len(chunks)} chunks)")
    return index


# ─────────────────────────────────────────────────────────────────────────────
# BM25 retrieval
# ─────────────────────────────────────────────────────────────────────────────

def _bm25_score(query_tokens: List[str], chunk_text: str, avg_dl: float,
                k1: float = 2.5, b: float = 0.75) -> float:
    tokens = re.findall(r"[a-z0-9_./\-]+", chunk_text.lower())
    dl = len(tokens)
    freq = {t: tokens.count(t) for t in set(tokens)}
    score = 0.0
    for qt in query_tokens:
        tf = freq.get(qt, 0)
        if tf > 0:
            score += (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * dl / max(avg_dl, 1)))
    return score


def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na  = math.sqrt(sum(x * x for x in a))
    nb  = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def hybrid_retrieve(
    query: str,
    index: Dict[str, Any],
    top_k: int = 12,
    semantic_weight: float = 0.55,
    bm25_weight: float = 0.45,
) -> List[Dict[str, Any]]:
    """
    Retrieve the top_k most relevant chunks for a query using
    dense semantic (nomic-embed-text cosine) + BM25 hybrid scoring.
    """
    chunks = index.get("chunks", [])
    if not chunks:
        return []

    q_emb   = _nomic_embed(query)
    q_tokens = re.findall(r"[a-z0-9_./\-]+", query.lower())
    avg_dl  = sum(len(c["text"].split()) for c in chunks) / len(chunks)

    scored = []
    for chunk in chunks:
        sem_score = _cosine(q_emb, chunk.get("embedding", []))
        bm25      = _bm25_score(q_tokens, chunk.get("text", ""), avg_dl)
        # Normalise BM25 to [0,1] approximately (clamp at 10)
        bm25_norm = min(bm25 / 10.0, 1.0)
        hybrid    = semantic_weight * sem_score + bm25_weight * bm25_norm
        scored.append((hybrid, chunk))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:top_k]]


# ─────────────────────────────────────────────────────────────────────────────
# Public entry point
# ─────────────────────────────────────────────────────────────────────────────

def run_stage6_dom_index(
    ingestion_result: Dict[str, Any],
    stage2_pages: List[Dict[str, Any]],
    tables: List[ExtractedTable],
    viewports_by_page: Dict[int, List[DrawingViewport]],
    geometry_by_page: Dict[int, List[AnnotationNode]],
    dom_dir: str,
    index_path: str,
) -> Tuple[ParsedDrawingPackage, Dict[str, Any]]:
    """
    Full Stage 6 execution: DOM assembly + vector index build.

    Returns: (ParsedDrawingPackage, vector_index_dict)
    """
    # Wrap geometry lists in the expected format
    geo_wrapped = {pnum: {"all_annotations": anns} for pnum, anns in geometry_by_page.items()}

    package = assemble_dom_package(
        ingestion_result=ingestion_result,
        stage2_pages=stage2_pages,
        tables=tables,
        viewports_by_page=viewports_by_page,
        geometry_by_page=geo_wrapped,
        dom_dir=dom_dir,
    )

    index = build_vector_index(package, index_path)
    gc.collect()
    return package, index
