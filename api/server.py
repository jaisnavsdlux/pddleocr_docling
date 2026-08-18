"""
server.py — Strelza Neuro-Symbolic Evaluation Backend (Flask)
=============================================================
Lean orchestration server (~500 lines).

Architecture: 7-stage LangGraph Neuro-Symbolic pipeline
  Stage 1: Dual-stream ingestion (PyMuPDF + pdfplumber + ODAFileConverter + ezdxf)
  Stage 2: Spatial zone segmentation + PaddleOCR PP-OCRv4 (zero Tesseract)
  Stage 3: Docling TableFormer schedule grid reconstruction
  Stage 4: Deterministic vector boxing engine (pdfplumber geometry)
  Stage 5: 300 DPI multi-scale viewport crop extraction
  Stage 6: Pydantic DOM assembly + nomic-embed-text 768-D hybrid vector index
  Stage 7: Dual-lane QA router (deterministic fast-path + Gemma 4 Cloud LLM)

All API routes are 100% backward-compatible with the previous server.py
so the frontend (src/Workspace.tsx) requires no changes beyond the eval_mode label.
"""

from __future__ import annotations

import gc
import json
import os
import shutil
import threading
import time
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import requests
import yaml
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_file
from flask_cors import CORS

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

from langgraph_pipeline import run_pipeline

# ─────────────────────────────────────────────────────────────────────────────
# Config
# ─────────────────────────────────────────────────────────────────────────────

BASE_DIR     = Path(__file__).parent.resolve()
PROJECTS_DIR = BASE_DIR / "projects"
INPUT_DIR    = BASE_DIR.parent / "INPUT"
RULES_PDF    = BASE_DIR.parent / "rules" / "rule_pdf"
RULES_DWG    = BASE_DIR.parent / "rules" / "rule_dwg"

OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_MODEL   = "gemma4:cloud"
EMBED_MODEL     = os.environ.get("STRELZA_EMBED_MODEL", "nomic-embed-text")

ALLOWED_REFERENCES = {".pdf", ".docx", ".yaml", ".yml"}
ALLOWED_IMAGES     = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tiff", ".webp"}
ALLOWED_CAD        = {".dwg", ".dxf"}

FILE_CATEGORIES = ("proposed_dwg", "existing_plans", "references")

app = Flask(__name__)
CORS(app)


# ─────────────────────────────────────────────────────────────────────────────
# DB helpers (JSON flat-file)
# ─────────────────────────────────────────────────────────────────────────────

DB_FILE = BASE_DIR / "strelza_db.json"


def init_db():
    if not DB_FILE.exists():
        DB_FILE.write_text(json.dumps({
            "users": [{
                "id": "u-admin", "email": "admin@gmail.com",
                "password_hash": "admin@1234", "role": "Super Admin",
            }],
            "project_assignments": [],
            "audit_logs":          [],
            "telemetry_runs":      [],
        }, indent=2), encoding="utf-8")


init_db()


def load_db() -> dict:
    try:
        return json.loads(DB_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"users": [], "project_assignments": [], "audit_logs": [], "telemetry_runs": []}


def save_db(data: dict):
    DB_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def add_audit_log(user_id: str, role: str, project_id: str, action: str, target: str):
    db = load_db()
    db.setdefault("audit_logs", []).append({
        "id":         f"AUD-{int(time.time()*1000)}",
        "timestamp":  time.strftime("%Y-%m-%d %H:%M:%S"),
        "user_id":    user_id, "role": role,
        "project_id": project_id, "action": action, "target": target,
    })
    save_db(db)


def get_current_user():
    uid = request.headers.get("X-User-Id", "").strip()
    if not uid:
        return None
    db = load_db()
    return next((u for u in db["users"] if u["id"] == uid), None)


# ─────────────────────────────────────────────────────────────────────────────
# Project / file helpers
# ─────────────────────────────────────────────────────────────────────────────

def project_dir(pid: str) -> Path:
    return PROJECTS_DIR / pid


def category_dir(pid: str, cat: str) -> Path:
    return project_dir(pid) / cat


def ensure_project(pid: str):
    for cat in FILE_CATEGORIES:
        (project_dir(pid) / cat).mkdir(parents=True, exist_ok=True)
    (project_dir(pid) / "crops").mkdir(parents=True, exist_ok=True)
    (project_dir(pid) / "dom").mkdir(parents=True, exist_ok=True)
    (project_dir(pid) / "reports").mkdir(parents=True, exist_ok=True)


def load_project_meta(pid: str) -> dict:
    p = project_dir(pid) / "meta.json"
    if p.exists():
        meta = json.loads(p.read_text(encoding="utf-8"))
        for cat in FILE_CATEGORIES:
            meta.setdefault("files", {}).setdefault(cat, [])
        return meta
    return {"id": pid, "files": {cat: [] for cat in FILE_CATEGORIES}, "folders": {}}


def save_project_meta(pid: str, meta: dict):
    (project_dir(pid) / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def file_type_badge(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return {
        ".dwg": "DWG", ".dxf": "DXF", ".pdf": "PDF",
        ".docx": "DOCX", ".yaml": "YAML", ".yml": "YAML",
    }.get(ext, ext.upper().lstrip("."))


def _resolve_folder_category(rel_parts: tuple) -> str | None:
    parts_lc = [p.lower() for p in rel_parts]

    def _m(idx, frag): return idx < len(parts_lc) and frag in parts_lc[idx]

    if _m(0, "design") and _m(0, "output"):
        if _m(1, "ga") or _m(1, "dd"):
            return "proposed_dwg"
    if _m(0, "input"):
        if _m(1, "existing") or _m(1, "cad"):
            return "existing_plans"
        if _m(1, "msv") or _m(1, "survey"):
            if _m(2, "photo") or _m(2, "dimension"):
                return "site_photos"
            return "msv_root"
        if _m(1, "document"):
            return "references"
    return None


def sync_input_projects():
    if not INPUT_DIR.exists():
        print(f"[Sync] INPUT_DIR not found: {INPUT_DIR}")
        return

    valid_pids = {f.name for f in INPUT_DIR.iterdir() if f.is_dir()}
    if PROJECTS_DIR.exists():
        for pf in PROJECTS_DIR.iterdir():
            if pf.is_dir() and pf.name not in valid_pids:
                try:
                    shutil.rmtree(pf)
                except Exception:
                    pass

    for folder in INPUT_DIR.iterdir():
        if not folder.is_dir():
            continue
        pid = folder.name
        ensure_project(pid)
        meta = load_project_meta(pid)
        meta.setdefault("name", pid)
        meta.setdefault("created", time.strftime("%Y-%m-%d %H:%M:%S"))

        existing_paths = {
            f["serverPath"]
            for cat in FILE_CATEGORIES
            for f in meta["files"].get(cat, [])
        }

        for file_path in folder.rglob("*"):
            if not file_path.is_file():
                continue
            if "photo" in file_path.name.lower():
                continue
            ext = file_path.suffix.lower()
            try:
                rel = file_path.relative_to(folder)
            except ValueError:
                continue
            rel_parts = rel.parts[:-1]
            raw_cat = _resolve_folder_category(rel_parts)
            if raw_cat is None:
                continue

            # Determine category + allowed extension
            if raw_cat == "proposed_dwg":
                if ext in ALLOWED_REFERENCES | ALLOWED_CAD:
                    cat = "proposed_dwg"
                else:
                    continue
            elif raw_cat == "msv_root":
                cat = "references" if ext in ALLOWED_REFERENCES else None
                if cat is None:
                    continue
            elif raw_cat in ("existing_plans", "references"):
                if ext not in ALLOWED_REFERENCES | ALLOWED_CAD:
                    continue
                cat = raw_cat
            else:
                continue

            target = category_dir(pid, cat) / file_path.name
            if not target.exists() or target.stat().st_mtime < file_path.stat().st_mtime:
                try:
                    shutil.copy2(file_path, target)
                except Exception:
                    continue

            sp = str(target.resolve())
            if sp not in existing_paths:
                meta["files"][cat].append({
                    "id": f"F-{uuid.uuid4().hex[:8]}",
                    "name": file_path.name,
                    "type": file_type_badge(file_path.name),
                    "size": target.stat().st_size,
                    "serverPath": sp,
                    "category": cat,
                })
                existing_paths.add(sp)
                print(f"[Sync] {pid} | {cat:15s} | {file_path.name}")

        meta["modified"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save_project_meta(pid, meta)


# ─────────────────────────────────────────────────────────────────────────────
# Rules loader
# ─────────────────────────────────────────────────────────────────────────────

def load_rules_from_dir(rules_dir: Path) -> list[dict]:
    rules = []
    if not rules_dir.exists():
        return rules
    for f in sorted(rules_dir.glob("*.json")):
        try:
            rules.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception as exc:
            print(f"[Rules] Failed to load {f.name}: {exc}")
    return rules


# ─────────────────────────────────────────────────────────────────────────────
# Progress file helpers
# ─────────────────────────────────────────────────────────────────────────────

def _progress_path(pid: str, run_id: str) -> Path:
    return project_dir(pid) / "reports" / run_id / "_progress.json"


def _write_progress(pid: str, run_id: str, data: dict):
    p = _progress_path(pid, run_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if p.exists():
        try:
            existing = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    existing.update(data)
    p.write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")


# ─────────────────────────────────────────────────────────────────────────────
# Background evaluation thread
# ─────────────────────────────────────────────────────────────────────────────

def run_evaluation_in_background(
    pid: str,
    run_id: str,
    rule_ids: list[str],
    user_id: str,
    user_role: str,
):
    """
    Called in a background daemon thread.
    Loads all project files + selected checkpoint rules, then invokes
    the 7-stage LangGraph pipeline.
    """
    progress_path = str(_progress_path(pid, run_id))

    try:
        meta = load_project_meta(pid)
        all_files = [
            f for cat in FILE_CATEGORIES
            for f in meta["files"].get(cat, [])
        ]

        # Scope strictly to proposed and existing drawing CAD/PDF files (exclude references and site photos)
        scoped_files = [
            f for f in all_files
            if f.get("category") in ("proposed_dwg", "existing_plans", "proposed", "existing")
            and Path(f.get("serverPath", "")).suffix.lower() in (".pdf", ".dwg", ".dxf")
        ]

        # Load checkpoint rules
        all_rules = load_rules_from_dir(RULES_PDF) + load_rules_from_dir(RULES_DWG)
        if rule_ids:
            rules = [r for r in all_rules if r.get("id") in rule_ids]
        else:
            rules = all_rules

        _write_progress(pid, run_id, {
            "log_msg":  f"Running {len(rules)} checkpoint(s) on {len(scoped_files)} file(s).",
            "total":    len(rules),
            "completed": 0,
        })

        run_pipeline(
            project_id=pid,
            run_id=run_id,
            project_dir=str(project_dir(pid)),
            file_records=scoped_files,
            checkpoint_rules=rules,
            progress_path=progress_path,
            user_id=user_id,
        )

        # Log to DB telemetry
        db = load_db()
        report_path = project_dir(pid) / "reports" / run_id / "final_report.json"
        report = {}
        if report_path.exists():
            report = json.loads(report_path.read_text(encoding="utf-8"))
        db.setdefault("telemetry_runs", []).append({
            "run_id":      run_id,
            "project_id":  pid,
            "user_id":     user_id,
            "timestamp":   time.strftime("%Y-%m-%d %H:%M:%S"),
            "verdict":     report.get("verdict", "UNKNOWN"),
            "score":       report.get("score", 0),
            "total_tokens": report.get("stats", {}).get("total_tokens", 0),
            "pipeline":    "neuro_symbolic_langgraph",
        })
        save_db(db)
        add_audit_log(user_id, user_role, pid, "evaluation_complete", run_id)

    except Exception as exc:
        _write_progress(pid, run_id, {
            "status":  "error",
            "log_msg": f"Pipeline error: {exc}",
        })
        print(f"[Strelza] Evaluation error for {pid}/{run_id}: {exc}")


# ─────────────────────────────────────────────────────────────────────────────
# ── ROUTES ────────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

# ── Health ────────────────────────────────────────────────────────────────────

@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "model":  DEFAULT_MODEL,
        "active_architecture": "neuro_symbolic_langgraph",
        "pipeline": (
            "PDF→fitz+pdfplumber(vector)→PaddleOCR_PP-OCRv4(rotated)"
            "→DoclingTableFormer→pdfplumber_geometry→300dpi_crops"
            "→nomic_embed_text_768D→LangGraph→gemma4_cloud"
        ),
        "eval_modes": ["neuro_symbolic"],
        "default_eval_mode": "neuro_symbolic",
        "rules_pdf": len(load_rules_from_dir(RULES_PDF)),
        "rules_dwg": len(load_rules_from_dir(RULES_DWG)),
        "tesseract": "REMOVED",
        "layoutlmv3": "REMOVED",
    })


# ── Auth ──────────────────────────────────────────────────────────────────────

@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    body     = request.get_json(silent=True) or {}
    email    = body.get("email", "").strip()
    password = body.get("password", "").strip()
    if not email or not password:
        return jsonify({"error": "Email and password required"}), 400
    db   = load_db()
    user = next((u for u in db["users"] if u["email"].lower() == email.lower()), None)
    if not user:
        return jsonify({"error": "Account not found. Contact your administrator."}), 401
    if user["password_hash"] != password:
        return jsonify({"error": "Invalid password."}), 401
    add_audit_log(user["id"], user["role"], "", "login", f"Login: {email}")
    return jsonify({"id": user["id"], "email": user["email"], "role": user["role"]})


# ── Projects ──────────────────────────────────────────────────────────────────

@app.route("/api/projects", methods=["GET"])
def list_projects():
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    sync_input_projects()
    db = load_db()
    is_admin = user.get("role") == "Super Admin"
    assigned = {a["project_id"] for a in db.get("project_assignments", []) if a["user_id"] == user["id"]}

    projects = []
    if PROJECTS_DIR.exists():
        for pf in PROJECTS_DIR.iterdir():
            if not pf.is_dir():
                continue
            if not is_admin and pf.name not in assigned:
                continue
            meta = load_project_meta(pf.name)
            # List reports
            reports_dir = pf / "reports"
            reports = []
            if reports_dir.exists():
                for run_dir in sorted(reports_dir.iterdir()):
                    if not run_dir.is_dir() or run_dir.name.startswith("_"):
                        continue
                    rpt_path = run_dir / "final_report.json"
                    if rpt_path.exists():
                        try:
                            rpt = json.loads(rpt_path.read_text(encoding="utf-8"))
                            reports.append({
                                "run_id":    rpt.get("id", run_dir.name),
                                "timestamp": rpt.get("timestamp", ""),
                                "verdict":   rpt.get("verdict", "UNKNOWN"),
                                "score":     rpt.get("score", 0),
                                "stats":     rpt.get("stats", {}),
                                "pipeline":  rpt.get("pipeline", ""),
                                "has_verdict_pdf": (run_dir / "verdict_report.pdf").exists(),
                                "has_token_log_pdf": (run_dir / "token_log.pdf").exists(),
                            })
                        except Exception:
                            pass
            projects.append({**meta, "id": pf.name, "reports": reports})
    return jsonify({"projects": projects})


@app.route("/api/projects/<pid>", methods=["GET"])
def get_project(pid: str):
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    sync_input_projects()
    meta = load_project_meta(pid)
    return jsonify({**meta, "id": pid})


@app.route("/api/projects", methods=["POST"])
def create_project():
    user = get_current_user()
    if not user or user.get("role") not in ("Super Admin", "Admin"):
        return jsonify({"error": "Admin access required"}), 403
    body = request.get_json(silent=True) or {}
    name = body.get("name", "").strip()
    if not name:
        return jsonify({"error": "Project name required"}), 400
    pid = name
    ensure_project(pid)
    meta = {"id": pid, "name": name, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "modified": time.strftime("%Y-%m-%d %H:%M:%S"),
            "files": {cat: [] for cat in FILE_CATEGORIES}, "folders": {}}
    save_project_meta(pid, meta)
    add_audit_log(user["id"], user["role"], pid, "create_project", name)
    return jsonify({"ok": True, "project": meta})


@app.route("/api/projects/<pid>", methods=["DELETE"])
def delete_project(pid: str):
    user = get_current_user()
    if not user or user.get("role") != "Super Admin":
        return jsonify({"error": "Super Admin required"}), 403
    pd = project_dir(pid)
    if pd.exists():
        shutil.rmtree(pd, ignore_errors=True)
    add_audit_log(user["id"], user["role"], pid, "delete_project", pid)
    return jsonify({"ok": True})


@app.route("/api/projects/<pid>/rename", methods=["POST"])
def rename_project(pid: str):
    user = get_current_user()
    if not user or user.get("role") not in ("Super Admin", "Admin"):
        return jsonify({"error": "Admin access required"}), 403
    body = request.get_json(silent=True) or {}
    new_name = body.get("name", "").strip()
    if not new_name:
        return jsonify({"error": "New name required"}), 400
    meta = load_project_meta(pid)
    meta["name"] = new_name
    save_project_meta(pid, meta)
    return jsonify({"ok": True})


# ── File management ───────────────────────────────────────────────────────────

@app.route("/api/projects/<pid>/files", methods=["POST"])
def upload_file(pid: str):
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    cat = request.form.get("category", "proposed_dwg")
    if cat not in FILE_CATEGORIES:
        return jsonify({"error": f"Invalid category: {cat}"}), 400
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    f    = request.files["file"]
    ext  = Path(f.filename).suffix.lower()
    allowed = ALLOWED_REFERENCES | ALLOWED_CAD if cat != "site_photos" else ALLOWED_IMAGES
    if ext not in allowed:
        return jsonify({"error": f"File type {ext} not allowed for {cat}"}), 400

    ensure_project(pid)
    target = category_dir(pid, cat) / f.filename
    f.save(str(target))

    meta = load_project_meta(pid)
    fid  = f"F-{uuid.uuid4().hex[:8]}"
    meta["files"].setdefault(cat, []).append({
        "id": fid, "name": f.filename,
        "type": file_type_badge(f.filename),
        "size": target.stat().st_size,
        "serverPath": str(target.resolve()),
        "category": cat,
    })
    meta["modified"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save_project_meta(pid, meta)
    add_audit_log(user["id"], user["role"], pid, "upload_file", f.filename)
    return jsonify({"ok": True, "file_id": fid})


@app.route("/api/projects/<pid>/files/<fid>", methods=["DELETE"])
def delete_file(pid: str, fid: str):
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    meta = load_project_meta(pid)
    for cat in FILE_CATEGORIES:
        files = meta["files"].get(cat, [])
        match = next((f for f in files if f["id"] == fid), None)
        if match:
            meta["files"][cat] = [f for f in files if f["id"] != fid]
            try:
                Path(match["serverPath"]).unlink(missing_ok=True)
            except Exception:
                pass
            break
    save_project_meta(pid, meta)
    return jsonify({"ok": True})


# ── Rules ─────────────────────────────────────────────────────────────────────

@app.route("/api/rules", methods=["GET"])
def list_rules():
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    rules = load_rules_from_dir(RULES_PDF) + load_rules_from_dir(RULES_DWG)
    return jsonify({"rules": rules})


# ── Evaluation ────────────────────────────────────────────────────────────────

@app.route("/api/projects/<pid>/evaluate", methods=["POST"])
def evaluate(pid: str):
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401

    body      = request.get_json(silent=True) or {}
    rule_ids  = body.get("ruleIds", [])

    run_id = f"RPT-{int(time.time() * 1000)}"
    _write_progress(pid, run_id, {
        "status":    "starting",
        "run_id":    run_id,
        "eval_mode": "neuro_symbolic",
        "total":     len(rule_ids) or 6,
        "completed": 0,
        "current":   None,
        "logs":      [f"[{time.strftime('%H:%M:%S')}] Starting LangGraph neuro-symbolic evaluation..."],
    })

    t = threading.Thread(
        target=run_evaluation_in_background,
        args=(pid, run_id, rule_ids, user["id"], user.get("role", "Engineer")),
        daemon=True,
    )
    t.start()

    return jsonify({"ok": True, "run_id": run_id, "eval_mode": "neuro_symbolic"})


# ── Reports ───────────────────────────────────────────────────────────────────

@app.route("/api/projects/<pid>/reports/<run_id>/status", methods=["GET"])
def get_eval_status(pid: str, run_id: str):
    prog_path = _progress_path(pid, run_id)
    if not prog_path.exists():
        return jsonify({"status": "not_found"}), 404
    try:
        return jsonify(json.loads(prog_path.read_text(encoding="utf-8")))
    except Exception:
        return jsonify({"status": "error"}), 500


@app.route("/api/projects/<pid>/reports/<run_id>", methods=["GET"])
def get_report(pid: str, run_id: str):
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    report_path = project_dir(pid) / "reports" / run_id / "final_report.json"
    if not report_path.exists():
        return jsonify({"error": "Report not ready"}), 404
    return jsonify(json.loads(report_path.read_text(encoding="utf-8")))


@app.route("/api/projects/<pid>/reports", methods=["GET"])
def list_reports(pid: str):
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    reports_dir = project_dir(pid) / "reports"
    runs = []
    if reports_dir.exists():
        for run_dir in sorted(reports_dir.iterdir()):
            if not run_dir.is_dir() or run_dir.name.startswith("_"):
                continue
            rpt_path = run_dir / "final_report.json"
            if rpt_path.exists():
                try:
                    rpt = json.loads(rpt_path.read_text(encoding="utf-8"))
                    runs.append({
                        "run_id":    rpt.get("id", run_dir.name),
                        "timestamp": rpt.get("timestamp", ""),
                        "verdict":   rpt.get("verdict", "UNKNOWN"),
                        "score":     rpt.get("score", 0),
                        "stats":     rpt.get("stats", {}),
                        "pipeline":  rpt.get("pipeline", ""),
                        "has_verdict_pdf":   (run_dir / "verdict_report.pdf").exists(),
                        "has_token_log_pdf": (run_dir / "token_log.pdf").exists(),
                    })
                except Exception:
                    pass
    return jsonify({"reports": runs})


@app.route("/api/projects/<pid>/reports/<run_id>/verdict_report.pdf", methods=["GET"])
def serve_verdict_pdf(pid: str, run_id: str):
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    pdf = project_dir(pid) / "reports" / run_id / "verdict_report.pdf"
    if not pdf.exists():
        return jsonify({"error": "PDF not found"}), 404
    return send_file(str(pdf), mimetype="application/pdf", as_attachment=False)


@app.route("/api/projects/<pid>/reports/<run_id>/token_log.pdf", methods=["GET"])
def serve_token_log_pdf(pid: str, run_id: str):
    user = get_current_user()
    if not user:
        return jsonify({"error": "Unauthorized"}), 401
    pdf = project_dir(pid) / "reports" / run_id / "token_log.pdf"
    if not pdf.exists():
        return jsonify({"error": "PDF not found"}), 404
    return send_file(str(pdf), mimetype="application/pdf", as_attachment=False)


# ── Users & RBAC ──────────────────────────────────────────────────────────────

@app.route("/api/users", methods=["GET"])
def list_users():
    user = get_current_user()
    if not user or user.get("role") != "Super Admin":
        return jsonify({"error": "Super Admin required"}), 403
    db = load_db()
    return jsonify({"users": db["users"], "assignments": db.get("project_assignments", [])})


@app.route("/api/users/<uid>/role", methods=["POST"])
def update_user_role(uid: str):
    user = get_current_user()
    if not user or user.get("role") != "Super Admin":
        return jsonify({"error": "Super Admin required"}), 403
    body = request.get_json(silent=True) or {}
    new_role = body.get("role")
    if new_role not in ("Super Admin", "Admin", "Engineer"):
        return jsonify({"error": "Invalid role"}), 400
    db = load_db()
    target = next((u for u in db["users"] if u["id"] == uid), None)
    if not target:
        return jsonify({"error": "User not found"}), 404
    old_role = target["role"]
    target["role"] = new_role
    save_db(db)
    add_audit_log(user["id"], user["role"], "", "change_role",
                  f"{target['email']}: {old_role} → {new_role}")
    return jsonify({"ok": True, "user": target})


@app.route("/api/users/<uid>/assignments", methods=["POST"])
def assign_user_project(uid: str):
    user = get_current_user()
    if not user or user.get("role") not in ("Super Admin", "Admin"):
        return jsonify({"error": "Permission denied"}), 403
    body = request.get_json(silent=True) or {}
    project_id = body.get("projectId")
    db = load_db()
    assignments = db.setdefault("project_assignments", [])
    if not any(a for a in assignments if a["user_id"] == uid and a["project_id"] == project_id):
        assignments.append({"user_id": uid, "project_id": project_id, "assigned_by": user["id"]})
        save_db(db)
        add_audit_log(user["id"], user["role"], project_id, "assign_project", uid)
    return jsonify({"ok": True})


@app.route("/api/users/<uid>/assignments/<apid>", methods=["DELETE"])
def revoke_user_project(uid: str, apid: str):
    user = get_current_user()
    if not user or user.get("role") not in ("Super Admin", "Admin"):
        return jsonify({"error": "Permission denied"}), 403
    db = load_db()
    db["project_assignments"] = [
        a for a in db.get("project_assignments", [])
        if not (a["user_id"] == uid and a["project_id"] == apid)
    ]
    save_db(db)
    add_audit_log(user["id"], user["role"], apid, "revoke_project", uid)
    return jsonify({"ok": True})


# ── Audit & Telemetry ────────────────────────────────────────────────────────

@app.route("/api/audit-logs", methods=["GET"])
def get_audit_logs():
    user = get_current_user()
    if not user or user.get("role") != "Super Admin":
        return jsonify({"error": "Super Admin required"}), 403
    db = load_db()
    return jsonify({"audit_logs": db.get("audit_logs", [])})


@app.route("/api/telemetry", methods=["GET"])
def get_telemetry_logs():
    user = get_current_user()
    if not user or user.get("role") != "Super Admin":
        return jsonify({"error": "Super Admin required"}), 403
    db = load_db()
    return jsonify({"telemetry_runs": db.get("telemetry_runs", [])})


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    RULES_PDF.mkdir(parents=True, exist_ok=True)
    RULES_DWG.mkdir(parents=True, exist_ok=True)

    print("[Strelza] Syncing projects from INPUT directory...")
    sync_input_projects()

    print("[Strelza] Starting on http://localhost:5000")
    print(f"[Strelza] Model        : {DEFAULT_MODEL}")
    print(f"[Strelza] Embed        : {EMBED_MODEL} (nomic-embed-text via Ollama)")
    print(f"[Strelza] Pipeline     : neuro_symbolic_langgraph (7 stages)")
    print(f"[Strelza] Tesseract    : REMOVED")
    print(f"[Strelza] LayoutLMv3   : REMOVED")
    print(f"[Strelza] OCR          : PaddleOCR PP-OCRv4 ONNX CPU (rotated ribbons)")
    print(f"[Strelza] Tables       : Docling TableFormer")
    print(f"[Strelza] Geometry     : pdfplumber vector boxing (deterministic)")
    print(f"[Strelza] Graph        : LangGraph StateGraph")
    print(f"[Strelza] LangSmith    : ENABLED (Project: {os.environ.get('LANGCHAIN_PROJECT', 'langsmith_1')})")
    print(f"[Strelza] Comet Opik   : ENABLED (Project: {os.environ.get('OPIK_PROJECT_NAME', 'opik_1')})")

    app.run(host="0.0.0.0", port=5000, debug=True)
