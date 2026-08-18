"""
langgraph_pipeline.py — LangGraph 7-Stage Evaluation Pipeline
==============================================================
Defines the full Neuro-Symbolic evaluation as a LangGraph StateGraph.

Graph topology:
  [ingest_node]
      ↓
  [ocr_node]
      ↓
  [tables_node]
      ↓
  [geometry_node]
      ↓
  [viewports_node]
      ↓
  [dom_index_node]
      ↓
  [checkpoint_router]  ← fans out per checkpoint via Send()
      ↓ (aggregated)
  [report_node]

Each node writes its output to the shared PipelineState TypedDict.
Progress updates are written to a JSON progress file so the frontend
can poll /status for real-time feedback.

Memory-safe design:
  - PIL image buffers (150/300 DPI) are released from state after Stage 5.
  - gc.collect() is called after each stage.
  - Ollama + PaddleOCR run sequentially — only one model active per stage.
"""

from __future__ import annotations

import gc
import json
import os
import re
import time
from pathlib import Path
import operator
from typing import Annotated, Any, Dict, List, Optional, TypedDict
from dotenv import load_dotenv

# Load environment configuration (.env)
load_dotenv(dotenv_path=Path(__file__).parent / ".env")
load_dotenv(dotenv_path=Path(__file__).parent.parent / ".env")

# Ensure default environment variables for LangSmith
os.environ.setdefault("LANGCHAIN_TRACING_V2", "true")
os.environ.setdefault("LANGCHAIN_ENDPOINT", "https://api.smith.langchain.com")
os.environ.setdefault("LANGCHAIN_API_KEY", "")
os.environ.setdefault("LANGCHAIN_PROJECT", "langsmith_1")

# Ensure default environment variables for Comet Opik
os.environ.setdefault("OPIK_API_KEY", "")
os.environ.setdefault("OPIK_PROJECT_NAME", "opik_1")

from langgraph.graph import END, StateGraph
from langgraph.types import Send

from stage1_ingestion import ingest_file
from stage2_ocr import run_stage2_for_pdf
from stage3_tables import run_stage3_tables
from stage4_geometry import run_stage4_geometry
from stage5_viewports import run_stage5_for_pdf
from stage6_dom_index import run_stage6_dom_index
from stage7_query import run_checkpoint
from report_generator import save_all_artifacts
from dom_schema import ParsedDrawingPackage, AnnotationNode


# ─────────────────────────────────────────────────────────────────────────────
# Shared state type
# ─────────────────────────────────────────────────────────────────────────────

class PipelineState(TypedDict):
    # Inputs
    project_id:       str
    run_id:           str
    project_dir:      str       # api/projects/<pid>/
    file_records:     List[Dict[str, Any]]  # [{name, serverPath, category}]
    checkpoint_rules: List[Dict[str, Any]]  # loaded rule JSONs
    progress_path:    str       # path to _progress.json

    # Stage outputs (accumulated across files)
    ingestion_results:  List[Dict[str, Any]]  # per-file Stage 1 output
    stage2_results:     List[Dict[str, Any]]  # per-file Stage 2 page records
    table_results:      List[Dict[str, Any]]  # per-file table data
    geometry_results:   Dict[str, Any]        # merged geometry across all files
    viewport_results:   List[Dict[str, Any]]  # per-file viewport data
    dom_packages:       List[Dict[str, Any]]  # serialised ParsedDrawingPackage (dicts)
    vector_indexes:     List[Dict[str, Any]]  # per-file vector index

    # Stage 7 outputs
    checkpoint_verdicts: Annotated[List[Dict[str, Any]], operator.add]

    # Metadata
    user_id:          str
    run_metadata:     Dict[str, Any]
    errors:           List[str]
    _active_cp:       Optional[Dict[str, Any]]


# ─────────────────────────────────────────────────────────────────────────────
# Progress helper
# ─────────────────────────────────────────────────────────────────────────────

def _write_progress(progress_path: str, update: Dict[str, Any]):
    try:
        existing = {}
        p = Path(progress_path)
        if p.exists():
            text = p.read_text(encoding="utf-8").strip()
            if text:
                existing = json.loads(text)
        existing.update(update)
        existing.setdefault("logs", [])
        if "log_msg" in update:
            ts = time.strftime("%H:%M:%S")
            existing["logs"].append(f"[{ts}] {update.pop('log_msg')}")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        print(f"[Pipeline] Progress write error: {exc}")


# ─────────────────────────────────────────────────────────────────────────────
# Stage 1 — Ingestion node
# ─────────────────────────────────────────────────────────────────────────────

def ingest_node(state: PipelineState) -> PipelineState:
    _write_progress(state["progress_path"], {
        "status": "running", "current": "Stage 1: Ingestion",
        "log_msg": "Stage 1: Ingesting PDF and DWG/DXF files...",
    })

    ingestion_results = []
    errors = list(state.get("errors", []))

    for fr in state["file_records"]:
        cat  = fr.get("category", "unknown")
        path = fr.get("serverPath", "")

        # Only ingest CAD/PDF drawing files from proposed and existing drawing categories
        if cat not in ("proposed_dwg", "existing_plans", "proposed", "existing"):
            continue

        ext = Path(path).suffix.lower()
        if ext not in (".pdf", ".dwg", ".dxf"):
            continue

        try:
            result = ingest_file(path, source_category=cat)
            ingestion_results.append(result)
            _write_progress(state["progress_path"], {
                "log_msg": f"  Ingested: {fr.get('name')} ({len(result.get('pdf_pages',[]))} pages)"
            })
        except Exception as exc:
            msg = f"Ingestion failed for {fr.get('name')}: {exc}"
            errors.append(msg)
            print(f"[Stage1] {msg}")

    gc.collect()
    return {**state, "ingestion_results": ingestion_results, "errors": errors}


# ─────────────────────────────────────────────────────────────────────────────
# Stage 2 — OCR node
# ─────────────────────────────────────────────────────────────────────────────

def ocr_node(state: PipelineState) -> PipelineState:
    _write_progress(state["progress_path"], {
        "status": "running", "current": "Stage 2: Multi-Angle OCR",
        "log_msg": "Stage 2: Zone segmentation + PaddleOCR on title block strips...",
    })

    stage2_results = []
    errors = list(state.get("errors", []))

    for ingest_result in state["ingestion_results"]:
        if not ingest_result.get("pdf_pages"):
            stage2_results.append(ingest_result)
            continue
        try:
            enriched_pages = run_stage2_for_pdf(ingest_result)
            # Update ingest_result's pdf_pages with enriched versions
            updated = {**ingest_result, "pdf_pages": enriched_pages}
            stage2_results.append(updated)
            _write_progress(state["progress_path"], {
                "log_msg": f"  OCR complete: {ingest_result.get('file_name')} ({len(enriched_pages)} pages)"
            })
        except Exception as exc:
            msg = f"OCR failed for {ingest_result.get('file_name')}: {exc}"
            errors.append(msg)
            stage2_results.append(ingest_result)

    gc.collect()
    return {**state, "stage2_results": stage2_results, "errors": errors}


# ─────────────────────────────────────────────────────────────────────────────
# Stage 3 — Tables node
# ─────────────────────────────────────────────────────────────────────────────

def tables_node(state: PipelineState) -> PipelineState:
    _write_progress(state["progress_path"], {
        "status": "running", "current": "Stage 3: Table Reconstruction",
        "log_msg": "Stage 3: Docling TableFormer schedule grid reconstruction...",
    })

    table_results = []
    errors = list(state.get("errors", []))

    for file_data in state["stage2_results"]:
        pdf_path   = file_data.get("file_path", "")
        page_recs  = file_data.get("pdf_pages", [])

        if not pdf_path.lower().endswith(".pdf") or not page_recs:
            table_results.append({"file_path": pdf_path, "tables": [], "tag_links": {}, "table_backend": "none"})
            continue
        try:
            result = run_stage3_tables(pdf_path, page_recs)
            result["file_path"] = pdf_path
            table_results.append(result)
            _write_progress(state["progress_path"], {
                "log_msg": f"  Tables: {file_data.get('file_name')} → {len(result['tables'])} table(s) [{result['table_backend']}]"
            })
        except Exception as exc:
            msg = f"Table extraction failed for {file_data.get('file_name')}: {exc}"
            errors.append(msg)
            table_results.append({"file_path": pdf_path, "tables": [], "tag_links": {}, "table_backend": "error"})

    gc.collect()
    return {**state, "table_results": table_results, "errors": errors}


# ─────────────────────────────────────────────────────────────────────────────
# Stage 4 — Geometry node
# ─────────────────────────────────────────────────────────────────────────────

def geometry_node(state: PipelineState) -> PipelineState:
    _write_progress(state["progress_path"], {
        "status": "running", "current": "Stage 4: Vector Geometry Boxing",
        "log_msg": "Stage 4: Deterministic vector boxing check (pdfplumber geometry)...",
    })

    # Load CP-06 rule for keyword configuration
    cp06_rule = next(
        (r for r in state["checkpoint_rules"] if r.get("id") == "CP-06"),
        None,
    )

    merged_annotations: List[AnnotationNode] = []
    unboxed_total = 0
    boxed_total   = 0
    excluded_total = 0
    geo_by_page_per_file: Dict[str, Dict[int, List[AnnotationNode]]] = {}  # file_path -> {page_num -> [AnnotationNode]}
    errors = list(state.get("errors", []))

    # Identify scoped files from CP-06 rule
    scoped_files = {}
    if cp06_rule and "scoped_files" in cp06_rule:
        scoped_files = cp06_rule["scoped_files"]

    # Title-block zone constants for page-name matching (match geometry stage)
    TB_RIGHT_RATIO  = 0.77
    TB_TOP_RATIO    = 0.08
    TB_BOTTOM_RATIO = 0.92

    scoped_pages_total = 0  # Track pages actually matched across all files

    for file_data in state["stage2_results"]:
        fname     = file_data.get("file_name", "")
        file_path = file_data.get("file_path", "")
        page_recs = file_data.get("pdf_pages", [])

        if not page_recs:
            continue

        # Determine scoped pages and GA/DD classification
        is_ga = any(kw in fname.upper() for kw in ["GA", "MD001"])
        scoped_cfg = scoped_files.get(fname)
        scoped_pages: Optional[List[int]] = None
        has_takeoff = False

        if not scoped_cfg:
            continue  # Non-scoped reference files are not evaluated for CP-06

        # Identify scoped page numbers by scanning page content
        scoped_sheet_names = [s.upper() for s in scoped_cfg.get("scoped_sheet_names", [])]

        # 1. Build drawing register map from index pages (e.g. 02-003 -> ACCESS PLAN)
        drg_map: Dict[str, str] = {}
        for reg_pg in page_recs[:2]:
            reg_txt = reg_pg.get("raw_text", "")
            for line in reg_txt.split("\n"):
                m = re.search(r"([A-Z0-9\s'&/\-\(\)]+?)\s+(02-\d{3})\s+([A-Z0-9\s]+)", line)
                if m:
                    drg_map[m.group(2).strip().upper()] = m.group(1).strip().upper()

        scoped_pages = []
        for pg in page_recs:
            page_w = float(pg.get("width_pt", 595))
            page_h = float(pg.get("height_pt", 842))
            words = pg.get("all_words_unified") or pg.get("vector_words", [])

            # Scan bottom-right title block (x >= 0.5*W, y >= 0.6*H) and right column
            tb_words_list = []
            for w in words:
                wx0 = float(w.get("x0", 0))
                wtop = float(w.get("top", 0))
                if (wx0 >= page_w * 0.5 and wtop >= page_h * 0.6) or wx0 >= page_w * TB_RIGHT_RATIO or wtop < page_h * TB_TOP_RATIO or wtop > page_h * TB_BOTTOM_RATIO:
                    tb_words_list.append(w.get("text", ""))

            tb_words_upper = " ".join(tb_words_list).upper()
            raw_up = pg.get("raw_text", "").upper()
            first200 = raw_up[:200]

            # Match against scoped sheet names directly
            is_match = any(sn in tb_words_upper or sn in first200 for sn in scoped_sheet_names)

            # Or match via drawing register code (e.g., 02-003 -> ACCESS PLAN)
            if not is_match and drg_map:
                found_codes = re.findall(r"\b02-\d{3}\b", tb_words_upper)
                for code in found_codes:
                    mapped_name = drg_map.get(code, "")
                    if mapped_name and any(sn in mapped_name or mapped_name in sn for sn in scoped_sheet_names):
                        is_match = True
                        break

            if is_match:
                scoped_pages.append(pg["page_number"])

        scoped_pages_total += len(scoped_pages)

        # Check for takeoff table across ALL pages of this file
        has_takeoff = any(
            sig in pg.get("raw_text", "").upper()
            for pg in page_recs
            for sig in ["PROPOSED TAKEOFF", "TAKEOFF TABLE", "KEY", "LEGEND"]
        )

        # Gather linked tags from Stage 3
        linked_tags: set = set()
        for tr in state.get("table_results", []):
            if tr.get("file_path") == file_path:
                linked_tags.update(tr.get("tag_links", {}).keys())

        try:
            geo = run_stage4_geometry(
                page_records=page_recs,
                scoped_page_numbers=scoped_pages,
                linked_tags=linked_tags,
                has_takeoff_table=has_takeoff,
                is_ga_file=is_ga,
                rule_cfg=cp06_rule,
                source_file=file_path,
            )
            merged_annotations.extend(geo["all_annotations"])
            unboxed_total  += geo["unboxed_count"]
            boxed_total    += geo["boxed_count"]
            excluded_total += geo["excluded_count"]
            # Store per-page annotation mapping keyed by file_path for Stage 6
            geo_by_page_per_file[file_path] = {
                int(k): v for k, v in geo.get("annotations_by_page", {}).items()
            }
            _write_progress(state["progress_path"], {
                "log_msg": (
                    f"  Geometry: {fname} -> {geo['boxed_count']} boxed, "
                    f"{geo['unboxed_count']} unboxed, {geo['excluded_count']} excluded "
                    f"on {len(scoped_pages) if scoped_pages is not None else 'all'} scoped page(s)"
                )
            })
        except Exception as exc:
            msg = f"Geometry check failed for {fname}: {exc}"
            errors.append(msg)

    geometry_results = {
        "all_annotations":        merged_annotations,
        "unboxed_count":          unboxed_total,
        "boxed_count":            boxed_total,
        "excluded_count":         excluded_total,
        "scoped_pages_processed": scoped_pages_total,
        "geo_by_page_per_file":   geo_by_page_per_file,
    }
    gc.collect()
    return {**state, "geometry_results": geometry_results, "errors": errors}


# ─────────────────────────────────────────────────────────────────────────────
# Stage 5 — Viewports node
# ─────────────────────────────────────────────────────────────────────────────

def viewports_node(state: PipelineState) -> PipelineState:
    _write_progress(state["progress_path"], {
        "status": "running", "current": "Stage 5: Viewport Slicing",
        "log_msg": "Stage 5: 300 DPI viewport crop extraction...",
    })

    viewport_results = []
    crops_dir = str(Path(state["project_dir"]) / "crops")
    errors = list(state.get("errors", []))

    for file_data in state["stage2_results"]:
        fname     = file_data.get("file_name", "")
        page_recs = file_data.get("pdf_pages", [])

        if not page_recs:
            viewport_results.append({"file_name": fname, "viewports_by_page": {}})
            continue
        try:
            vp_by_page = run_stage5_for_pdf(page_recs, crops_dir)
            total_vps  = sum(len(v) for v in vp_by_page.values())
            viewport_results.append({
                "file_name": fname,
                "file_path": file_data.get("file_path", ""),
                "viewports_by_page": {
                    str(k): [vp.model_dump() for vp in vps]
                    for k, vps in vp_by_page.items()
                }
            })
            _write_progress(state["progress_path"], {
                "log_msg": f"  Viewports: {fname} → {total_vps} viewport crop(s)"
            })
        except Exception as exc:
            msg = f"Viewport slicing failed for {fname}: {exc}"
            errors.append(msg)
            viewport_results.append({"file_name": fname, "viewports_by_page": {}})

    gc.collect()
    return {**state, "viewport_results": viewport_results, "errors": errors}


# ─────────────────────────────────────────────────────────────────────────────
# Stage 6 — DOM + Index node
# ─────────────────────────────────────────────────────────────────────────────

def dom_index_node(state: PipelineState) -> PipelineState:
    _write_progress(state["progress_path"], {
        "status": "running", "current": "Stage 6: DOM Assembly & Indexing",
        "log_msg": "Stage 6: DOM assembly + nomic-embed-text vector index build...",
    })

    dom_packages_serial = []
    vector_indexes      = []
    errors = list(state.get("errors", []))

    for idx, file_data in enumerate(state["stage2_results"]):
        fname     = file_data.get("file_name", "")
        file_path = file_data.get("file_path", "")
        page_recs = file_data.get("pdf_pages", [])

        if not page_recs:
            continue

        # Gather tables and viewports for this file
        tables_for_file = []
        for tr in state.get("table_results", []):
            if tr.get("file_path") == file_path:
                tables_for_file = tr.get("tables", [])
                break

        vp_by_page = {}
        for vr in state.get("viewport_results", []):
            if vr.get("file_path") == file_path:
                from dom_schema import DrawingViewport, BBox
                for pg_str, vps in vr.get("viewports_by_page", {}).items():
                    pg_num = int(pg_str)
                    # Use model_validate (not **dict) so Pydantic correctly
                    # coerces nested bbox dicts and annotation lists
                    vp_by_page[pg_num] = [
                        DrawingViewport.model_validate(vp) for vp in vps
                    ]
                break

        # Geometry per page — use the per-file annotations_by_page dict stored in Stage 4
        # This avoids the hardcoded pg=1 bug and ensures annotations route to correct pages
        geo_by_page_per_file = state.get("geometry_results", {}).get("geo_by_page_per_file", {})
        geo_by_page: Dict[int, List[AnnotationNode]] = geo_by_page_per_file.get(file_path, {})

        dom_dir    = str(Path(state["project_dir"]) / "dom" / Path(fname).stem)
        index_path = str(Path(state["project_dir"]) / f"vector_index_{Path(fname).stem}.json")

        try:
            ingest_result = state["ingestion_results"][idx] if idx < len(state["ingestion_results"]) else file_data

            package, v_index = run_stage6_dom_index(
                ingestion_result=ingest_result,
                stage2_pages=page_recs,
                tables=tables_for_file,
                viewports_by_page=vp_by_page,
                geometry_by_page=geo_by_page,
                dom_dir=dom_dir,
                index_path=index_path,
            )
            dom_packages_serial.append(package.model_dump())
            vector_indexes.append(v_index)
            if ingest_result.get("ext", "").lower() in (".dwg", ".dxf"):
                layer_count = len(ingest_result.get("dxf_layers", {}))
                entity_count = sum(len(v) for v in ingest_result.get("dxf_layers", {}).values())
                metric = f"{layer_count} layers, {entity_count} entities"
            else:
                metric = f"{len(package.pages)} pages"

            _write_progress(state["progress_path"], {
                "log_msg": f"  DOM + Index: {fname} -> {metric}, {len(v_index.get('chunks',[]))} chunks"
            })
        except Exception as exc:
            msg = f"DOM/Index failed for {fname}: {exc}"
            errors.append(msg)

    gc.collect()
    return {
        **state,
        "dom_packages":  dom_packages_serial,
        "vector_indexes": vector_indexes,
        "errors":        errors,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Stage 7 — Checkpoint router
# ─────────────────────────────────────────────────────────────────────────────

def checkpoint_router(state: PipelineState):
    """Fan out — one Send per checkpoint rule."""
    return [
        Send("checkpoint_node", {**state, "_active_cp": cp})
        for cp in state["checkpoint_rules"]
    ]


def checkpoint_node(state: PipelineState) -> PipelineState:
    """Evaluate a single checkpoint (Lane A or Lane B)."""
    cp = state.get("_active_cp", {})
    if not cp:
        return state

    _write_progress(state["progress_path"], {
        "log_msg": f"  Evaluating {cp.get('id')} — {cp.get('name')} ..."
    })

    # Reconstruct ParsedDrawingPackage objects from serialised dicts
    from dom_schema import ParsedDrawingPackage as PDP
    packages = [PDP.model_validate(d) for d in state.get("dom_packages", [])]

    try:
        result = run_checkpoint(
            cp=cp,
            packages=packages,
            vector_indexes=state.get("vector_indexes", []),
            geometry_results=state.get("geometry_results"),
            table_results=state.get("table_results", []),
        )
    except Exception as exc:
        result = {
            "checkpoint_id":   cp.get("id", "?"),
            "checkpoint_name": cp.get("name", ""),
            "verdict":         "INCONCLUSIVE",
            "confidence":      0,
            "reason":          f"Evaluation error: {exc}",
            "provenance":      [],
            "llm_metrics":     {},
            "elapsed_ms":      0,
            "tokens_used":     0,
            "lane":            "ERROR",
        }

    _write_progress(state["progress_path"], {
        "log_msg": f"  {cp.get('id')}: {result.get('verdict')} (confidence {result.get('confidence')}%)"
    })

    return {"checkpoint_verdicts": [result]}


# ─────────────────────────────────────────────────────────────────────────────
# Report node
# ─────────────────────────────────────────────────────────────────────────────

def report_node(state: PipelineState) -> PipelineState:
    _write_progress(state["progress_path"], {
        "status": "running", "current": "Generating reports",
        "log_msg": "Generating final_report.json, token_log.json, PDFs...",
    })

    run_dir = str(Path(state["project_dir"]) / "reports" / state["run_id"])

    # Collect run metadata
    total_tokens = sum(
        r.get("tokens_used", 0) for r in state.get("checkpoint_verdicts", [])
    )
    total_ms = sum(
        r.get("elapsed_ms", 0) for r in state.get("checkpoint_verdicts", [])
    )
    pages_processed = sum(
        len(fd.get("pdf_pages", [])) for fd in state.get("stage2_results", [])
    )
    run_metadata = {
        **state.get("run_metadata", {}),
        "total_tokens":      total_tokens,
        "total_latency_ms":  total_ms,
        "files_processed":   len(state.get("stage2_results", [])),
        "pages_processed":   pages_processed,
        "pipeline":          "neuro_symbolic_langgraph",
        "model":             "gemma4:cloud",
        "errors":            state.get("errors", []),
    }

    try:
        paths = save_all_artifacts(
            project_id=state["project_id"],
            run_id=state["run_id"],
            checkpoint_results=state.get("checkpoint_verdicts", []),
            run_metadata=run_metadata,
            out_dir=run_dir,
        )
        _write_progress(state["progress_path"], {
            "status":    "complete",
            "completed": len(state.get("checkpoint_verdicts", [])),
            "total":     len(state.get("checkpoint_rules", [])),
            "log_msg":   f"Evaluation complete. Artifacts saved to {run_dir}",
        })
    except Exception as exc:
        _write_progress(state["progress_path"], {
            "status":  "error",
            "log_msg": f"Report generation failed: {exc}",
        })

    return state


# ─────────────────────────────────────────────────────────────────────────────
# Graph assembly
# ─────────────────────────────────────────────────────────────────────────────

def build_pipeline_graph() -> StateGraph:
    """Assemble and compile the LangGraph StateGraph."""
    graph = StateGraph(PipelineState)

    # Add all nodes
    graph.add_node("ingest_node",           ingest_node)
    graph.add_node("ocr_node",              ocr_node)
    graph.add_node("tables_node",           tables_node)
    graph.add_node("geometry_node",         geometry_node)
    graph.add_node("viewports_node",        viewports_node)
    graph.add_node("dom_index_node",        dom_index_node)
    graph.add_node("checkpoint_node",       checkpoint_node)
    graph.add_node("report_node",           report_node)

    # Sequential edges (ingestion pipeline)
    graph.add_edge("ingest_node",   "ocr_node")
    graph.add_edge("ocr_node",      "tables_node")
    graph.add_edge("tables_node",   "geometry_node")
    graph.add_edge("geometry_node", "viewports_node")
    graph.add_edge("viewports_node","dom_index_node")

    # Fan-out: checkpoint_router dispatches via Send()
    graph.add_conditional_edges(
        "dom_index_node",
        checkpoint_router,
        ["checkpoint_node"],
    )

    # All checkpoints converge to report
    graph.add_edge("checkpoint_node", "report_node")
    graph.add_edge("report_node",     END)

    graph.set_entry_point("ingest_node")
    return graph.compile()


# Compiled graph singleton
_PIPELINE_GRAPH = None

def get_pipeline_graph():
    global _PIPELINE_GRAPH
    if _PIPELINE_GRAPH is None:
        _PIPELINE_GRAPH = build_pipeline_graph()
    return _PIPELINE_GRAPH


# ─────────────────────────────────────────────────────────────────────────────
# Entry point for server.py
# ─────────────────────────────────────────────────────────────────────────────

def run_pipeline(
    project_id: str,
    run_id: str,
    project_dir: str,
    file_records: List[Dict[str, Any]],
    checkpoint_rules: List[Dict[str, Any]],
    progress_path: str,
    user_id: str = "system",
):
    """
    Execute the full 7-stage LangGraph evaluation pipeline synchronously.
    Intended to be called in a background thread by the Flask server.
    """
    initial_state: PipelineState = {
        "project_id":       project_id,
        "run_id":           run_id,
        "project_dir":      project_dir,
        "file_records":     file_records,
        "checkpoint_rules": checkpoint_rules,
        "progress_path":    progress_path,
        "ingestion_results":  [],
        "stage2_results":     [],
        "table_results":      [],
        "geometry_results":   {},
        "viewport_results":   [],
        "dom_packages":       [],
        "vector_indexes":     [],
        "checkpoint_verdicts": [],
        "user_id":          user_id,
        "run_metadata":     {},
        "errors":           [],
        "_active_cp":       None,
    }

    pipeline = get_pipeline_graph()
    
    # Initialize callbacks for Opik & LangSmith
    callbacks = []
    try:
        from opik.integrations.langchain import OpikTracer
        callbacks.append(OpikTracer(project_name=os.environ.get("OPIK_PROJECT_NAME", "opik_1")))
    except Exception as exc:
        print(f"[Telemetry] OpikTracer warning: {exc}")

    invoke_config: Dict[str, Any] = {
        "run_name": f"Strelza-Evaluation-{project_id}",
        "metadata": {
            "project_id": project_id,
            "run_id":     run_id,
            "user_id":    user_id,
            "model":      "gemma4:cloud",
            "eval_mode":  "neuro_symbolic",
        },
        "tags": ["strelza_eval", "langgraph", "gemma4", project_id],
    }
    if callbacks:
        invoke_config["callbacks"] = callbacks

    try:
        pipeline.invoke(initial_state, config=invoke_config)
    except Exception as exc:
        _write_progress(progress_path, {
            "status":  "error",
            "log_msg": f"Pipeline crashed: {exc}",
        })
        raise
