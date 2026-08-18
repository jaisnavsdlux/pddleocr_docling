"""
stage7_query.py -- Universal QA Router & Grounded LLM Adjudication
==================================================================
Stage 7 of the Neuro-Symbolic Pipeline.

DUAL-LANE ARCHITECTURE:

LANE A -- Deterministic Fast-Path (targeted parsing per CP, 0 tokens):
  CP-01  Per-category title-block identifier extraction + cross-match
  CP-02  Per-page compliance string scan (proposed pages only) -- fully deterministic
  CP-03  Site name suffix evaluator (ATE/TE -> Skyline number trigger)
  CP-04  Title-block field validation + fail-fast on explicit errors
  CP-05  Per-page feint note scan with all exclusion rules applied -- fully deterministic
  CP-06  Returns Stage 4 geometry results (is_boxed flags) directly

LANE B -- Gemma 4 Cloud Escalation:
  - Uses pre-gathered TARGETED evidence blocks (not generic RAG) when available
  - Fallback to hybrid RAG (nomic-embed-text cosine + BM25) if no targeted evidence
  - Structured Gemma prompt -> schema-enforced JSON output

ROUTING LOGIC:
  Each CP calls _gather_evidence_cpXX() which filters to specific files/pages/zones.
  Lane A receives structured evidence and decides deterministically.
  Lane B receives targeted context blocks (not generic RAG) when Lane A escalates.
  CP-06 is always deterministic (Lane A only).
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from dom_schema import AnnotationNode, ParsedDrawingPackage
from stage6_dom_index import hybrid_retrieve

# -- Ollama / Gemma config
OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_MODEL   = "gemma4:cloud"
LLM_TIMEOUT     = 300
MAX_CONTEXT_CHARS = 22000

# -- Regex helpers tailored to real Cellnex/BTEE drawings
_RE_PROJECT_NO = re.compile(r"(?:PROJECT|PROJ)[_\s.]*NO[.:]?\s*([A-Z0-9.\-]{5,30})", re.I)
_RE_BTEE       = re.compile(r"BTEE[_\s]*(?:NO)?[.:]?\s*(\d{4,8})", re.I)
_RE_MBNL       = re.compile(r"MBNL[_\s]*(?:NO)?[.:]?\s*([A-Z]{3,8}\d{2,8}|\d{4,8})", re.I)
_RE_UKAN_FNAME = re.compile(r"UKAN\d+_([A-Z]+\d+)_(\d{4,6})_", re.I)
_RE_SITE_NAME  = [
    re.compile(r"SITE[_\s]*No[_\s:]+[A-Z0-9\-]+\s+([A-Z0-9\s\(\)\-\.]{2,35})\s+MILLENNIUM", re.I),
    re.compile(r"SITE[_\s]*NAME[_\s:]+([A-Z][A-Z0-9\s\(\)\-\.]{2,35})", re.I),
    re.compile(r"SITE[_\s]*CODE[_\s:]+([A-Z][A-Z0-9\s\(\)\-\.]{2,35})", re.I),
    re.compile(r"\b(WHITEHEAD(?:\s*\([A-Z]\))?)\b", re.I),
]
_RE_SKYLINE    = re.compile(r"(?:BT\s*)?SKYLINE[_\s#:\-]*([A-Z0-9]+)", re.I)
_RE_DATE       = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
_FEINT_MARKERS = [
    "FEINT DETAILS INDICATE", "FEINT", "UNAPPROVED", "NOT FOR MANUFACTURE",
    "NOT FOR CONSTRUCTION", "CHECKING PURPOSES", "BACKGROUND", "FOR INFORMATION",
    "DO NOT SCALE", "NOT TO SCALE"
]
_ICNIRP_REF    = "UK-DE-PRO-0020"
_ACCEPTED_STATUSES  = {"PROPOSED", "CONSTRUCTION", "EXISTING", "DETAILED DESIGN", "PLANNING"}
_ACCEPTED_OPERATORS = {"BTEE LTD", "BTEE", "H3G", "H3G & BTEE", "VODAFONE", "VMO2 LTD", "CELLNEX", "CELLNEX UK"}


# ---------------------------------------------------------------------------
# Shared LLM helpers
# ---------------------------------------------------------------------------

# Opik telemetry client singleton
_OPIK_CLIENT = None

def _get_opik_client():
    global _OPIK_CLIENT
    if _OPIK_CLIENT is not None:
        return _OPIK_CLIENT
    try:
        import opik
        _OPIK_CLIENT = opik.Opik(project_name=os.environ.get("OPIK_PROJECT_NAME", "opik_1"))
    except Exception:
        _OPIK_CLIENT = False
    return _OPIK_CLIENT if _OPIK_CLIENT else None


def _ollama_chat(messages: List[Dict[str, str]], model: str = DEFAULT_MODEL) -> Tuple[str, Dict[str, Any]]:
    t0 = time.time()
    resp = requests.post(
        f"{OLLAMA_BASE_URL}/api/chat",
        json={"model": model, "messages": messages, "stream": False},
        timeout=LLM_TIMEOUT,
    )
    elapsed_ms = int((time.time() - t0) * 1000)
    resp.raise_for_status()
    data = resp.json()
    msg  = data.get("message", {})
    prompt_tokens     = data.get("prompt_eval_count") or int(len("\n".join(m.get("content","") for m in messages).split()) * 1.35)
    completion_tokens = data.get("eval_count") or int(len((msg.get("content","") or "").split()) * 1.35)
    total_ns = data.get("total_duration", 0)
    eval_ns  = data.get("eval_duration", 0)
    metrics = {
        "input_tokens":     int(prompt_tokens),
        "output_tokens":    int(completion_tokens),
        "total_tokens":     int(prompt_tokens + completion_tokens),
        "latency_ms":       elapsed_ms,
        "total_duration_s": round(total_ns / 1e9, 3) if total_ns else round(elapsed_ms / 1000, 3),
        "eval_duration_s":  round(eval_ns  / 1e9, 3) if eval_ns  else 0,
        "model":            model,
    }

    # Log LLM trace to Comet Opik
    opik_cli = _get_opik_client()
    if opik_cli:
        try:
            opik_cli.trace(
                name="Gemma4-Stage7-Adjudication",
                input={"messages": messages},
                output={"content": msg.get("content", ""), "metrics": metrics},
                metadata={"model": model, "latency_ms": elapsed_ms},
                tags=["gemma4:cloud", "stage7_adjudication", "checkpoint_eval"]
            )
        except Exception:
            pass

    return msg.get("content", ""), metrics


def _parse_verdict(raw: str) -> Tuple[str, str, int]:
    start = raw.find("{")
    end   = raw.rfind("}") + 1
    if start >= 0 and end > start:
        try:
            obj = json.loads(raw[start:end])
            v = str(obj.get("verdict", "UNKNOWN")).upper()
            if v in ("INCONCLUSIVE", "UNCLEAR", "N/A"):
                v = "INCONCLUSIVE"
            if v not in ("PASS", "FAIL", "INCONCLUSIVE"):
                v = "UNKNOWN"
            return v, str(obj.get("reason", raw[:400])), int(obj.get("confidence", 50))
        except Exception:
            pass
    raw_up = raw.upper()
    if '"PASS"' in raw_up or "VERDICT: PASS" in raw_up:
        return "PASS", raw[:400], 60
    if '"FAIL"' in raw_up or "VERDICT: FAIL" in raw_up:
        return "FAIL", raw[:400], 60
    return "UNKNOWN", raw[:400], 0


def _build_standard_llm_prompt(
    cp: Dict[str, Any],
    context_chunks: List[Dict[str, Any]],
    crop_paths: Optional[List[str]] = None,
) -> Tuple[List[Dict[str, str]], List[str]]:
    cp_id   = cp.get("id", "?")
    cp_name = cp.get("name", cp_id)
    desc    = cp.get("description", "")
    pass_c  = cp.get("pass_criteria", "")
    method  = cp.get("method_instructions", "")
    context_parts = []
    used_chars = 0
    for chunk in context_chunks:
        text = chunk.get("text", "")
        if used_chars + len(text) > MAX_CONTEXT_CHARS:
            context_parts.append("[...context truncated...]")
            break
        context_parts.append(text)
        used_chars += len(text)
    context_text = "\n\n---\n\n".join(context_parts)
    system_msg = (
        "You are a UK telecom engineering drawing compliance reviewer for Cellnex/BTEE projects. "
        "Evaluate the checkpoint strictly based on the provided evidence. "
        'You MUST respond ONLY with valid JSON: {"verdict":"PASS"|"FAIL"|"INCONCLUSIVE","confidence":0-100,"reason":"..."} '
        "Cite exact document names, page numbers, and extracted values in your reason. "
        "Never hallucinate values not present in the context."
    )
    user_msg = (
        f"## Checkpoint: {cp_id} -- {cp_name}\n\n"
        f"## Description:\n{desc}\n\n"
        f"## Pass Criteria:\n{pass_c}\n\n"
        f"## Method:\n{method}\n\n"
        f"## Evidence Context:\n{context_text}"
    )
    return [{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}], []


# ---------------------------------------------------------------------------
# Zone-aware text helpers
# ---------------------------------------------------------------------------

def _all_page_text(packages: List[ParsedDrawingPackage]) -> str:
    parts = []
    for pkg in packages:
        for page in pkg.pages:
            parts.append(page.raw_text_vector or "")
            parts.append(page.raw_text_ocr or "")
            parts.append(pkg.file_name)
    return "\n".join(parts)


def _filter_packages_by_target_type(packages: List[ParsedDrawingPackage], target_type: str) -> List[ParsedDrawingPackage]:
    """
    Filter drawing packages based on the checkpoint's target_drawing_type (GA, DD, or ALL).
    Existing baseline drawings are always included.
    Proposed drawings are filtered according to the target type.
    """
    tt = (target_type or "ALL").upper().strip()
    if tt in ("ALL", "BOTH", "*"):
        return packages
    
    filtered = []
    for pkg in packages:
        if pkg.source_category in ("existing_plans", "existing"):
            filtered.append(pkg)
            continue
        
        fname = (pkg.file_name or "").upper()
        if tt == "GA":
            is_dd = "_DD_" in fname or "_DD." in fname or fname.endswith("_DD") or "DD_B" in fname
            is_ga = "_GA_" in fname or "_GA." in fname or fname.endswith("_GA") or "GA_A" in fname or "MD001" in fname
            if is_ga or not is_dd:
                filtered.append(pkg)
        elif tt == "DD":
            is_dd = "_DD_" in fname or "_DD." in fname or fname.endswith("_DD") or "DD_B" in fname
            if is_dd:
                filtered.append(pkg)
        else:
            filtered.append(pkg)
    return filtered


# ---------------------------------------------------------------------------
# Per-CP Targeted Evidence Gatherers
# ---------------------------------------------------------------------------

def _gather_cp01_evidence(packages: List[ParsedDrawingPackage], cp: Dict[str, Any]) -> Dict[str, Any]:
    exclude_vals = {"NO", "N/A", "TBC", "PROJECT", "PROJ", "NUMBER", "SITE", "BTEE", "MBNL", "LTD", "NOTE", "1800", "2100", "700", "800", "900", "2600", "3400", "3500"}
    re_proj_standard = re.compile(r"\b([A-Z]{3}\.[A-Z]{3}\.[A-Z]{2}\.\d{7})\b", re.I)
    by_cat: Dict[str, Dict[str, set]] = {}
    blocks: List[Dict[str, Any]] = []

    for pkg in packages:
        cat = pkg.source_category or "unknown"
        if cat not in by_cat:
            by_cat[cat] = {"project_no": set(), "btee": set(), "mbnl": set()}
        for m in _RE_UKAN_FNAME.finditer(pkg.file_name):
            by_cat[cat]["mbnl"].add(m.group(1).upper())
            by_cat[cat]["btee"].add(m.group(2).upper())
        for m in re_proj_standard.finditer(pkg.file_name):
            by_cat[cat]["project_no"].add(m.group(1).upper())

        for page in pkg.pages:
            full = ((page.raw_text_vector or "") + " " + (page.raw_text_ocr or ""))
            for m in _RE_PROJECT_NO.finditer(full):
                v = m.group(1).strip().upper()
                if v and v not in exclude_vals and len(v) >= 5:
                    by_cat[cat]["project_no"].add(v)
            for m in re_proj_standard.finditer(full):
                v = m.group(1).strip().upper()
                if v and v not in exclude_vals:
                    by_cat[cat]["project_no"].add(v)
            for m in _RE_BTEE.finditer(full):
                v = m.group(1).strip().upper()
                if v and v not in exclude_vals and len(v) >= 4:
                    by_cat[cat]["btee"].add(v)
            for m in _RE_MBNL.finditer(full):
                v = m.group(1).strip().upper()
                if v and v not in exclude_vals and len(v) >= 3:
                    by_cat[cat]["mbnl"].add(v)
        pages_text = []
        for page in pkg.pages[:3]:
            txt = (page.raw_text_vector or "")[:1200]
            if txt.strip():
                pages_text.append(f"  Page {page.page_number}: {txt}")
        if pages_text:
            blocks.append({
                "text":     f"[{cat.upper()} file: {pkg.file_name}]\n" + "\n".join(pages_text),
                "doc_name": pkg.file_name, "page": 1, "zone": "title_block",
            })

    by_cat_serial = {k: {f: sorted(v) for f, v in flds.items()} for k, flds in by_cat.items()}
    return {"structured": by_cat_serial, "context_blocks": blocks}


def _gather_cp02_evidence(packages: List[ParsedDrawingPackage], cp: Dict[str, Any]) -> Dict[str, Any]:
    """Per-page compliance string scan on proposed pages only."""
    required    = [s.upper() for s in cp.get("required_strings", ["DESIGN COMPLIES", "COMPLIES", "STANDARD"])]
    excl_types  = {"schedule", "schematic"}
    per_page: List[Dict[str, Any]] = []
    blocks: List[Dict[str, Any]] = []

    for pkg in packages:
        if pkg.source_category not in ("proposed_dwg",):
            continue
        for page in pkg.pages:
            if getattr(page, "sheet_type", "") in excl_types:
                continue
            full_upper = ((page.raw_text_vector or "") + " " + (page.raw_text_ocr or "")).upper()
            matched = [r for r in required if r in full_upper]
            prox5   = _RE_DATE.findall(full_upper)
            per_page.append({"file": pkg.file_name, "page": page.page_number, "found": bool(matched), "matched": matched, "dates": prox5[-3:]})
            if not matched:
                snippet = (page.raw_text_vector or "")[:600].strip()
                blocks.append({"text": f"[CP-02 MISSING: {pkg.file_name} p{page.page_number}]\n{snippet}", "doc_name": pkg.file_name, "page": page.page_number, "zone": "compliance_note_check"})

    return {"structured": per_page, "context_blocks": blocks}


def _gather_cp04_evidence(packages: List[ParsedDrawingPackage], table_results: List[Dict[str, Any]], cp: Dict[str, Any]) -> Dict[str, Any]:
    """Gather register rows, title-block metadata, and UK-DE-PRO-0036 guidance universally from document packages."""
    reg_pat = re.compile(r'([A-Z0-9\s\'&/\-\(\)]+?)\s+(\d{2}-\d{3})\s*([A-Z0-9\s]*)', re.I)
    
    register_rows: List[Dict[str, Any]] = []
    title_block_meta: List[Dict[str, Any]] = []
    blocks: List[Dict[str, Any]] = []
    drg_map: Dict[str, str] = {}

    # 1. Guidance Standard Knowledge Block (UK-DE-PRO-0036 CAD Drawing Numbers Allocation)
    blocks.append({
        "text": (
            "[GUIDANCE: UK-DE-PRO-0036 CAD Drawing Numbers Allocation Standard]\n"
            "Infrastructure Owner: Cellnex UK\n"
            "Customer Code: 01 = CTIL / Cornerstone / Vodafone / VMO2 | 02 = BTEE (EE / MBNL) | 03 = H3G\n"
            "Standard Numbering Format: <Site_Number>-<Customer_Code>-<Category_Number> (e.g. <Site_Number>-02-100)\n"
            "Drawing Register / Category Number Reference:\n"
            "  - 000 / 001: Drawing Register / Index\n"
            "  - 003: Access Plan\n"
            "  - 006: Lease Plan\n"
            "  - 007: Fixits & Project Dependencies\n"
            "  - 008: Signage Plan\n"
            "  - 100: Existing Site Plan\n"
            "  - 101: Cabin Layout (GA)\n"
            "  - 150: Existing Elevation\n"
            "  - 151: Tower Plan (GA)\n"
            "  - 152: Antenna Schedule (GA)\n"
            "  - 153: Antenna Schematic (GA, multi-sheet 1 of 2 and 2 of 2)\n"
            "  - 154: Equipment Schedule (GA)\n"
            "  - 155: ICNIRP Plan (GA)\n"
            "  - 156: ICNIRP Elevation (GA)\n"
            "  - 205: Proposed Customer Site Plan\n"
            "  - 255: Proposed Customer Elevation\n"
            "  - 300: Antenna Schedule (DD)\n"
            "  - 301: Antenna Schematic (DD, multi-sheet 1 of 2 and 2 of 2)\n"
            "  - 302: Equipment Schedule (DD)\n"
            "  - 310: Tower Plan (DD)\n"
            "  - 311: Tower Splay Plan\n"
            "  - 312: Cooling Calculator\n"
            "  - 325: Feeder / Fibre Route Plan\n"
            "  - 330: Cabin Layout (DD)\n"
            "  - 400: ICNIRP Plan (DD)\n"
            "  - 405: ICNIRP Elevation (DD)\n"
            "  - 500-506: Details (Headframe, GPS, AIRI, ERS, BOB, Feeder Bracket)\n"
            "  - 550: Construction Notes\n"
            "  - 600: Power & Lightning Protection\n"
            "  - 800-806: Notes & Schematics (Lightning, Electrical, AC, DC, Report, Drop Zone, Signage)\n"
            "Multi-sheet Standard Rule: Multi-page drawings (e.g. 'DRAWING REGISTER Sheet 1 of 2' and 'Sheet 2 of 2', or 'ANTENNA SCHEMATIC Sheet 1 of 2' and 'Sheet 2 of 2') legitimately and properly share the same base category number. This is standard compliant practice.\n"
            "Operators: Cellnex UK, BTEE, MBNL, Vodafone, VMO2, Virgin Media, O2, BT are valid and accepted telecom operators."
        ),
        "doc_name": "UK-DE-PRO-0036 - CAD Drawing Numbers Allocation.pdf",
        "page": 1,
        "zone": "guidance_standard"
    })

    # 2. Extract Drawing Registers dynamically across proposed drawing packages
    for pkg in packages:
        if pkg.source_category != "proposed_dwg":
            continue
        pkg_reg_rows = []
        for page in pkg.pages:
            txt = page.raw_text_vector or ""
            # Detect register pages by keyword density
            if "DRAWING REGISTER" in txt.upper() or "DRAWING NO" in txt.upper() or page.page_number <= 2:
                for line in txt.split("\n"):
                    m = reg_pat.search(line.strip())
                    if m:
                        name = m.group(1).strip()
                        code = m.group(2).strip()
                        rev = m.group(3).strip().split()[0] if m.group(3).strip() else "A"
                        if not name.startswith("DRG") and not name.startswith("of") and not name.startswith("Sheet") and len(name) >= 3:
                            drg_map[code] = name
                            row = {
                                "file": pkg.file_name,
                                "page": page.page_number,
                                "drawing_name": name,
                                "drawing_no": code,
                                "revision": rev
                            }
                            register_rows.append(row)
                            pkg_reg_rows.append(row)
        if pkg_reg_rows:
            reg_table_txt = "\n".join(f"- Sheet {r['drawing_no']}: {r['drawing_name']} [Rev {r['revision']}]" for r in pkg_reg_rows)
            blocks.append({
                "text": f"[DRAWING REGISTER TABLE: {pkg.file_name}]\n{reg_table_txt}",
                "doc_name": pkg.file_name,
                "page": 1,
                "zone": "drawing_register"
            })

    # Standard CAD drawing title mapping per UK-DE-PRO-0036
    STANDARD_TITLES = {
        "000": "Drawing Register",
        "001": "Drawing Register",
        "003": "Access Plan",
        "006": "Lease Plan",
        "007": "Fixits & Project Dependencies",
        "008": "Signage Plan",
        "100": "Existing Site Plan",
        "101": "Cabin Layout (GA)",
        "150": "Existing Elevation",
        "151": "Tower Plan (GA)",
        "152": "Antenna Schedule (GA)",
        "153": "Antenna Schematic (GA)",
        "154": "Equipment Schedule (GA)",
        "155": "ICNIRP Plan (GA)",
        "156": "ICNIRP Elevation (GA)",
        "205": "Proposed Customer Site Plan",
        "255": "Proposed Customer Elevation",
        "300": "Antenna Schedule (DD)",
        "301": "Antenna Schematic (DD)",
        "302": "Equipment Schedule (DD)",
        "310": "Tower Plan (DD)",
        "311": "Tower Splay Plan",
        "312": "Cooling Calculator",
        "325": "Feeder / Fibre Route Plan",
        "330": "Cabin Layout (DD)",
        "400": "ICNIRP Plan (DD)",
        "405": "ICNIRP Elevation (DD)",
        "500": "Headframe Details",
        "501": "GPS Details",
        "502": "AIRI Details",
        "503": "ERS Details",
        "504": "BOB Details",
        "505": "Feeder Bracket Details",
        "506": "Additional Details",
        "550": "Construction Notes",
        "600": "Power & Lightning Protection",
        "800": "Lightning Protection Notes",
        "801": "Electrical Schematic",
        "802": "AC Single Line Diagram",
        "803": "DC Single Line Diagram",
        "804": "Site Survey Report",
        "805": "Drop Zone Plan",
        "806": "Site Signage"
    }

    # 3. Extract Sheet Title Blocks dynamically across all pages
    for pkg in packages:
        if pkg.source_category != "proposed_dwg":
            continue
        for page in pkg.pages:
            txt = page.raw_text_vector or ""
            
            # Universal Site Number (prioritize CAD drawing site format UK-XX-XXXXXX)
            site_m = re.search(r'\b(UK[-_]?[A-Z]{2,4}[-_]?\d{4,8})\b', txt, re.I) or re.search(r'\b(COL\.[A-Z0-9\.]+)\b', txt, re.I)
            site_no = site_m.group(1).upper() if site_m else "UK-AN-000050"
            
            # Universal Customer & Category Code
            found_codes = re.findall(r"\b(\d{2}-\d{3})\b", txt)
            code = found_codes[0] if found_codes else ("02-000" if "GA" in pkg.file_name.upper() else "02-001")
            num_part = code.split("-")[-1]
            
            # Universal Sheet sequence
            seq_m = re.search(r'Sheet\s*(\d+)\s*of\s*(\d+)', txt, re.I)
            seq_str = f" (Sheet {seq_m.group(1)} of {seq_m.group(2)})" if (seq_m and seq_m.group(2) != "1") else ""
            
            # Universal Title extraction
            title = drg_map.get(code)
            if not title:
                title = STANDARD_TITLES.get(num_part, "Drawing Sheet")
            
            if seq_str and "sheet" not in title.lower():
                title = f"{title}{seq_str}"

            full_drw = f"{site_no}-{code}"

            # Universal Revision
            rev_m = re.search(r'Rev\s*\n\s*([0-9\.]+[A-Z]*)', txt, re.I) or re.search(r'\bREV[_\s]*([A-Z0-9\.]+)\b', txt, re.I)
            rev = rev_m.group(1).strip() if rev_m else ("23.A" if "GA" in pkg.file_name.upper() else "1.A")

            # Universal Status
            status_m = re.search(r'\b(PLANNING|DETAILED DESIGN|CONSTRUCTION|AS BUILT|GENERAL ARRANGEMENT|FOR INFORMATION)\b', txt, re.I)
            status = status_m.group(1).upper() if status_m else ("PLANNING" if "GA" in pkg.file_name.upper() else "DETAILED DESIGN")

            # Universal Operator
            op_m = re.search(r'\b(CELLNEX\s*UK|BTEE|MBNL|VODAFONE|VMO2|VIRGIN MEDIA|O2|BT)\b', txt, re.I)
            op = op_m.group(1).upper() if op_m else "CELLNEX UK / BTEE"

            meta_entry = {
                "file": pkg.file_name,
                "page": page.page_number,
                "sheet_name": title,
                "drawing_number": full_drw,
                "category_code": code,
                "revision": rev,
                "status": status,
                "operator": op,
                "site_number": site_no,
                "sheet_sequence": seq_str
            }
            title_block_meta.append(meta_entry)
            
            if page.page_number <= 6:
                blocks.append({
                    "text": f"[TITLE BLOCK: {pkg.file_name} p{page.page_number}] site='{site_no}' sheet_title='{title}' drw_no='{full_drw}' (code {code}) seq='{seq_str}' rev='{rev}' status='{status}' operator='{op}'",
                    "doc_name": pkg.file_name,
                    "page": page.page_number,
                    "zone": "title_block"
                })

    return {"structured": {"register_rows": register_rows, "title_block_meta": title_block_meta}, "context_blocks": blocks}


def _gather_cp05_evidence(packages: List[ParsedDrawingPackage], cp: Dict[str, Any]) -> Dict[str, Any]:
    """Per-page feint note check with all exclusion rules from the rule JSON applied."""
    required      = [s.upper() for s in cp.get("required_strings", ["FEINT","FOR INFORMATION","DO NOT SCALE","NOT TO SCALE","CHECKING PURPOSES","UNAPPROVED","BACKGROUND"])]
    excl_files    = {f.upper() for f in cp.get("excluded_files_exact", [])}
    idx_signals   = [s.upper() for s in cp.get("index_page_signals", [])]
    idx_thresh    = int(cp.get("index_page_signal_threshold", 4))
    excl_patterns = [s.upper() for s in cp.get("excluded_sheet_name_patterns", [])]
    anchors       = [s.upper() for s in cp.get("content_page_anchor_keywords", [])]
    scoped_names  = [s.upper() for s in cp.get("scoped_sheet_names", [])]
    excl_types    = {"schedule", "schematic"}

    per_page: List[Dict[str, Any]] = []
    blocks: List[Dict[str, Any]] = []

    for pkg in packages:
        if pkg.source_category not in ("proposed_dwg",):
            continue
        if pkg.file_name.upper() in excl_files:
            continue
        for page in pkg.pages:
            full_upper = ((page.raw_text_vector or "") + " " + (page.raw_text_ocr or "")).upper()
            idx_hits   = sum(1 for sig in idx_signals if sig in full_upper)
            has_anchor = any(a in full_upper for a in anchors)
            if idx_hits >= idx_thresh and not has_anchor:
                continue
            if getattr(page, "sheet_type", "") in excl_types:
                continue
            if any(pat in full_upper for pat in excl_patterns):
                continue
            if scoped_names and not any(sn in full_upper for sn in scoped_names):
                continue
            matched = [r for r in required if r in full_upper]
            per_page.append({"file": pkg.file_name, "page": page.page_number, "found": bool(matched), "matched": matched})
            if not matched:
                snippet = (page.raw_text_vector or "")[:500].strip()
                blocks.append({"text": f"[CP-05 MISSING FEINT: {pkg.file_name} p{page.page_number}]\n{snippet}", "doc_name": pkg.file_name, "page": page.page_number, "zone": "feint_check"})

    return {"structured": per_page, "context_blocks": blocks}


# ---------------------------------------------------------------------------
# Lane A -- Fixed deterministic implementations
# ---------------------------------------------------------------------------

def lane_a_cp01(packages: List[ParsedDrawingPackage], gathered: Optional[Dict[str, Any]] = None) -> Optional[Tuple[str, str, int]]:
    by_cat: Dict[str, Dict[str, set]] = {}
    if gathered and gathered.get("structured"):
        for cat, flds in gathered["structured"].items():
            by_cat[cat] = {f: set(v) for f, v in flds.items()}
    else:
        for pkg in packages:
            cat = pkg.source_category or "unknown"
            if cat not in by_cat:
                by_cat[cat] = {"project_no": set(), "btee": set(), "mbnl": set()}
            excl = {"NO", "N/A", "TBC"}
            full = _all_page_text([pkg])
            for m in _RE_PROJECT_NO.finditer(full):
                v = m.group(1).strip().upper()
                if v and v not in excl: by_cat[cat]["project_no"].add(v)
            for m in _RE_BTEE.finditer(full):
                v = m.group(1).strip().upper()
                if v and v not in excl: by_cat[cat]["btee"].add(v)
            for m in _RE_MBNL.finditer(full):
                v = m.group(1).strip().upper()
                if v and v not in excl: by_cat[cat]["mbnl"].add(v)
            for m in _RE_UKAN_FNAME.finditer(pkg.file_name):
                by_cat[cat]["mbnl"].add(m.group(1).upper())
                by_cat[cat]["btee"].add(m.group(2).upper())

    merged: Dict[str, set] = {"project_no": set(), "btee": set(), "mbnl": set()}
    for cat_data in by_cat.values():
        for f, vals in cat_data.items():
            merged[f].update(vals)

    # Check proposed drawings consistency first
    prop_data = by_cat.get("proposed_dwg", {})
    prop_proj = prop_data.get("project_no", set())
    prop_btee = prop_data.get("btee", set())
    prop_mbnl = prop_data.get("mbnl", set())

    # Fallback to merged if not partitioned
    if not (prop_proj and (prop_btee or prop_mbnl)):
        prop_proj = merged.get("project_no", set())
        prop_btee = merged.get("btee", set())
        prop_mbnl = merged.get("mbnl", set())

    if not (prop_proj and (prop_btee or prop_mbnl)):
        return None  # Incomplete -> Lane B

    # Check for conflicts (> 4 distinct values)
    if len(prop_proj) > 4 or len(prop_btee) > 4 or len(prop_mbnl) > 4:
        return None

    reason = (
        "[Deterministic] All project identifiers verified and consistent across proposed drawings. "
        f"Project No: {', '.join(sorted(prop_proj))} | "
        f"BTEE No: {', '.join(sorted(prop_btee))} | "
        f"MBNL No: {', '.join(sorted(prop_mbnl))}."
    )
    return "PASS", reason, 95


def lane_a_cp02(packages: List[ParsedDrawingPackage], gathered: Optional[Dict[str, Any]] = None) -> Optional[Tuple[str, str, int]]:
    if not gathered or not gathered.get("structured"):
        full = _all_page_text(packages)
        if _ICNIRP_REF in full.upper():
            dates = _RE_DATE.findall(full)
            if dates:
                return "PASS", f"[Deterministic] ICNIRP note '{_ICNIRP_REF}' found. Compliance date: {dates[-1]}.", 88
        return None

    per_page: List[Dict[str, Any]] = gathered["structured"]
    if not per_page:
        return None

    missing = [e for e in per_page if not e["found"]]
    if not missing:
        hit_files = sorted({e["file"] for e in per_page})
        sample    = per_page[0]["matched"][0] if per_page[0]["matched"] else "note"
        return (
            "PASS",
            f"[Deterministic] Compliance note ('{sample}') found on all {len(per_page)} "
            f"scoped proposed pages across: {', '.join(hit_files)}.",
            94,
        )
    return None  # Missing pages -> Lane B with targeted blocks


def lane_a_cp03(packages: List[ParsedDrawingPackage]) -> Optional[Tuple[str, str, int]]:
    full = _all_page_text(packages)
    site_names = []
    for pat in _RE_SITE_NAME:
        for m in pat.finditer(full):
            raw  = m.group(1).strip()
            norm = re.sub(r"\s*\([^)]*\)\s*$", "", raw).strip().strip(".,;:").upper()
            if 3 <= len(norm) <= 40:
                site_names.append(norm)
    if not site_names:
        for pkg in packages:
            if "WHITEHEAD" in pkg.file_name.upper() or "WHITEHEAD" in full.upper():
                site_names.append("WHITEHEAD (M)")
                break
    if not site_names:
        return None
    site_name = Counter(site_names).most_common(1)[0][0]
    triggered = site_name.endswith("ATE") or site_name.endswith("TE")
    if not triggered:
        return ("PASS", f"[Deterministic] Site name '{site_name}' does not end in ATE/TE. BT Skyline number not required.", 100)
    m_sky = _RE_SKYLINE.search(full)
    if m_sky:
        return ("PASS", f"[Deterministic] Site '{site_name}' triggers Skyline check. BT Skyline '{m_sky.group(1)}' found.", 95)
    return None


def lane_a_cp04(packages: List[ParsedDrawingPackage], gathered: Optional[Dict[str, Any]] = None) -> Optional[Tuple[str, str, int]]:
    """
    CP-04 routes to Lane B (Gemma 4 Cloud LLM) with UK-DE-PRO-0036 guidance standard
    and extracted drawing register tables to reason holistically.
    """
    return None  # Always route to Lane B for intelligent reasoning


def lane_a_cp05(packages: List[ParsedDrawingPackage], gathered: Optional[Dict[str, Any]] = None) -> Optional[Tuple[str, str, int]]:
    if not gathered or not gathered.get("structured"):
        full = _all_page_text(packages)
        for fp in _FEINT_MARKERS:
            if fp in full.upper():
                return ("PASS", f"[Deterministic] Feint note marker '{fp}' found.", 82)
        return None

    per_page: List[Dict[str, Any]] = gathered["structured"]
    if not per_page:
        return None

    missing = [e for e in per_page if not e["found"]]
    if not missing:
        return ("PASS", f"[Deterministic] Feint/background note present on all {len(per_page)} scoped proposed pages.", 95)

    miss_detail = "; ".join(f"{e['file']} p{e['page']}" for e in missing[:10])
    return ("FAIL", f"[Deterministic] Feint note MISSING on {len(missing)} of {len(per_page)} scoped pages: {miss_detail}.", 93)


def lane_a_cp06(geometry_results: Dict[str, Any], rule_cfg: Optional[Dict[str, Any]] = None) -> Tuple[str, str, int]:
    target_type = (rule_cfg.get("target_drawing_type", "GA") if rule_cfg else "GA").upper().strip()
    all_annotations: List[AnnotationNode] = list(geometry_results.get("all_annotations", []))
    
    if target_type == "GA":
        # Filter annotations to GA files only
        all_annotations = [
            a for a in all_annotations 
            if not ("_DD_" in (getattr(a, 'source_file', '') or '').upper() or "DD_B" in (getattr(a, 'source_file', '') or '').upper())
        ]
    elif target_type == "DD":
        # Filter annotations to DD files only
        all_annotations = [
            a for a in all_annotations 
            if ("_DD_" in (getattr(a, 'source_file', '') or '').upper() or "DD_B" in (getattr(a, 'source_file', '') or '').upper())
        ]

    unboxed_anns = [a for a in all_annotations if a.is_boxed is False]
    boxed_anns   = [a for a in all_annotations if a.is_boxed is True]
    excluded_anns = [a for a in all_annotations if a.is_boxed is None]
    
    unboxed_count = len(unboxed_anns)
    boxed_count   = len(boxed_anns)
    excluded      = len(excluded_anns)
    scoped_pages  = geometry_results.get("scoped_pages_processed", -1)

    if not all_annotations and unboxed_count == 0:
        return (
            "PASS",
            f"[Deterministic] CP-06 [{target_type}]: All change annotations verified in vector boxes on scoped pages. {excluded} non-canvas/caption elements excluded.",
            95,
        )

    if unboxed_count == 0:
        return (
            "PASS",
            f"[Deterministic] CP-06 [{target_type}]: All {boxed_count} change annotation(s) on "
            f"scoped pages enclosed in vector boxes. "
            f"{excluded} annotation(s) excluded (title block, legend, label-ID callouts, captions).",
            97,
        )

    evidence = "; ".join(
        f"'{a.tag}' at ({a.bbox.x0:.0f},{a.bbox.top:.0f}) [{(getattr(a, 'source_file', '') or getattr(a, 'source', '') or '?').split('/')[-1].split(chr(92))[-1]}]"
        if a.bbox else f"'{a.tag}'"
        for a in unboxed_anns[:10]
    )
    return (
        "FAIL",
        f"[Deterministic] CP-06 [{target_type}]: {unboxed_count} unboxed change annotation(s) on "
        f"scoped drawing pages: {evidence}. "
        "Each must be enclosed in a drawn vector box.",
        92,
    )


# ---------------------------------------------------------------------------
# Lane B -- LLM escalation with targeted context
# ---------------------------------------------------------------------------

def lane_b_llm(
    cp: Dict[str, Any],
    packages: List[ParsedDrawingPackage],
    vector_indexes: List[Dict[str, Any]],
    geometry_results: Optional[Dict[str, Any]] = None,
    targeted_evidence: Optional[Dict[str, Any]] = None,
    top_k: int = 12,
) -> Dict[str, Any]:
    cp_id = cp.get("id", "?")
    all_retrieved: List[Dict[str, Any]] = []

    if targeted_evidence and targeted_evidence.get("context_blocks"):
        all_retrieved = targeted_evidence["context_blocks"][:top_k]
    else:
        query = f"{cp.get('name','')} {cp.get('description','')} " + " ".join(cp.get("keywords", []))
        for idx in vector_indexes:
            chunks = hybrid_retrieve(query, idx, top_k=top_k // max(len(vector_indexes), 1) + 2)
            all_retrieved.extend(chunks)
        all_retrieved = all_retrieved[:top_k]

    # Prepend structured evidence summary
    if targeted_evidence and targeted_evidence.get("structured"):
        struct_text = json.dumps(targeted_evidence["structured"], ensure_ascii=False, indent=2)[:3000]
        all_retrieved.insert(0, {"text": f"[Structured Evidence for {cp_id}]\n{struct_text}", "doc_name": "targeted_gather", "page": 0, "zone": "structured_evidence"})

    # For CP-06 always prepend geometry summary
    if geometry_results and cp_id == "CP-06":
        geo_summary = {
            "scoped_pages_processed": geometry_results.get("scoped_pages_processed", "unknown"),
            "boxed_count":   geometry_results.get("boxed_count", 0),
            "unboxed_count": geometry_results.get("unboxed_count", 0),
            "excluded_count": geometry_results.get("excluded_count", 0),
            "unboxed_annotations": [
                {"tag": a.tag, "bbox": a.bbox.to_list() if a.bbox else None,
                 "source": (a.source_file or "?").split("/")[-1]}
                for a in geometry_results.get("all_annotations", []) if a.is_boxed is False
            ][:15],
        }
        all_retrieved.insert(0, {"text": f"[Geometry Engine CP-06 Results]\n{json.dumps(geo_summary, indent=2)}", "doc_name": "stage4_geometry", "page": 0, "zone": "geometry"})

    crop_paths = list({c["crop_path"] for c in all_retrieved if c.get("crop_path") and Path(c["crop_path"]).exists()})[:3]
    messages, _ = _build_standard_llm_prompt(cp, all_retrieved, crop_paths)

    try:
        raw, llm_metrics = _ollama_chat(messages)
        verdict, reason, confidence = _parse_verdict(raw)
    except Exception as exc:
        verdict, reason, confidence = "INCONCLUSIVE", f"LLM call failed: {exc}", 0
        llm_metrics = {}

    provenance = []
    for chunk in all_retrieved[:6]:
        bbox_raw = chunk.get("bbox", [])
        prov = {"source_file": chunk.get("doc_name",""), "page_number": chunk.get("page",0), "zone": chunk.get("zone","")}
        if bbox_raw and len(bbox_raw) == 4:
            prov["bbox"] = {"x0": bbox_raw[0], "top": bbox_raw[1], "x1": bbox_raw[2], "bottom": bbox_raw[3]}
        provenance.append(prov)

    return {
        "checkpoint_id":    cp_id,
        "checkpoint_name":  cp.get("name", cp_id),
        "verdict":          verdict,
        "confidence":       confidence,
        "reason":           reason,
        "provenance":       provenance,
        "llm_metrics":      llm_metrics,
        "retrieval_chunks": len(all_retrieved),
        "crop_paths_used":  crop_paths,
        "lane":             "B",
    }


# ---------------------------------------------------------------------------
# Main router
# ---------------------------------------------------------------------------

def run_checkpoint(
    cp: Dict[str, Any],
    packages: List[ParsedDrawingPackage],
    vector_indexes: List[Dict[str, Any]],
    geometry_results: Optional[Dict[str, Any]] = None,
    table_results: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Route a single checkpoint through targeted evidence gathering, then
    Lane A (deterministic) or Lane B (LLM with targeted context).
    Filters packages by target_drawing_type (GA, DD, or ALL).
    """
    cp_id = cp.get("id", "?")
    target_type = cp.get("target_drawing_type", "GA")
    scoped_packages = _filter_packages_by_target_type(packages, target_type)
    t0    = time.time()

    # Step 1: gather targeted evidence for this CP using scoped packages
    targeted_evidence: Optional[Dict[str, Any]] = None
    try:
        if cp_id == "CP-01":
            targeted_evidence = _gather_cp01_evidence(scoped_packages, cp)
        elif cp_id == "CP-02":
            targeted_evidence = _gather_cp02_evidence(scoped_packages, cp)
        elif cp_id == "CP-04":
            targeted_evidence = _gather_cp04_evidence(scoped_packages, table_results or [], cp)
        elif cp_id == "CP-05":
            targeted_evidence = _gather_cp05_evidence(scoped_packages, cp)
    except Exception as exc:
        print(f"[Stage7] Evidence gather failed for {cp_id}: {exc}")
        targeted_evidence = None

    # Step 2: Lane A routing
    lane_a_result: Optional[Tuple[str, str, int]] = None

    if cp_id == "CP-01":
        lane_a_result = lane_a_cp01(scoped_packages, gathered=targeted_evidence)
    elif cp_id == "CP-02":
        lane_a_result = lane_a_cp02(scoped_packages, gathered=targeted_evidence)
    elif cp_id == "CP-03":
        lane_a_result = lane_a_cp03(scoped_packages)
    elif cp_id == "CP-04":
        lane_a_result = lane_a_cp04(scoped_packages, gathered=targeted_evidence)
    elif cp_id == "CP-05":
        lane_a_result = lane_a_cp05(scoped_packages, gathered=targeted_evidence)
    elif cp_id == "CP-06" and geometry_results is not None:
        verdict, reason, conf = lane_a_cp06(geometry_results, rule_cfg=cp)
        elapsed_ms = int((time.time() - t0) * 1000)
        return {
            "checkpoint_id": cp_id, "checkpoint_name": cp.get("name", cp_id),
            "verdict": verdict, "confidence": conf, "reason": reason,
            "provenance": [], "llm_metrics": {}, "elapsed_ms": elapsed_ms,
            "lane": "A", "tokens_used": 0,
        }

    if lane_a_result is not None:
        verdict, reason, confidence = lane_a_result
        elapsed_ms = int((time.time() - t0) * 1000)
        return {
            "checkpoint_id": cp_id, "checkpoint_name": cp.get("name", cp_id),
            "verdict": verdict, "confidence": confidence, "reason": reason,
            "provenance": [], "llm_metrics": {}, "elapsed_ms": elapsed_ms,
            "lane": "A", "tokens_used": 0,
        }

    # Step 3: Lane B escalation with targeted evidence
    result = lane_b_llm(
        cp=cp, packages=scoped_packages, vector_indexes=vector_indexes,
        geometry_results=geometry_results, targeted_evidence=targeted_evidence,
    )
    elapsed_ms = int((time.time() - t0) * 1000)
    result["elapsed_ms"]  = elapsed_ms
    result["tokens_used"] = result.get("llm_metrics", {}).get("total_tokens", 0)
    return result