"""
report_generator.py — Output Artifact Generator
================================================
Generates four output artifacts per evaluation run:

  final_report.json   : Machine-readable, full provenance, all checkpoint results
  token_log.json      : Per-checkpoint token counts, latency, model, pipeline stage
  verdict_report.pdf  : Human-readable audit report (ReportLab)
  token_log.pdf       : Performance telemetry PDF (ReportLab)
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List

# ── ReportLab (graceful fallback if not installed) ────────────────────────────
try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table as RLTable,
        TableStyle, HRFlowable, PageBreak,
    )
    _REPORTLAB_OK = True
except ImportError:
    _REPORTLAB_OK = False
    print("[ReportGen] reportlab not installed — PDF generation disabled.")


# ─────────────────────────────────────────────────────────────────────────────
# Verdict colour map
# ─────────────────────────────────────────────────────────────────────────────

_VERDICT_COLOR = {
    "PASS":         "#22c55e",
    "FAIL":         "#ef4444",
    "INCONCLUSIVE": "#f59e0b",
    "UNKNOWN":      "#6b7280",
}


# ─────────────────────────────────────────────────────────────────────────────
# JSON outputs
# ─────────────────────────────────────────────────────────────────────────────

def build_final_report(
    project_id: str,
    run_id: str,
    checkpoint_results: List[Dict[str, Any]],
    run_metadata: Dict[str, Any],
) -> Dict[str, Any]:
    """Assemble the final_report.json dict."""
    pass_count = sum(1 for r in checkpoint_results if r.get("verdict") == "PASS")
    fail_count = sum(1 for r in checkpoint_results if r.get("verdict") == "FAIL")
    inconcl    = sum(1 for r in checkpoint_results if r.get("verdict") == "INCONCLUSIVE")
    total      = len(checkpoint_results)

    overall = "FAIL" if fail_count > 0 else ("INCONCLUSIVE" if inconcl > 0 else "PASS")
    score   = round(100 * pass_count / total, 1) if total else 0

    return {
        "id":            run_id,
        "project_id":    project_id,
        "timestamp":     time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "verdict":       overall,
        "score":         score,
        "model":         run_metadata.get("model", "gemma4:cloud"),
        "pipeline":      "neuro_symbolic_langgraph",
        "eval_mode":     "neuro_symbolic",
        "stats": {
            "total_checkpoints":    total,
            "pass":                 pass_count,
            "fail":                 fail_count,
            "inconclusive":         inconcl,
            "total_tokens":         run_metadata.get("total_tokens", 0),
            "total_latency_ms":     run_metadata.get("total_latency_ms", 0),
            "files_processed":      run_metadata.get("files_processed", 0),
            "pages_processed":      run_metadata.get("pages_processed", 0),
        },
        "context": run_metadata,
        "checkpoint_results": checkpoint_results,
    }


def build_token_log(
    checkpoint_results: List[Dict[str, Any]],
    run_metadata: Dict[str, Any],
) -> Dict[str, Any]:
    """Assemble token_log.json dict."""
    entries = []
    for r in checkpoint_results:
        m = r.get("llm_metrics", {})
        entries.append({
            "checkpoint_id":   r.get("checkpoint_id"),
            "checkpoint_name": r.get("checkpoint_name"),
            "verdict":         r.get("verdict"),
            "lane":            r.get("lane", "?"),
            "input_tokens":    m.get("input_tokens", 0),
            "output_tokens":   m.get("output_tokens", 0),
            "total_tokens":    m.get("total_tokens", 0),
            "latency_ms":      r.get("elapsed_ms", 0),
            "model":           m.get("model", ""),
            "retrieval_chunks": r.get("retrieval_chunks", 0),
        })

    return {
        "pipeline":           "neuro_symbolic_langgraph",
        "timestamp":          time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_tokens":       sum(e["total_tokens"] for e in entries),
        "total_latency_ms":   sum(e["latency_ms"] for e in entries),
        "model":              run_metadata.get("model", "gemma4:cloud"),
        "checkpoint_entries": entries,
    }


# ─────────────────────────────────────────────────────────────────────────────
# PDF generation helpers
# ─────────────────────────────────────────────────────────────────────────────

def _rl_color(hex_str: str):
    """Convert hex colour string to ReportLab Color."""
    if not _REPORTLAB_OK:
        return None
    hex_str = hex_str.lstrip("#")
    r = int(hex_str[0:2], 16) / 255
    g = int(hex_str[2:4], 16) / 255
    b = int(hex_str[4:6], 16) / 255
    return colors.Color(r, g, b)


def generate_verdict_pdf(
    final_report: Dict[str, Any],
    out_path: str,
):
    """Generate verdict_report.pdf from the final report dict."""
    if not _REPORTLAB_OK:
        print(f"[ReportGen] Skipping verdict PDF (reportlab not installed): {out_path}")
        return

    doc   = SimpleDocTemplate(str(out_path), pagesize=A4,
                               leftMargin=2*cm, rightMargin=2*cm,
                               topMargin=2*cm, bottomMargin=2*cm)
    ss    = getSampleStyleSheet()
    story = []

    # ── Header ────────────────────────────────────────────────────────────────
    title_style = ParagraphStyle("Title2", parent=ss["Title"], fontSize=18, spaceAfter=6)
    sub_style   = ParagraphStyle("Sub",    parent=ss["Normal"], fontSize=9,
                                  textColor=colors.gray, spaceAfter=12)
    story.append(Paragraph("Strelza Compliance Verdict Report", title_style))
    story.append(Paragraph(
        f"Run ID: {final_report.get('id')} | "
        f"Generated: {final_report.get('timestamp')} | "
        f"Pipeline: {final_report.get('pipeline')}",
        sub_style,
    ))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.lightgrey))
    story.append(Spacer(1, 0.3*cm))

    # ── Summary box ───────────────────────────────────────────────────────────
    overall  = final_report.get("verdict", "UNKNOWN")
    score    = final_report.get("score", 0)
    stats    = final_report.get("stats", {})
    ov_color = _rl_color(_VERDICT_COLOR.get(overall, "#6b7280"))

    summary_data = [
        ["Overall Verdict", "Score", "PASS", "FAIL", "INCONCLUSIVE", "Total Tokens"],
        [
            overall,
            f"{score}%",
            str(stats.get("pass", 0)),
            str(stats.get("fail", 0)),
            str(stats.get("inconclusive", 0)),
            str(stats.get("total_tokens", 0)),
        ],
    ]
    col_w = [3.5*cm, 2*cm, 2*cm, 2*cm, 3*cm, 3*cm]
    tbl = RLTable(summary_data, colWidths=col_w)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
        ("TEXTCOLOR",  (0, 0), (-1, 0), colors.white),
        ("FONTSIZE",   (0, 0), (-1, 0), 8),
        ("FONTNAME",   (0, 0), (-1, 0), "Helvetica-Bold"),
        ("BACKGROUND", (0, 1), (0, 1), ov_color),
        ("TEXTCOLOR",  (0, 1), (0, 1), colors.white),
        ("FONTNAME",   (0, 1), (0, 1), "Helvetica-Bold"),
        ("FONTSIZE",   (0, 1), (-1, 1), 9),
        ("ALIGN",      (0, 0), (-1, -1), "CENTER"),
        ("GRID",       (0, 0), (-1, -1), 0.5, colors.lightgrey),
        ("VALIGN",     (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(tbl)
    story.append(Spacer(1, 0.5*cm))

    # ── Per-checkpoint results ────────────────────────────────────────────────
    story.append(Paragraph("Checkpoint Results", ss["Heading2"]))
    story.append(Spacer(1, 0.2*cm))

    h_style = ParagraphStyle("CH", parent=ss["Normal"], fontSize=8, leading=10)
    r_style = ParagraphStyle("CR", parent=ss["Normal"], fontSize=7, leading=9,
                              textColor=colors.HexColor("#374151"))

    for cp_result in final_report.get("checkpoint_results", []):
        cp_id      = cp_result.get("checkpoint_id", "?")
        cp_name    = cp_result.get("checkpoint_name", "")
        verdict    = cp_result.get("verdict", "UNKNOWN")
        confidence = cp_result.get("confidence", 0)
        reason     = cp_result.get("reason", "")[:600]
        lane       = cp_result.get("lane", "?")
        tokens     = cp_result.get("tokens_used", 0)
        elapsed    = cp_result.get("elapsed_ms", 0)

        vcolor = _rl_color(_VERDICT_COLOR.get(verdict, "#6b7280"))

        cp_data = [
            [
                Paragraph(f"<b>{cp_id}</b> — {cp_name}", h_style),
                Paragraph(f"<b>{verdict}</b>", h_style),
                Paragraph(f"Confidence: {confidence}%", h_style),
                Paragraph(f"Lane {lane} | {tokens} tok | {elapsed}ms", h_style),
            ],
            [
                Paragraph(reason, r_style),
                "", "", "",
            ],
        ]
        cp_tbl = RLTable(cp_data, colWidths=[8.5*cm, 2.5*cm, 2.5*cm, 3*cm])
        cp_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
            ("BACKGROUND", (1, 0), (1, 0), vcolor),
            ("TEXTCOLOR",  (1, 0), (1, 0), colors.white),
            ("FONTNAME",   (1, 0), (1, 0), "Helvetica-Bold"),
            ("SPAN",       (0, 1), (-1, 1)),
            ("BACKGROUND", (0, 1), (-1, 1), colors.white),
            ("GRID",       (0, 0), (-1, -1), 0.3, colors.lightgrey),
            ("VALIGN",     (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(cp_tbl)
        story.append(Spacer(1, 0.15*cm))

    # ── Provenance appendix ───────────────────────────────────────────────────
    story.append(PageBreak())
    story.append(Paragraph("Evidence Provenance", ss["Heading2"]))
    story.append(Spacer(1, 0.2*cm))

    prov_style = ParagraphStyle("P", parent=ss["Normal"], fontSize=7, leading=9)
    for cp_result in final_report.get("checkpoint_results", []):
        cp_id = cp_result.get("checkpoint_id", "?")
        provs = cp_result.get("provenance", [])
        if not provs:
            continue
        story.append(Paragraph(f"<b>{cp_id}</b>", ss["Heading3"]))
        for prov in provs:
            src  = prov.get("source_file", "")
            page = prov.get("page_number", 0)
            zone = prov.get("zone", "")
            bbox = prov.get("bbox")
            bbox_str = ""
            if bbox:
                bbox_str = f" BBox: ({bbox.get('x0',0):.0f},{bbox.get('top',0):.0f},{bbox.get('x1',0):.0f},{bbox.get('bottom',0):.0f})"
            story.append(Paragraph(
                f"• {src} | Page {page} | Zone: {zone}{bbox_str}", prov_style
            ))
        story.append(Spacer(1, 0.1*cm))

    doc.build(story)
    print(f"[ReportGen] Verdict PDF saved: {out_path}")


def generate_token_log_pdf(
    token_log: Dict[str, Any],
    out_path: str,
):
    """Generate token_log.pdf performance telemetry report."""
    if not _REPORTLAB_OK:
        print(f"[ReportGen] Skipping token log PDF (reportlab not installed): {out_path}")
        return

    doc   = SimpleDocTemplate(str(out_path), pagesize=A4,
                               leftMargin=2*cm, rightMargin=2*cm,
                               topMargin=2*cm, bottomMargin=2*cm)
    ss    = getSampleStyleSheet()
    story = []

    story.append(Paragraph("Strelza Token & Performance Log", ss["Title"]))
    story.append(Paragraph(
        f"Timestamp: {token_log.get('timestamp')} | "
        f"Model: {token_log.get('model')} | "
        f"Pipeline: {token_log.get('pipeline')}",
        ss["Normal"],
    ))
    story.append(Spacer(1, 0.3*cm))

    # Summary row
    story.append(Paragraph(
        f"<b>Total Tokens:</b> {token_log.get('total_tokens', 0)} | "
        f"<b>Total Latency:</b> {token_log.get('total_latency_ms', 0)} ms",
        ss["Normal"],
    ))
    story.append(Spacer(1, 0.4*cm))

    # Per-checkpoint table
    headers = ["CP ID", "Verdict", "Lane", "In Tokens", "Out Tokens", "Latency ms", "Chunks"]
    data = [headers]
    for e in token_log.get("checkpoint_entries", []):
        data.append([
            e.get("checkpoint_id", ""),
            e.get("verdict", ""),
            e.get("lane", ""),
            str(e.get("input_tokens", 0)),
            str(e.get("output_tokens", 0)),
            str(e.get("latency_ms", 0)),
            str(e.get("retrieval_chunks", 0)),
        ])

    col_w = [2*cm, 2.5*cm, 1.5*cm, 2.5*cm, 2.5*cm, 2.5*cm, 2*cm]
    tbl = RLTable(data, colWidths=col_w)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
        ("TEXTCOLOR",  (0, 0), (-1, 0), colors.white),
        ("FONTNAME",   (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE",   (0, 0), (-1, -1), 8),
        ("ALIGN",      (0, 0), (-1, -1), "CENTER"),
        ("GRID",       (0, 0), (-1, -1), 0.3, colors.lightgrey),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(tbl)
    doc.build(story)
    print(f"[ReportGen] Token log PDF saved: {out_path}")


# ─────────────────────────────────────────────────────────────────────────────
# Public entry point
# ─────────────────────────────────────────────────────────────────────────────

def save_all_artifacts(
    project_id: str,
    run_id: str,
    checkpoint_results: List[Dict[str, Any]],
    run_metadata: Dict[str, Any],
    out_dir: str,
) -> Dict[str, str]:
    """
    Build and persist all four output artifacts.
    Returns dict of { artifact_name: file_path }.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    final_report = build_final_report(project_id, run_id, checkpoint_results, run_metadata)
    token_log    = build_token_log(checkpoint_results, run_metadata)

    paths = {}

    # JSON
    fr_path = str(out / "final_report.json")
    (out / "final_report.json").write_text(
        json.dumps(final_report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    paths["final_report_json"] = fr_path

    tl_path = str(out / "token_log.json")
    (out / "token_log.json").write_text(
        json.dumps(token_log, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    paths["token_log_json"] = tl_path

    # PDFs
    vr_path = str(out / "verdict_report.pdf")
    generate_verdict_pdf(final_report, vr_path)
    paths["verdict_report_pdf"] = vr_path

    tl_pdf_path = str(out / "token_log.pdf")
    generate_token_log_pdf(token_log, tl_pdf_path)
    paths["token_log_pdf"] = tl_pdf_path

    return paths
