/**
 * api.ts — Typed fetch helpers for Strelza Backend
 * All requests go to the Flask server on port 5000.
 */

const BASE = "http://localhost:5000/api";

// Global user-id header injector — set once at login
let _userId = "";
export function setApiUserId(id: string) { _userId = id; }
function authHeaders(extra?: Record<string, string>) {
  return { ...(extra ?? {}), ...(_userId ? { "X-User-Id": _userId } : {}) };
}

// ── Types ──────────────────────────────────────────────────

export interface UploadedFile {
  id: string;
  name: string;
  type: "PDF" | "DOCX" | "DWG" | "DXF" | "IMG" | string;
  serverPath: string;
  subfolder?: string;
  size: number;
}

export interface RuleDefinition {
  id?: string;
  name?: string;
  title?: string;
  description?: string;
  desc?: string;
  pass_criteria?: string;
  method_instructions?: string;
  _filename: string;
  error?: string;
}

export interface RuleResult {
  id: string;
  name?: string;
  verdict: "PASS" | "FAIL" | "INCONCLUSIVE" | "UNKNOWN";
  confidence: number;
  reason: string;
  mcp_verdict?: "PASS" | "FAIL" | "INCONCLUSIVE" | "UNKNOWN";
  mcp_confidence?: number;
  mcp_reason?: string;
  pdf_verdict?: "PASS" | "FAIL" | "INCONCLUSIVE" | "UNKNOWN";
  pdf_confidence?: number;
  pdf_reason?: string;
  // LayoutLMv3 pipeline fields
  engine?: string;
  eval_mode?: string;
  word_backend?: string;
  layout_backend?: string;
}

export interface EvaluationReport {
  id: string;
  projectId: string;
  timestamp: string;
  verdict: "PASSED" | "CONDITIONAL" | "FAILED";
  score: number;
  ruleResults: RuleResult[];
  ruleIds: string[];
  stats: {
    passed: number;
    failed: number;
    inconclusive: number;
    unknown: number;
    total: number;
  };
  context: {
    cad_files?: string[];
    ref_files?: string[];
    proposed_pdfs?: string[];
    rag_chunks: number;
    // LayoutLMv3 pipeline context
    architecture?: string;
    eval_mode?: string;
    pipeline?: string;
    layout_backend?: string;
    page_records?: number;
    resource_estimate?: Record<string, unknown>;
    runtime?: Record<string, unknown>;
  };
  steps: Array<{ step: string; status: string; [k: string]: unknown }>;
  model: string;
  artifacts?: {
    run_dir: string;
    verdict_pdf: string;
    token_log_pdf: string;
    checkpoint_outputs_dir: string;
  };
}

export interface ReportSummary {
  run_id: string;
  timestamp: string;
  verdict: "PASSED" | "CONDITIONAL" | "FAILED";
  score: number;
  stats: {
    passed: number;
    failed: number;
    inconclusive: number;
    unknown: number;
    total: number;
  };
  model: string;
  pipeline?: string;
  has_verdict_pdf: boolean;
  has_token_log_pdf: boolean;
}

export interface EvalProgress {
  status: "starting" | "running" | "done" | "error" | "not_found";
  run_id?: string;
  total?: number;
  completed?: number;
  current?: string | null;
  phase?: "layoutlmv3" | "paddleocr";
  eval_mode?: "layoutlmv3" | "paddleocr";
  pipeline?: string;
  verdict?: string;
  score?: number;
  error?: string;
  logs?: string[];
}

// ── Project init ─────────────────────────────────────────────

export async function initProject(
  pid: string,
  name: string,
  created: string,
  modified: string
): Promise<void> {
  await fetch(`${BASE}/projects/${pid}/init`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ name, created, modified }),
  });
}

// ── Project rename ───────────────────────────────────────────

export async function renameProjectApi(pid: string, name: string): Promise<void> {
  await fetch(`${BASE}/projects/${pid}/rename`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ name }),
  });
}

// ── Project delete ───────────────────────────────────────────

export async function deleteProjectApi(pid: string): Promise<void> {
  await fetch(`${BASE}/projects/${pid}/delete`, {
    method: "DELETE",
    headers: authHeaders(),
  });
}

// ── File uploads ─────────────────────────────────────────────

export async function uploadFile(
  pid: string,
  category: string,
  file: File,
  subfolder?: string
): Promise<UploadedFile> {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("category", category);
  if (subfolder) fd.append("subfolder", subfolder);

  const resp = await fetch(`${BASE}/projects/${pid}/files`, {
    method: "POST",
    headers: authHeaders(),
    body: fd,
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || "Upload failed");
  }
  return resp.json();
}

export async function deleteFile(
  pid: string,
  cat: string,
  fid: string
): Promise<void> {
  await fetch(`${BASE}/projects/${pid}/files/${cat}/${fid}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
}

export async function listFiles(
  pid: string
): Promise<Record<string, UploadedFile[]>> {
  const resp = await fetch(`${BASE}/projects/${pid}/files`, {
    headers: authHeaders(),
  });
  return resp.json();
}

// ── Folders ──────────────────────────────────────────────────

export async function createFolder(
  pid: string,
  category: string,
  name: string
): Promise<void> {
  await fetch(`${BASE}/projects/${pid}/folders`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ category, name }),
  });
}

export async function listFolders(
  pid: string
): Promise<Record<"diagrams" | "references" | "images", string[]>> {
  const resp = await fetch(`${BASE}/projects/${pid}/folders`, {
    headers: authHeaders(),
  });
  return resp.json();
}

// ── Rules ─────────────────────────────────────────────────────

export async function listRules(): Promise<{
  rules: RuleDefinition[];
  dwg_rules: RuleDefinition[];
  pdf_rules: RuleDefinition[];
}> {
  const resp = await fetch(`${BASE}/rules`, { headers: authHeaders() });
  const data = await resp.json();
  return {
    rules:     data.rules ?? [],
    dwg_rules: data.dwg_rules ?? [],
    pdf_rules: data.pdf_rules ?? [],
  };
}

// ── Evaluation ────────────────────────────────────────────────

/** Fire-and-forget: starts evaluation in a background thread, returns run_id immediately. */
export async function startEvaluation(
  pid: string,
  ruleIds?: string[],
  evalMode: "neuro_symbolic" = "neuro_symbolic"
): Promise<{ ok: boolean; run_id: string; eval_mode?: string }> {
  const resp = await fetch(`${BASE}/projects/${pid}/evaluate`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ ruleIds, evalMode }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || "Failed to start evaluation");
  }
  return resp.json();
}

/** @deprecated Use startEvaluation instead */
export async function triggerEvaluation(
  pid: string,
  ruleIds?: string[]
): Promise<EvaluationReport> {
  const { run_id } = await startEvaluation(pid, ruleIds);
  // poll until done, then fetch full report
  for (let i = 0; i < 600; i++) {
    await new Promise((r) => setTimeout(r, 2000));
    const prog = await getEvalStatus(pid, run_id);
    if (prog.status === "done" || prog.status === "error") break;
  }
  const rep = await fetchReport(pid, run_id);
  if (!rep) throw new Error("Report not available after evaluation.");
  return rep;
}

// ── Evaluation Progress Polling ───────────────────────────────

export async function getEvalStatus(pid: string, runId: string): Promise<EvalProgress> {
  const resp = await fetch(`${BASE}/projects/${pid}/reports/${runId}/status`, {
    headers: authHeaders(),
  });
  if (!resp.ok) return { status: "not_found" };
  return resp.json();
}

/** Fetch the final report JSON once status is done. */
export async function fetchReport(
  pid: string,
  runId: string
): Promise<EvaluationReport | null> {
  const resp = await fetch(`${BASE}/projects/${pid}/reports/${runId}`, {
    headers: authHeaders(),
  });
  if (!resp.ok) return null;
  return resp.json();
}


// ── Reports ───────────────────────────────────────────────────

export async function listReports(pid: string): Promise<ReportSummary[]> {
  const resp = await fetch(`${BASE}/projects/${pid}/reports`, {
    headers: authHeaders(),
  });
  if (!resp.ok) return [];
  const data = await resp.json();
  return data.reports ?? [];
}

export function getReportPdfUrl(
  pid: string,
  runId: string,
  type: "verdict_report" | "token_log"
): string {
  return `${BASE}/projects/${pid}/reports/${runId}/${type}.pdf`;
}

// ── Health ────────────────────────────────────────────────────

export async function checkHealth(): Promise<{
  status: string;
  model: string;
  oda: string;
  rules_dwg: number;
  rules_pdf: number;
}> {
  const resp = await fetch("http://localhost:5000/health", { headers: authHeaders() });
  return resp.json();
}
