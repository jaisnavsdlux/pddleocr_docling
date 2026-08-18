import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowRight,
  FileText,
  File,
  Image,
  Folder,
  FolderPlus,
  X,
  Upload,
  ChevronDown,
  ChevronRight,
  AlertTriangle,
  CheckCircle,
  XCircle,
  HelpCircle,
  Loader2,
  BookOpen,
  ExternalLink,
  Clock,
  Cpu,
} from "lucide-react";
import {
  type UploadedFile,
  type RuleDefinition,
  type EvaluationReport,
  type RuleResult,
  type ReportSummary,
  type EvalProgress,
  initProject,
  renameProjectApi,
  deleteProjectApi,
  uploadFile as apiUpload,
  deleteFile as apiDeleteFile,
  createFolder as apiCreateFolder,
  listRules,
  startEvaluation,
  fetchReport,
  checkHealth,
  getEvalStatus,
  listReports,
  getReportPdfUrl,
} from "./api";

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Types
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

type FileCategory = "proposed_dwg" | "existing_plans" | "references" | "site_photos";

interface Project {
  id: string;
  name: string;
  created: string;
  modified: string;
  files: Record<FileCategory, UploadedFile[]>;
  folders: Record<string, string[]>;
  reports: EvaluationReport[];
}

function newProjectSeed(name: string): Project {
  const now = new Date().toLocaleString();
  return {
    id: String(Date.now()),
    name,
    created: now,
    modified: now,
    files: { proposed_dwg: [], existing_plans: [], references: [], site_photos: [] },
    folders: {},
    reports: [],
  };
}

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Constants
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

const FILE_CATS: {
  key: FileCategory;
  label: string;
  hint: string;
  accept: string;
  badge: string;
  description: string;
}[] = [
  {
    key: "proposed_dwg",
    label: "Proposed Drawings (GA & DD PDFs)",
    hint: "PDF/YAML from proposed GA and DD output",
    accept: ".pdf,.docx,.yaml,.yml,.dwg,.dxf",
    badge: "PROPOSED",
    description: "These are the drawings under evaluation: proposed GA and DD PDFs from the output folder.",
  },
  {
    key: "existing_plans",
    label: "Existing Drawings (PDF)",
    hint: "PDF/YAML from the existing CAD drawing folder",
    accept: ".pdf,.docx,.yaml,.yml,.dwg,.dxf",
    badge: "EXISTING",
    description: "Existing drawing PDFs used to confirm identifiers and project context against the proposed package.",
  },
  {
    key: "references",
    label: "Support Documents",
    hint: "PDF/DOCX/YAML support files: Mail, IBD, SSR, MD, Prox5, Tracker, Cellnex guidance",
    accept: ".pdf,.docx,.yaml,.yml,.dwg,.dxf",
    badge: "DOC",
    description: "Support evidence for the rules: Mail, IBD, SSR, MD Drawing, Prox5 Report, MBNL Site Tracker, and Cellnex guidance files.",
  },
];

const TYPE_COLORS: Record<string, string> = {
  DWG: "bg-orange-100 text-orange-700 border-orange-200",
  DXF: "bg-amber-100 text-amber-700 border-amber-200",
  PDF: "bg-red-100 text-red-700 border-red-200",
  DOCX: "bg-blue-100 text-blue-700 border-blue-200",
  IMG: "bg-purple-100 text-purple-700 border-purple-200",
  PHOTO: "bg-purple-100 text-purple-700 border-purple-200",
  PROPOSED: "bg-emerald-100 text-emerald-700 border-emerald-200",
  EXISTING: "bg-gray-100 text-gray-600 border-gray-200",
  DOC: "bg-blue-100 text-blue-700 border-blue-200",
};

const VERDICT_STYLE = {
  PASSED: {
    bg: "bg-emerald-50 border-emerald-200",
    text: "text-emerald-700",
    icon: CheckCircle,
  },
  CONDITIONAL: {
    bg: "bg-amber-50 border-amber-200",
    text: "text-amber-700",
    icon: AlertTriangle,
  },
  FAILED: {
    bg: "bg-red-50 border-red-200",
    text: "text-red-700",
    icon: XCircle,
  },
};

const RULE_VERDICT_STYLE = {
  PASS: {
    color: "text-emerald-700 bg-emerald-50 border-emerald-200",
    icon: CheckCircle,
  },
  FAIL: {
    color: "text-red-600 bg-red-50 border-red-200",
    icon: XCircle,
  },
  INCONCLUSIVE: {
    color: "text-amber-600 bg-amber-50 border-amber-200",
    icon: AlertTriangle,
  },
  UNKNOWN: {
    color: "text-gray-500 bg-gray-50 border-gray-200",
    icon: HelpCircle,
  },
};

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Utility components
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function TypeBadge({ type }: { type: string }) {
  const cls = TYPE_COLORS[type] ?? "bg-gray-100 text-gray-600 border-gray-200";
  return (
    <span
      className={`text-[9px] font-bold border rounded px-1.5 py-0.5 ${cls}`}
    >
      {type}
    </span>
  );
}

function FileIcon({ type }: { type: string }) {
  if (["DWG", "DXF"].includes(type))
    return <File className="w-3.5 h-3.5 text-orange-500" />;
  if (["PDF", "DOCX"].includes(type))
    return <FileText className="w-3.5 h-3.5 text-blue-500" />;
  return <Image className="w-3.5 h-3.5 text-purple-500" />;
}

function SizeBadge({ bytes }: { bytes: number }) {
  const kb = bytes / 1024;
  return (
    <span className="text-[10px] text-[#191919]/30">
      {kb > 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb.toFixed(0)} KB`}
    </span>
  );
}

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Upload Zone
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function UploadZone({
  cat,
  onFiles,
  uploading,
}: {
  cat: FileCategory;
  onFiles: (files: File[]) => void;
  uploading: boolean;
}) {
  const catInfo = FILE_CATS.find((c) => c.key === cat)!;
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  const handleDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      setDragging(false);
      const files = Array.from(e.dataTransfer.files);
      if (files.length) onFiles(files);
    },
    [onFiles]
  );

  return (
    <div
      onClick={() => !uploading && inputRef.current?.click()}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
      className={
        `w-full border-2 border-dashed rounded-xl p-7 text-center cursor-pointer transition-all duration-200 ` +
        (dragging
          ? "border-[#191919]/60 bg-[#F4F3F3]"
          : uploading
          ? "border-gray-200 bg-gray-50 cursor-wait"
          : "border-gray-200 hover:border-[#191919]/40 hover:bg-[#F4F3F3]/60")
      }
    >
      <input
        ref={inputRef}
        type="file"
        accept={catInfo.accept}
        multiple
        className="hidden"
        onChange={(e) => {
          if (e.target.files?.length) onFiles(Array.from(e.target.files));
        }}
      />
      {uploading ? (
        <div className="flex flex-col items-center gap-2">
          <Loader2 className="w-6 h-6 text-[#191919]/40 animate-spin" />
          <p className="text-sm text-[#191919]/50">Uploadingâ€¦</p>
        </div>
      ) : (
        <>
          <Upload className="w-5 h-5 text-[#191919]/30 mx-auto mb-2" />
          <p className="text-sm font-medium text-[#191919]/60">
            Drop files here or click to browse
          </p>
          <p className="text-xs text-[#191919]/30 mt-1">{catInfo.hint}</p>
        </>
      )}
    </div>
  );
}

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Folder row
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function FolderRow({
  name,
  files,
  cat,
  onUploadToFolder,
  onDeleteFile,
}: {
  name: string;
  files: UploadedFile[];
  cat: FileCategory;
  onUploadToFolder: (files: File[], subfolder: string) => Promise<void>;
  onDeleteFile: (fid: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [uploading, setUploading] = useState(false);

  const handleFiles = async (newFiles: File[]) => {
    setUploading(true);
    await onUploadToFolder(newFiles, name);
    setUploading(false);
  };

  return (
    <div className="border border-gray-200 rounded-lg overflow-hidden">
      <button
        onClick={() => setOpen((o) => !o)}
        className="w-full flex items-center gap-2 px-4 py-3 bg-[#F4F3F3] hover:bg-[#EAEAEA] transition-colors duration-150"
      >
        {open ? (
          <ChevronDown className="w-3.5 h-3.5 text-[#191919]/40" />
        ) : (
          <ChevronRight className="w-3.5 h-3.5 text-[#191919]/40" />
        )}
        <Folder className="w-3.5 h-3.5 text-[#191919]/50" />
        <span className="text-sm font-medium text-[#191919] flex-1 text-left">
          {name}
        </span>
        <span className="text-xs text-[#191919]/30">
          {files.length} file{files.length !== 1 ? "s" : ""}
        </span>
      </button>
      {open && (
        <div className="p-3 space-y-2 border-t border-gray-100">
          <UploadZone cat={cat} onFiles={handleFiles} uploading={uploading} />
          {files.map((f) => (
            <FileRow
              key={f.id}
              file={f}
              onDelete={() => onDeleteFile(f.id)}
            />
          ))}
          {files.length === 0 && (
            <p className="text-xs text-center text-[#191919]/30 py-2">
              Empty folder
            </p>
          )}
        </div>
      )}
    </div>
  );
}

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// File row
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function FileRow({
  file,
  onDelete,
}: {
  file: UploadedFile;
  onDelete: () => void;
}) {
  return (
    <div className="flex items-center gap-3 px-3 py-2.5 rounded-lg bg-white border border-gray-100 group">
      <FileIcon type={file.type} />
      <span className="flex-1 text-sm text-[#191919] truncate">{file.name}</span>
      <TypeBadge type={file.type} />
      <SizeBadge bytes={file.size} />
      <button
        onClick={onDelete}
        className="opacity-0 group-hover:opacity-100 transition-opacity p-0.5 hover:text-red-500 text-[#191919]/30"
        title="Delete"
      >
        <X className="w-3.5 h-3.5" />
      </button>
    </div>
  );
}

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Stage 1 â€” Projects & File Upload
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function ProjectsStage({
  user,
  projects,
  activeId,
  setActiveId,
  onCreate,
  onDelete,
  onRenameProject,
  onFilesUploaded,
  onFileDeleted,
  onFolderCreated,
  onNext,
}: {
  user?: { id: string; email: string; role: string } | null;
  projects: Project[];
  activeId: string | null;
  setActiveId: (id: string) => void;
  onCreate: (name: string) => void;
  onDelete: (id: string) => void;
  onRenameProject: (id: string, name: string) => void;
  onFilesUploaded: (pid: string, cat: FileCategory, files: UploadedFile[]) => void;
  onFileDeleted: (pid: string, cat: FileCategory, fid: string) => void;
  onFolderCreated: (pid: string, cat: FileCategory, name: string) => void;
  onNext: () => void;
}) {
  const [showModal, setShowModal] = useState(false);
  const [name, setName] = useState("");
  const [tab, setTab] = useState<FileCategory>("proposed_dwg");
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [showFolderModal, setShowFolderModal] = useState(false);
  const [folderName, setFolderName] = useState("");
  const [apiOk, setApiOk] = useState<boolean | null>(null);

  const active = projects.find((p) => p.id === activeId) || null;

  useEffect(() => {
    checkHealth()
      .then(() => setApiOk(true))
      .catch(() => setApiOk(false));
  }, []);

  // Audit & Telemetry tab states
  const [viewTab, setViewTab] = useState<"projects" | "audit" | "telemetry" | "users">("projects");
  const [auditLogs, setAuditLogs] = useState<any[]>([]);
  const [telemetryLogs, setTelemetryLogs] = useState<any[]>([]);
  const [usersList, setUsersList] = useState<any[]>([]);
  const [projectAssignments, setProjectAssignments] = useState<any[]>([]);


  const fetchAuditLogs = async () => {
    if (user?.role !== "Super Admin") return;
    try {
      const resp = await fetch("http://localhost:5000/api/audit-logs", {
        headers: { "X-User-Id": user.id },
      });
      const data = await resp.json();
      setAuditLogs(data.audit_logs || []);
    } catch {}
  };

  const fetchTelemetryLogs = async () => {
    if (user?.role !== "Super Admin") return;
    try {
      const resp = await fetch("http://localhost:5000/api/telemetry", {
        headers: { "X-User-Id": user.id },
      });
      const data = await resp.json();
      setTelemetryLogs(data.telemetry_runs || []);
    } catch {}
  };

  const fetchUsers = async () => {
    if (user?.role !== "Super Admin") return;
    try {
      const resp = await fetch("http://localhost:5000/api/users", {
        headers: { "X-User-Id": user.id },
      });
      const data = await resp.json();
      setUsersList(data.users || []);
      setProjectAssignments(data.assignments || []);
    } catch {}
  };

  const handlePromoteDemote = async (uid: string, newRole: string) => {
    if (user?.role !== "Super Admin") return;
    try {
      await fetch(`http://localhost:5000/api/users/${uid}/role`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-User-Id": user.id },
        body: JSON.stringify({ role: newRole }),
      });
      fetchUsers();
    } catch {}
  };

  const handleAssignProject = async (uid: string, pid: string) => {
    if (!user || (user.role !== "Super Admin" && user.role !== "Admin")) return;
    try {
      await fetch(`http://localhost:5000/api/users/${uid}/assignments`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-User-Id": user.id },
        body: JSON.stringify({ projectId: pid }),
      });
      fetchUsers();
    } catch {}
  };

  const handleRevokeProject = async (uid: string, pid: string) => {
    if (!user || (user.role !== "Super Admin" && user.role !== "Admin")) return;
    try {
      await fetch(`http://localhost:5000/api/users/${uid}/assignments/${pid}`, {
        method: "DELETE",
        headers: { "X-User-Id": user.id },
      });
      fetchUsers();
    } catch {}
  };

  const handleFiles = async (files: File[], subfolder?: string) => {
    if (!active) return;
    setUploading(true);
    setUploadError(null);
    const uploaded: UploadedFile[] = [];
    for (const f of files) {
      try {
        const result = await apiUpload(active.id, tab, f, subfolder);
        uploaded.push(result);
      } catch (e: unknown) {
        const msg = e instanceof Error ? e.message : String(e);
        setUploadError(msg);
      }
    }
    if (uploaded.length) onFilesUploaded(active.id, tab, uploaded);
    setUploading(false);
  };

  const handleDeleteFile = async (fid: string) => {
    if (!active) return;
    try {
      await apiDeleteFile(active.id, tab, fid);
      onFileDeleted(active.id, tab, fid);
    } catch {
      // ignore
    }
  };

  const handleCreateFolder = async () => {
    if (!active || !folderName.trim()) return;
    try {
      await apiCreateFolder(active.id, tab as FileCategory, folderName.trim());
      onFolderCreated(active.id, tab, folderName.trim());
    } catch {
      // ignore
    }
    setFolderName("");
    setShowFolderModal(false);
  };

  const rootFiles = active ? active.files[tab].filter((f) => !f.subfolder) : [];
  const tabFolders: string[] = active ? active.folders[tab] ?? [] : [];

  return (
    <div className="p-6 md:p-10 pt-24">

      {/* Header Bar */}
      <div className="flex flex-col md:flex-row md:items-center justify-between mb-8 gap-4 pb-6 border-b border-gray-200">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="font-serif text-2xl md:text-3xl text-[#191919]">Projects Evaluation Workspace</h1>
            {user && (
              <span className={`text-xs font-bold px-2.5 py-1 rounded-full border ${
                user.role === "Super Admin"
                  ? "bg-purple-50 text-purple-700 border-purple-200"
                  : user.role === "Admin"
                  ? "bg-blue-50 text-blue-700 border-blue-200"
                  : "bg-gray-100 text-gray-700 border-gray-200"
              }`}>
                {user.role}
              </span>
            )}
          </div>
          <p className="text-sm text-[#191919]/50 mt-1">
            Logged in as: <strong className="text-[#191919]">{user ? user.email : "Not Authenticated"}</strong>
          </p>
        </div>

        {/* Navigation Tabs for Super Admin */}
        <div className="flex items-center gap-2 bg-gray-100 p-1.5 rounded-xl">
          <button
            onClick={() => setViewTab("projects")}
            className={`px-4 py-2 text-xs font-medium rounded-lg transition-colors ${
              viewTab === "projects" ? "bg-white text-[#191919] shadow-sm" : "text-[#191919]/60 hover:text-[#191919]"
            }`}
          >
            Projects
          </button>

          {user?.role === "Super Admin" && (
            <>
              <button
                onClick={() => { setViewTab("audit"); fetchAuditLogs(); }}
                className={`px-4 py-2 text-xs font-medium rounded-lg transition-colors ${
                  viewTab === "audit" ? "bg-white text-[#191919] shadow-sm" : "text-[#191919]/60 hover:text-[#191919]"
                }`}
              >
                Audit Trail
              </button>

              <button
                onClick={() => { setViewTab("telemetry"); fetchTelemetryLogs(); }}
                className={`px-4 py-2 text-xs font-medium rounded-lg transition-colors ${
                  viewTab === "telemetry" ? "bg-white text-[#191919] shadow-sm" : "text-[#191919]/60 hover:text-[#191919]"
                }`}
              >
                Token Logs
              </button>

              <button
                onClick={() => { setViewTab("users"); fetchUsers(); }}
                className={`px-4 py-2 text-xs font-medium rounded-lg transition-colors ${
                  viewTab === "users" ? "bg-white text-[#191919] shadow-sm" : "text-[#191919]/60 hover:text-[#191919]"
                }`}
              >
                User Roles
              </button>
            </>
          )}
        </div>
      </div>

      {/* Main View Area */}
      {viewTab === "audit" && (
        <div className="bg-white border border-gray-200 rounded-xl p-6 shadow-sm space-y-4">
          <h2 className="font-serif text-xl text-[#191919]">Append-Only Audit Trail</h2>
          <p className="text-xs text-[#191919]/50 mb-4">Immutable log of system actions and role states.</p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-gray-200 bg-gray-50 text-gray-600">
                  <th className="p-3">Timestamp</th>
                  <th className="p-3">User ID</th>
                  <th className="p-3">Historical Role</th>
                  <th className="p-3">Project</th>
                  <th className="p-3">Action</th>
                  <th className="p-3">Target Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {auditLogs.map((log, idx) => (
                  <tr key={idx} className="hover:bg-gray-50">
                    <td className="p-3 font-mono">{log.timestamp}</td>
                    <td className="p-3 font-medium">{log.user_id}</td>
                    <td className="p-3"><span className="px-2 py-0.5 rounded bg-gray-100 border text-[10px] font-bold">{log.role}</span></td>
                    <td className="p-3">{log.project_id || "Global"}</td>
                    <td className="p-3 font-semibold text-blue-600">{log.action}</td>
                    <td className="p-3 text-gray-600">{log.target}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {viewTab === "telemetry" && (
        <div className="bg-white border border-gray-200 rounded-xl p-6 shadow-sm space-y-4">
          <h2 className="font-serif text-xl text-[#191919]">Token & Latency Telemetry Logs</h2>
          <p className="text-xs text-[#191919]/50 mb-4">Per-run token allocation and wall-clock execution latency for gemma4:cloud.</p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-gray-200 bg-gray-50 text-gray-600">
                  <th className="p-3">Run ID</th>
                  <th className="p-3">Project ID</th>
                  <th className="p-3">Triggered By</th>
                  <th className="p-3">Total Tokens</th>
                  <th className="p-3">Latency</th>
                  <th className="p-3">Verdict</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {telemetryLogs.map((t, idx) => (
                  <tr key={idx} className="hover:bg-gray-50">
                    <td className="p-3 font-mono text-purple-700">{t.run_id}</td>
                    <td className="p-3">{t.project_id}</td>
                    <td className="p-3">{t.user_id}</td>
                    <td className="p-3 font-bold">{t.total_tokens.toLocaleString()} tokens</td>
                    <td className="p-3">{t.latency_ms} ms</td>
                    <td className="p-3 font-semibold">{t.verdict}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {viewTab === "users" && (
        <div className="bg-white border border-gray-200 rounded-xl p-6 shadow-sm space-y-4">
          <h2 className="font-serif text-xl text-[#191919]">User Roles & Access Management</h2>
          <p className="text-xs text-[#191919]/50 mb-4">Promote/demote user permissions across Super Admin, Admin, and Engineer.</p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-gray-200 bg-gray-50 text-gray-600">
                  <th className="p-3">User ID</th>
                  <th className="p-3">Email Address</th>
                  <th className="p-3">Current Role</th>
                  <th className="p-3">Assigned Projects</th>
                  <th className="p-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {usersList.map((u, idx) => {
                  const assigned = projectAssignments
                    .filter((a) => a.user_id === u.id)
                    .map((a) => a.project_id);

                  return (
                    <tr key={idx} className="hover:bg-gray-50">
                      <td className="p-3 font-mono">{u.id}</td>
                      <td className="p-3 font-medium">{u.email}</td>
                      <td className="p-3">
                        <span className="px-2 py-0.5 rounded bg-purple-50 text-purple-700 border font-bold">
                          {u.role}
                        </span>
                      </td>
                      <td className="p-3">
                        {assigned.length > 0 ? (
                          <div className="flex flex-wrap gap-1.5">
                            {assigned.map((pid) => (
                              <span key={pid} className="inline-flex items-center gap-1.5 px-2 py-0.5 bg-blue-50 text-blue-700 border border-blue-200 rounded text-[10px] font-mono">
                                {pid}
                                <button
                                  onClick={() => handleRevokeProject(u.id, pid)}
                                  title="Revoke project access"
                                  className="hover:text-red-600 font-bold text-xs"
                                >
                                  Ã—
                                </button>
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="text-gray-400 italic">None</span>
                        )}
                      </td>
                      <td className="p-3 text-right space-x-2">
                        {/* Only show Assign Project dropdown for Engineer accounts */}
                        {u.role === "Engineer" && projects.length > 0 && (
                          <select
                            onChange={(e) => {
                              if (e.target.value) handleAssignProject(u.id, e.target.value);
                            }}
                            defaultValue=""
                            className="px-2 py-1 border border-gray-200 rounded text-xs outline-none bg-white"
                          >
                            <option value="" disabled>+ Assign Project</option>
                            {projects.map((p) => (
                              <option key={p.id} value={p.id}>{p.name} ({p.id})</option>
                            ))}
                          </select>
                        )}
                        <button
                          onClick={() => handlePromoteDemote(u.id, "Admin")}
                          className="px-2.5 py-1 bg-blue-50 text-blue-700 hover:bg-blue-100 rounded border border-blue-200 font-medium"
                        >
                          Make Admin
                        </button>
                        <button
                          onClick={() => handlePromoteDemote(u.id, "Engineer")}
                          className="px-2.5 py-1 bg-gray-50 text-gray-700 hover:bg-gray-100 rounded border border-gray-200 font-medium"
                        >
                          Demote to Engineer
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {viewTab === "projects" && (
        <>
          <div className="flex items-center justify-between mb-6">
            <div className="flex items-center gap-3">
              <span
                className={
                  `text-[10px] font-semibold px-2.5 py-1 rounded-full border ` +
                  (apiOk === true
                    ? "bg-emerald-50 text-emerald-600 border-emerald-200"
                    : apiOk === false
                    ? "bg-red-50 text-red-500 border-red-200"
                    : "bg-gray-50 text-gray-400 border-gray-200")
                }
              >
                {apiOk === true
                  ? "API Connected"
                  : apiOk === false
                  ? "API Offline"
                  : "Checkingâ€¦"}
              </span>
            </div>
            {user?.role === "Super Admin" && (
              <button
                onClick={() => setShowModal(true)}
                className="px-5 py-2.5 bg-[#191919] text-white text-sm font-medium rounded-lg hover:bg-[#191919]/90 transition-colors duration-200"
              >
                + New Project
              </button>
            )}
          </div>


      {/* New project modal */}
      {showModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center px-4 bg-black/40">
          <div className="bg-white rounded-2xl p-8 w-full max-w-md border border-gray-200 shadow-xl">
            <h2 className="font-serif text-xl text-[#191919] mb-6">
              New Validation Project
            </h2>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && name.trim()) {
                  onCreate(name.trim());
                  setName("");
                  setShowModal(false);
                }
              }}
              placeholder="e.g. H8097 North Corridor"
              className="w-full border border-gray-200 rounded-lg px-4 py-3 text-sm outline-none focus:border-[#191919]/40 mb-4"
              autoFocus
            />
            <div className="flex gap-3">
              <button
                onClick={() => setShowModal(false)}
                className="flex-1 py-3 rounded-lg border border-gray-200 text-[#191919]/60 text-sm font-medium hover:bg-gray-50"
              >
                Cancel
              </button>
              <button
                onClick={() => {
                  if (!name.trim()) return;
                  onCreate(name.trim());
                  setName("");
                  setShowModal(false);
                }}
                className="flex-1 py-3 rounded-lg bg-[#191919] text-white text-sm font-medium hover:bg-[#191919]/90"
              >
                Create
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Folder creation modal */}
      {showFolderModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center px-4 bg-black/40">
          <div className="bg-white rounded-2xl p-8 w-full max-w-sm border border-gray-200 shadow-xl">
            <h2 className="font-serif text-xl text-[#191919] mb-2">New Folder</h2>
            <p className="text-xs text-[#191919]/40 mb-5">
              Inside:{" "}
              <strong>{FILE_CATS.find((c) => c.key === tab)?.label}</strong>
            </p>
            <input
              value={folderName}
              onChange={(e) => setFolderName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") handleCreateFolder();
              }}
              placeholder="e.g. Structural Standards"
              className="w-full border border-gray-200 rounded-lg px-4 py-3 text-sm outline-none focus:border-[#191919]/40 mb-4"
              autoFocus
            />
            <div className="flex gap-3">
              <button
                onClick={() => {
                  setShowFolderModal(false);
                  setFolderName("");
                }}
                className="flex-1 py-3 rounded-lg border border-gray-200 text-[#191919]/60 text-sm font-medium hover:bg-gray-50"
              >
                Cancel
              </button>
              <button
                onClick={handleCreateFolder}
                className="flex-1 py-3 rounded-lg bg-[#191919] text-white text-sm font-medium hover:bg-[#191919]/90"
              >
                Create Folder
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="grid lg:grid-cols-5 gap-6">
        {/* Project list */}
        <div className="lg:col-span-2 space-y-3">
          {projects.length === 0 && (
            <div className="border border-gray-200 rounded-xl p-10 text-center text-[#191919]/40">
              {user?.role === "Super Admin" ? (
                <>
                  <p className="text-sm">No projects yet.</p>
                  <button
                    onClick={() => setShowModal(true)}
                    className="mt-3 text-sm font-semibold underline"
                  >
                    Create your first
                  </button>
                </>
              ) : (
                <>
                  <p className="text-sm font-semibold">No projects assigned.</p>
                  <p className="text-xs mt-1 text-[#191919]/30">Contact your Super Admin to be assigned to a project.</p>
                </>
              )}
            </div>
          )}
          {projects.map((p) => {
            const totalFiles = Object.values(p.files).reduce(
              (s, arr) => s + arr.length,
              0
            );
            return (
              <div
                key={p.id}
                onClick={() => setActiveId(p.id)}
                className={
                  (activeId === p.id
                    ? "border-[#191919] bg-[#F4F3F3]"
                    : "border-gray-200 hover:bg-gray-50") +
                  " rounded-xl p-4 cursor-pointer border transition-colors duration-200"
                }
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-[#191919] truncate">
                      {p.name}
                    </p>
                    <p className="text-xs text-[#191919]/40 mt-1">
                      Modified {p.modified}
                    </p>
                    <div className="flex items-center gap-3 mt-1">
                      <span className="text-xs text-[#191919]/40">
                        {totalFiles} file{totalFiles !== 1 ? "s" : ""}
                      </span>
                      <span className="text-xs text-[#191919]/40">
                        {p.reports.length} report
                        {p.reports.length !== 1 ? "s" : ""}
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-1 flex-shrink-0">
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        const n = prompt("Rename project", p.name);
                        if (n && n.trim()) onRenameProject(p.id, n.trim());
                      }}
                      className="text-xs text-[#191919]/40 hover:text-[#191919] px-1.5 py-1"
                    >
                      Rename
                    </button>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        if (confirm("Delete this project and all its data?"))
                          onDelete(p.id);
                      }}
                      className="text-xs text-[#191919]/30 hover:text-red-500 px-1.5 py-1"
                    >
                      Delete
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* File panel */}
        <div className="lg:col-span-3 space-y-4">
          {!active ? (
            <div className="border border-gray-200 rounded-xl h-72 flex items-center justify-center text-[#191919]/30 text-sm">
              Select a project to manage files
            </div>
          ) : (
            <>
              <div className="border border-gray-200 rounded-xl overflow-hidden">
                {/* Category tabs */}
                <div className="flex border-b border-gray-200">
                  {FILE_CATS.map((c) => (
                    <button
                      key={c.key}
                      onClick={() => setTab(c.key)}
                      className={
                        (tab === c.key
                          ? "text-[#191919] border-b-2 border-[#191919]"
                          : "text-[#191919]/40") +
                        " flex-1 py-3.5 text-xs font-semibold transition-colors duration-200"
                      }
                    >
                      {c.label} ({active.files[c.key].length})
                    </button>
                  ))}
                </div>

                <div className="p-5 space-y-4">
                  {/* Top actions row */}
                  <div className="flex items-center justify-between">
                    <p className="text-xs text-[#191919]/40">
                      {FILE_CATS.find((c) => c.key === tab)?.hint}
                    </p>
                    {/* New Folder available in ALL tabs */}
                    <button
                      onClick={() => setShowFolderModal(true)}
                      className="flex items-center gap-1.5 text-xs text-[#191919]/50 hover:text-[#191919] border border-gray-200 rounded-lg px-3 py-1.5 hover:bg-gray-50 transition-colors"
                    >
                      <FolderPlus className="w-3.5 h-3.5" />
                      New Folder
                    </button>
                  </div>

                  {/* Upload zone */}
                  <UploadZone
                    cat={tab}
                    onFiles={handleFiles}
                    uploading={uploading}
                  />

                  {/* Upload error banner */}
                  {uploadError && (
                    <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-red-50 border border-red-200">
                      <AlertTriangle className="w-3.5 h-3.5 text-red-500" />
                      <span className="text-xs text-red-600">{uploadError}</span>
                      <button
                        onClick={() => setUploadError(null)}
                        className="ml-auto"
                      >
                        <X className="w-3.5 h-3.5 text-red-400" />
                      </button>
                    </div>
                  )}

                  {/* Sub-folders */}
                  {tabFolders.length > 0 && (
                    <div className="space-y-2">
                      {tabFolders.map((fname) => {
                        const folderFiles = active.files[tab].filter(
                          (f) => f.subfolder === fname
                        );
                        return (
                          <FolderRow
                            key={fname}
                            name={fname}
                            files={folderFiles}
                            cat={tab}
                            onUploadToFolder={async (files, subfolder) => {
                              setUploading(true);
                              const uploaded: UploadedFile[] = [];
                              for (const f of files) {
                                try {
                                  const res = await apiUpload(
                                    active.id,
                                    tab,
                                    f,
                                    subfolder
                                  );
                                  uploaded.push(res);
                                } catch {
                                  // ignore
                                }
                              }
                              if (uploaded.length)
                                onFilesUploaded(active.id, tab, uploaded);
                              setUploading(false);
                            }}
                            onDeleteFile={handleDeleteFile}
                          />
                        );
                      })}
                    </div>
                  )}

                  {/* Root files */}
                  {rootFiles.length > 0 && (
                    <div className="space-y-2 max-h-52 overflow-y-auto">
                      {rootFiles.map((f) => (
                        <FileRow
                          key={f.id}
                          file={f}
                          onDelete={() => handleDeleteFile(f.id)}
                        />
                      ))}
                    </div>
                  )}

                  {rootFiles.length === 0 && tabFolders.length === 0 && (
                    <p className="text-center text-[#191919]/30 text-xs py-2">
                      No files uploaded yet.
                    </p>
                  )}
                </div>
              </div>

              {/* File count summary */}
              <div className="grid grid-cols-4 gap-3">
                {FILE_CATS.map((c) => (
                  <div
                    key={c.key}
                    className="border border-gray-200 rounded-xl p-4 text-center"
                  >
                    <p className="text-2xl font-serif text-[#191919]">
                      {active.files[c.key].length}
                    </p>
                    <p className="text-[10px] text-[#191919]/40 mt-1 uppercase tracking-wider">
                      {c.badge}
                    </p>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
        </>
      )}

      <div className="mt-6 flex justify-end">
        <button
          onClick={onNext}
          className="px-6 py-3 bg-[#191919] text-white text-sm font-medium rounded-lg hover:bg-[#191919]/90 transition-colors duration-200 flex items-center gap-2"
        >
          Configure Rules <ArrowRight className="w-4 h-4" />
        </button>
      </div>
    </div>
  );
}

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Stage 2 â€” Rules Selection
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function RulesStage({
  selectedRuleIds,
  onSelectedChange,
  onNext,
  onBack,
}: {
  selectedRuleIds: string[];
  onSelectedChange: (ids: string[]) => void;
  onNext: () => void;
  onBack: () => void;
}) {
  const [rules, setRules] = useState<RuleDefinition[]>([]);
  const [loading, setLoading] = useState(true);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [search, setSearch] = useState("");

  useEffect(() => {
    setLoading(true);
    listRules()
      .then((data) => setRules(data.rules ?? []))
      .catch(() => setRules([]))
      .finally(() => setLoading(false));
  }, []);

  const filtered = rules.filter((r) => {
    if (!search.trim()) return true;
    const q = search.toLowerCase();
    const id = (r.id ?? r._filename ?? "").toLowerCase();
    const title = (r.title ?? r.name ?? "").toLowerCase();
    const desc = (r.description ?? r.desc ?? "").toLowerCase();
    return id.includes(q) || title.includes(q) || desc.includes(q);
  });

  const toggleRule = (rId: string) => {
    if (selectedRuleIds.includes(rId)) {
      onSelectedChange(selectedRuleIds.filter((x) => x !== rId));
    } else {
      onSelectedChange([...selectedRuleIds, rId]);
    }
  };

  const selectAll = () =>
    onSelectedChange(filtered.map((r) => r.id ?? r._filename ?? "").filter(Boolean));
  const clearAll = () => onSelectedChange([]);

  const getRuleId = (r: RuleDefinition) => r.id ?? r._filename ?? "";

  return (
    <div className="p-6 md:p-10">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4 mb-8">
        <div>
          <h1 className="font-serif text-2xl md:text-3xl text-[#191919]">
            Rules Selection
          </h1>
          <p className="text-sm text-[#191919]/50 mt-1">
            Select which rules to evaluate against your uploaded files
          </p>
        </div>
        <div className="flex items-center gap-3">
          <span className="px-4 py-2 rounded-lg border border-gray-200 text-sm font-medium text-[#191919]/70">
            {selectedRuleIds.length} of {rules.length} selected
          </span>
          <button
            onClick={onBack}
            className="px-4 py-2 rounded-lg border border-gray-200 text-[#191919]/60 text-sm hover:text-[#191919] transition-colors"
          >
            Back
          </button>
          <button
            onClick={onNext}
            disabled={selectedRuleIds.length === 0}
            className="px-6 py-2.5 bg-[#191919] text-white text-sm font-medium rounded-lg disabled:opacity-40 hover:bg-[#191919]/90 transition-colors duration-200 flex items-center gap-2"
          >
            Run Evaluation <ArrowRight className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Search + bulk actions */}
      <div className="border border-gray-200 rounded-xl overflow-hidden">
        <div className="p-5 border-b border-gray-200 flex flex-wrap gap-3">
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search rules by ID, title or descriptionâ€¦"
            className="flex-1 min-w-48 border border-gray-200 rounded-lg px-4 py-2.5 text-sm outline-none focus:border-[#191919]/40"
          />
          <button
            onClick={selectAll}
            className="px-4 py-2.5 rounded-lg text-xs font-semibold border border-gray-200 hover:bg-gray-50 transition-colors"
          >
            Select All
          </button>
          <button
            onClick={clearAll}
            className="px-4 py-2.5 rounded-lg text-xs font-semibold border border-gray-200 hover:bg-gray-50 transition-colors"
          >
            Clear All
          </button>
        </div>

        {/* Rules list */}
        {loading ? (
          <div className="flex items-center gap-2 justify-center p-10 text-[#191919]/40">
            <Loader2 className="w-4 h-4 animate-spin" />
            <span className="text-sm">Loading rules from rules/ folderâ€¦</span>
          </div>
        ) : filtered.length === 0 ? (
          <div className="p-14 text-center">
            {rules.length === 0 ? (
              <>
                <BookOpen className="w-8 h-8 text-[#191919]/20 mx-auto mb-3" />
                <p className="text-sm text-[#191919]/40">No rules defined yet.</p>
                <p className="text-xs text-[#191919]/30 mt-1">
                  Add{" "}
                  <code className="text-[10px] bg-gray-100 px-1 py-0.5 rounded">
                    .json
                  </code>{" "}
                  files to the{" "}
                  <code className="text-[10px] bg-gray-100 px-1 py-0.5 rounded">
                    rules/rule_dwg/
                  </code>{" "}
                  or{" "}
                  <code className="text-[10px] bg-gray-100 px-1 py-0.5 rounded">
                    rules/rule_pdf/
                  </code>{" "}
                  folder and reload.
                </p>
              </>
            ) : (
              <p className="text-sm text-[#191919]/40">
                No rules match your search.
              </p>
            )}
          </div>
        ) : (
          <div className="divide-y divide-gray-100">
            {filtered.map((r) => {
              const rId = getRuleId(r);
              const title = r.title ?? r.name ?? rId;
              const desc = r.description ?? r.desc ?? "";
              const rObj = r as unknown as Record<string, string>;
              const passCondition = r.pass_criteria ?? rObj["pass_condition"] ?? rObj["pass"] ?? "";
              const failCondition = rObj["fail_criteria"] ?? rObj["fail_condition"] ?? rObj["fail"] ?? "";
              const isSelected = selectedRuleIds.includes(rId);
              const isExpanded = expandedId === rId;

              if (r.error) {
                return (
                  <div
                    key={rId}
                    className="flex items-center gap-3 px-5 py-4 bg-red-50"
                  >
                    <AlertTriangle className="w-4 h-4 text-red-400 flex-shrink-0" />
                    <span className="text-xs text-red-600">
                      {r._filename}: {r.error}
                    </span>
                  </div>
                );
              }

              return (
                <div
                  key={rId}
                  className={isSelected ? "bg-[#F4F3F3]" : "bg-white hover:bg-gray-50/50"}
                >
                  {/* Main rule row */}
                  <div className="flex items-center gap-4 px-5 py-4">
                    {/* Checkbox */}
                    <input
                      type="checkbox"
                      checked={isSelected}
                      onChange={() => toggleRule(rId)}
                      className="w-4 h-4 accent-[#191919] flex-shrink-0 cursor-pointer"
                    />

                    {/* ID badge */}
                    {r.id && (
                      <span className="text-[10px] font-mono bg-gray-200 px-2 py-1 rounded text-[#191919]/50 flex-shrink-0">
                        {r.id}
                      </span>
                    )}

                    {/* Title + filename */}
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-medium text-[#191919] truncate">
                        {title}
                      </p>
                      {desc && !isExpanded && (
                        <p className="text-xs text-[#191919]/40 truncate mt-0.5">
                          {desc}
                        </p>
                      )}
                    </div>

                    {/* Source file */}
                    <span className="hidden sm:block text-[10px] text-[#191919]/30 flex-shrink-0 font-mono">
                      {r._filename}
                    </span>

                    {/* Expand toggle â€” NO delete */}
                    <button
                      onClick={() =>
                        setExpandedId(isExpanded ? null : rId)
                      }
                      className="flex items-center gap-1 text-xs text-[#191919]/40 hover:text-[#191919] transition-colors flex-shrink-0"
                    >
                      {isExpanded ? (
                        <>
                          <ChevronDown className="w-3.5 h-3.5" />
                          <span>Collapse</span>
                        </>
                      ) : (
                        <>
                          <ChevronRight className="w-3.5 h-3.5" />
                          <span>Details</span>
                        </>
                      )}
                    </button>
                  </div>

                  {/* Expanded detail panel */}
                  {isExpanded && (
                    <div className="px-5 pb-5 pl-14 grid md:grid-cols-3 gap-3 text-xs border-t border-gray-100 pt-4">
                      {/* Description */}
                      {desc && (
                        <div className="md:col-span-3 p-3 rounded-lg bg-white border border-gray-200">
                          <p className="font-bold text-[#191919]/50 mb-1.5 tracking-wide uppercase text-[10px]">
                            Rule Description
                          </p>
                          <p className="text-[#191919]/70">{desc}</p>
                        </div>
                      )}

                      {/* Pass condition */}
                      <div className="p-3 rounded-lg border border-emerald-200 bg-emerald-50">
                        <p className="font-bold text-emerald-700 mb-1.5 tracking-wide uppercase text-[10px]">
                          PASS
                        </p>
                        <p className="text-[#191919]/60">
                          {passCondition || (
                            <span className="italic text-[#191919]/30">
                              Not specified
                            </span>
                          )}
                        </p>
                      </div>

                      {/* Fail condition */}
                      <div className="p-3 rounded-lg border border-red-200 bg-red-50">
                        <p className="font-bold text-red-600 mb-1.5 tracking-wide uppercase text-[10px]">
                          FAIL
                        </p>
                        <p className="text-[#191919]/60">
                          {failCondition || (
                            <span className="italic text-[#191919]/30">
                              Not specified
                            </span>
                          )}
                        </p>
                      </div>

                      {/* Extra YAML fields */}
                      {rObj["requires"] && (
                        <div className="p-3 rounded-lg border border-gray-200 bg-gray-50">
                          <p className="font-bold text-[#191919]/50 mb-1.5 tracking-wide uppercase text-[10px]">
                            Requires
                          </p>
                          <p className="text-[#191919]/60">
                            {rObj["requires"]}
                          </p>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Stage 3 â€” Evaluation
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

/** State for the evaluation that lives in Workspace so navigation doesn't reset it. */
interface EvalState {
  status: "idle" | "running" | "done" | "error";
  activeRunId: string | null;
  progress: EvalProgress | null;
  report: EvaluationReport | null;
  errMsg: string;
}

const EVAL_STATE_IDLE: EvalState = {
  status: "idle",
  activeRunId: null,
  progress: null,
  report: null,
  errMsg: "",
};

function EvaluationStage({
  project,
  selectedRuleIds,
  onBack,
  onRunComplete,
  onViewReports,
  evalState,
  setEvalState,
}: {
  project: Project | null;
  selectedRuleIds: string[];
  onBack: () => void;
  onRunComplete: (report: EvaluationReport) => void;
  onViewReports: () => void;
  evalState: EvalState;
  setEvalState: React.Dispatch<React.SetStateAction<EvalState>>;
}) {
  const { status, progress, report, errMsg } = evalState;
  const [expandedCpId, setExpandedCpId] = useState<string | null>(null);
  const [evalMode, setEvalMode] = useState<"neuro_symbolic">("neuro_symbolic");
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const totalFiles = project
    ? Object.values(project.files).reduce((s, arr) => s + arr.length, 0)
    : 0;
  const ready = !!project && totalFiles > 0 && selectedRuleIds.length > 0;

  // Clear poll timer on unmount (but state persists in parent â€” that's the point)
  useEffect(() => () => { if (pollRef.current) clearInterval(pollRef.current); }, []);

  // If we navigate away and back mid-run, re-attach polling
  useEffect(() => {
    if (status !== "running" || !evalState.activeRunId || !project) return;
    if (pollRef.current) clearInterval(pollRef.current);
    const runId = evalState.activeRunId;
    pollRef.current = setInterval(async () => {
      try {
        const prog = await getEvalStatus(project.id, runId);
        if (prog && prog.status) {
          setEvalState((s) => ({ ...s, progress: prog }));
          if (prog.status === "done") {
            clearInterval(pollRef.current!);
            const rep = await fetchReport(project.id, runId);
            if (rep) {
              setEvalState((s) => ({ ...s, status: "done", report: rep, progress: prog }));
              onRunComplete(rep);
            }
          } else if (prog.status === "error") {
            clearInterval(pollRef.current!);
            setEvalState((s) => ({
              ...s,
              status: "error",
              errMsg: (prog as any).error ?? "Evaluation failed.",
            }));
          }
        }
      } catch { /* ignore */ }
    }, 2500);
    return () => { if (pollRef.current) clearInterval(pollRef.current); };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, evalState.activeRunId, project?.id]);

  const run = async () => {
    if (!project) return;
    setEvalState({
      status: "running",
      activeRunId: null,
      progress: { status: "starting", total: selectedRuleIds.length || 6, completed: 0 },
      report: null,
      errMsg: "",
    });

    try {
      // Fires evaluation in background; returns {ok, run_id} immediately
      const { run_id } = await startEvaluation(project.id, selectedRuleIds, evalMode);
      setEvalState((s) => ({ ...s, activeRunId: run_id }));

      // Start polling progress.json
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = setInterval(async () => {
        try {
          const prog = await getEvalStatus(project.id, run_id);
          if (prog && prog.status) {
            setEvalState((s) => ({ ...s, progress: prog }));
            if (prog.status === "done") {
              clearInterval(pollRef.current!);
              const rep = await fetchReport(project.id, run_id);
              if (rep) {
                setEvalState((s) => ({ ...s, status: "done", report: rep, progress: prog }));
                onRunComplete(rep);
              }
            } else if (prog.status === "error") {
              clearInterval(pollRef.current!);
              setEvalState((s) => ({
                ...s,
                status: "error",
                errMsg: (prog as any).error ?? "Evaluation failed.",
              }));
            }
          }
        } catch { /* ignore polling errors */ }
      }, 2500);
    } catch (e: unknown) {
      if (pollRef.current) clearInterval(pollRef.current);
      const msg = e instanceof Error ? e.message : String(e);
      setEvalState((s) => ({ ...s, status: "error", errMsg: msg }));
    }
  };

  const progressPct = progress && progress.total
    ? Math.round(((progress.completed ?? 0) / progress.total) * 100)
    : 0;
  const activeEvalMode = progress?.eval_mode ?? "neuro_symbolic";
  const activeEvalLabel = "Neuro-Symbolic LangGraph";

  return (
    <div className="p-6 md:p-10 max-w-3xl">
      <div className="flex items-center gap-4 mb-8">
        <button
          onClick={onBack}
          className="px-4 py-2 rounded-lg border border-gray-200 text-[#191919]/60 text-sm hover:text-[#191919]"
        >
          Back
        </button>
        <h1 className="font-serif text-2xl text-[#191919]">Evaluation</h1>
      </div>

      {!project ? (
        <div className="border border-gray-200 rounded-xl p-10 text-center text-[#191919]/40 text-sm">
          No active project. Go back and select one.
        </div>
      ) : (
        <div className="space-y-5">
          {/* Project card */}
          <div className="border border-gray-200 rounded-xl p-6">
            <p className="text-xs font-semibold text-[#191919]/40 uppercase tracking-wider mb-2">
              Active Project
            </p>
            <p className="text-lg font-semibold text-[#191919]">
              {project.name}
            </p>
          </div>

          {/* Pre-flight */}
          <div className="border border-gray-200 rounded-xl p-6">
            <p className="text-xs font-semibold text-[#191919]/40 uppercase tracking-wider mb-4">
              Pre-flight Check
            </p>
            <div className="grid grid-cols-4 gap-3 mb-4">
              {FILE_CATS.map((c) => {
                const count = project.files[c.key].length;
                return (
                  <div key={c.key} className="text-center p-3 rounded-lg bg-[#F4F3F3]">
                    <p className={`text-2xl font-serif ${ count > 0 ? "text-emerald-600" : "text-[#191919]/30" }`}>
                      {count}
                    </p>
                    <p className="text-[10px] text-[#191919]/40 mt-1 uppercase tracking-wider">
                      {c.badge}
                    </p>
                  </div>
                );
              })}
              <div className="text-center p-3 rounded-lg bg-[#F4F3F3]">
                <p className={`text-2xl font-serif ${ selectedRuleIds.length > 0 ? "text-emerald-600" : "text-amber-500" }`}>
                  {selectedRuleIds.length}
                </p>
                <p className="text-[10px] text-[#191919]/40 mt-1 uppercase tracking-wider">Rules</p>
              </div>
            </div>
            <div className="p-3 rounded-lg bg-blue-50 border border-blue-200">
              <p className="text-xs text-blue-700">
                <strong>Neuro-Symbolic LangGraph pipeline:</strong> 7-stage evaluation —
                dual-stream ingestion (PyMuPDF + pdfplumber + ODA DXF), PaddleOCR PP-OCRv4
                zone segmentation, Docling TableFormer schedule reconstruction, deterministic
                vector boxing, 300 DPI viewport slicing, nomic-embed hybrid retrieval, and
                dual-lane adjudication with <strong>gemma4:cloud</strong>. Zero Tesseract / LayoutLMv3.
              </p>
            </div>
          </div>

          {/* Evaluation mode — single neuro-symbolic mode */}
          {status === "idle" && (
            <div className="border border-gray-200 rounded-xl p-5">
              <p className="text-xs font-semibold text-[#191919]/40 uppercase tracking-wider mb-3">
                Evaluation Mode
              </p>
              <div className="grid sm:grid-cols-1 gap-2">
                <button
                  type="button"
                  disabled
                  className="text-left rounded-lg border border-[#191919] bg-[#F4F3F3] p-4"
                >
                  <span className="text-sm font-semibold text-[#191919]">Neuro-Symbolic LangGraph</span>
                  <span className="block text-xs text-[#191919]/55 mt-1">
                    7-stage pipeline: dual-stream ingestion → PaddleOCR PP-OCRv4 → Docling
                    TableFormer → pdfplumber vector boxing → 300 DPI viewport crops →
                    nomic-embed-text hybrid retrieval → Gemma 4 Cloud adjudication.
                  </span>
                </button>
              </div>
            </div>
          )}

          {/* Begin button */}
          {status === "idle" && (
            <button
              onClick={run}
              disabled={!ready}
              className="w-full py-4 rounded-lg bg-[#191919] text-white font-medium text-base hover:bg-[#191919]/90 disabled:opacity-40 transition-colors duration-200"
            >
              Begin Evaluation
            </button>
          )}

          {/* Running state with real progress bar */}
          {status === "running" && (
            <div className="border border-gray-200 rounded-xl p-6 space-y-4">
              <div className="flex items-center gap-2">
                <Loader2 className="w-4 h-4 animate-spin text-[#191919]/50" />
                <p className="text-sm font-medium text-[#191919]">Running evaluationâ€¦</p>
              </div>

              {progress && (
                <>
                  {/* Progress bar */}
                  <div className="w-full bg-gray-100 rounded-full h-2">
                    <div
                      className="bg-[#191919] h-2 rounded-full transition-all duration-500"
                      style={{ width: `${progressPct}%` }}
                    />
                  </div>
                  <div className="flex items-center justify-between text-xs text-[#191919]/50">
                    <span>
                      {(progress.phase === "layoutlmv3" || progress.phase === "paddleocr") && (
                        <><FileText className="w-3 h-3 inline mr-1" />{activeEvalLabel} running: {progress.current}</>
                      )}
                      {!progress.phase && progress.current && `Processing: ${progress.current}`}
                      {!progress.current && "Preparingâ€¦"}
                    </span>
                    <span>{progress.completed ?? 0} / {progress.total ?? selectedRuleIds.length} checkpoints</span>
                  </div>
                </>
              )}

              <div className="space-y-1.5 text-xs text-[#191919]/50">
                <div className="flex items-center gap-2"><FileText className="w-3 h-3 text-blue-400" /><span>{activeEvalLabel}: selected page evidence engine</span></div>
                <div className="flex items-center gap-2"><FileText className="w-3 h-3 text-emerald-400" /><span>Router: string, rule, geometry, and pinpoint checks; gemma4:cloud only for pinpoint reasoning</span></div>
                <div className="flex items-center gap-2"><Clock className="w-3 h-3 text-gray-400" /><span>Saving per-checkpoint JSON outputs + generating PDF reportsâ€¦</span></div>
              </div>

              {/* Live Terminal Log Viewer */}
              <div className="mt-4 border border-gray-800 rounded-xl bg-[#0f0f0f] p-4 text-emerald-400 font-mono text-xs shadow-inner">
                <div className="flex items-center justify-between pb-2 mb-2 border-b border-gray-800 text-gray-400 text-[11px]">
                  <span className="flex items-center gap-1.5 font-sans font-medium text-gray-300">
                    <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span>
                    Live Execution Output
                  </span>
                  <span>{activeEvalLabel} + gemma4:cloud</span>
                </div>
                <div className="h-44 overflow-y-auto space-y-1 pr-2 scrollbar-thin scrollbar-thumb-gray-800">
                  {progress?.logs && progress.logs.length > 0 ? (
                    progress.logs.map((logStr, i) => (
                      <div key={i} className="leading-relaxed whitespace-pre-wrap break-all">
                        {logStr}
                      </div>
                    ))
                  ) : (
                    <div className="text-gray-600 italic">[00:00:00] Initializing execution logger...</div>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* Error state */}
          {status === "error" && (
            <div className="border border-red-200 bg-red-50 rounded-xl p-6">
              <div className="flex items-center gap-2 mb-2">
                <XCircle className="w-4 h-4 text-red-500" />
                <p className="text-sm font-semibold text-red-700">Evaluation Failed</p>
              </div>
              <p className="text-xs text-red-600 font-mono break-all">{errMsg}</p>
              <button
                onClick={() => setEvalState(EVAL_STATE_IDLE)}
                className="mt-4 px-4 py-2 bg-[#191919] text-white text-sm rounded-lg hover:bg-[#191919]/90"
              >
                Retry
              </button>
            </div>
          )}

          {/* Done state */}
          {status === "done" && report && (
            <>
              <div className={`border rounded-xl p-6 ${VERDICT_STYLE[report.verdict].bg}`}>
                <div className="flex items-center gap-2 mb-3">
                  {(() => {
                    const Icon = VERDICT_STYLE[report.verdict].icon;
                    return (
                      <Icon className={`w-5 h-5 ${VERDICT_STYLE[report.verdict].text}`} />
                    );
                  })()}
                  <p
                    className={`text-lg font-semibold ${VERDICT_STYLE[report.verdict].text}`}
                  >
                    {report.verdict} â€” {report.score}%
                  </p>
                </div>
                <div className="grid grid-cols-3 gap-3 mb-4">
                  <div className="text-center p-2 rounded bg-white/70">
                    <p className="text-xl font-serif text-emerald-600">
                      {report.stats.passed}
                    </p>
                    <p className="text-[10px] text-[#191919]/50">PASS</p>
                  </div>
                  <div className="text-center p-2 rounded bg-white/70">
                    <p className="text-xl font-serif text-red-600">
                      {report.stats.failed}
                    </p>
                    <p className="text-[10px] text-[#191919]/50">FAIL</p>
                  </div>
                  <div className="text-center p-2 rounded bg-white/70">
                    <p className="text-xl font-serif text-gray-500">
                      {report.stats.unknown}
                    </p>
                    <p className="text-[10px] text-[#191919]/50">UNKNOWN</p>
                  </div>
                </div>
                <p className="text-xs text-[#191919]/50">
                  Model: <strong>{report.model}</strong> Â· {report.timestamp}
                </p>
              </div>

              {/* Per-rule results */}
              {report.ruleResults.length > 0 && (
                <div className="border border-gray-200 rounded-xl overflow-hidden">
                  <div className="px-5 py-3.5 border-b border-gray-100">
                    <p className="text-xs font-semibold text-[#191919]/40 uppercase tracking-wider">
                      Rule Results
                    </p>
                  </div>
                  <div className="divide-y divide-gray-100 max-h-64 overflow-y-auto">
                    {report.ruleResults.map((r: RuleResult) => {
                      const style =
                        RULE_VERDICT_STYLE[r.verdict] ??
                        RULE_VERDICT_STYLE.UNKNOWN;
                      const Icon = style.icon;
                      return (
                        <div key={r.id} className="flex items-start gap-3 px-5 py-3">
                          <Icon
                            className={`w-3.5 h-3.5 mt-0.5 flex-shrink-0 ${
                              style.color.split(" ")[0]
                            }`}
                          />
                          <div className="flex-1 min-w-0">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span
                                className={`text-[9px] font-bold border rounded px-1.5 py-0.5 ${style.color}`}
                              >
                                {r.verdict}
                              </span>
                              <span className="text-xs font-mono text-[#191919]/40">
                                {r.id}
                              </span>
                              <span className="text-[10px] text-[#191919]/30">
                                {r.confidence}% conf.
                              </span>
                            </div>
                            <p className="text-xs text-[#191919]/60 mt-0.5">
                              {r.reason}
                            </p>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              <button
                onClick={onViewReports}
                className="w-full py-3 bg-[#191919] text-white text-sm font-medium rounded-lg hover:bg-[#191919]/90 transition-colors duration-200"
              >
                View All Reports
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Stage 4 â€” Reports
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

function ReportsStage({
  projects,
  onDeleteReport,
}: {
  projects: Project[];
  onDeleteReport: (pid: string, rid: string) => void;
}) {
  const [filterPid, setFilterPid] = useState<string | null>(null);
  const [expandedRunId, setExpandedRunId] = useState<string | null>(null);
  const [expandedCpId, setExpandedCpId] = useState<string | null>(null);
  // Server-fetched report summaries keyed by project id
  const [serverReports, setServerReports] = useState<Record<string, ReportSummary[]>>({});
  const [loading, setLoading] = useState(false);

  // Fetch server-side reports whenever filterPid changes
  useEffect(() => {
    const pids = filterPid ? [filterPid] : projects.map((p) => p.id);
    if (!pids.length) return;
    setLoading(true);
    Promise.all(
      pids.map(async (pid) => {
        try {
          const rpts = await listReports(pid);
          return { pid, rpts };
        } catch {
          return { pid, rpts: [] };
        }
      })
    ).then((results) => {
      const byPid: Record<string, ReportSummary[]> = {};
      for (const { pid, rpts } of results) byPid[pid] = rpts;
      setServerReports(byPid);
      setLoading(false);
    });
  }, [filterPid, projects.length]);

  const allServerReports = Object.values(serverReports).flat();
  const totalReports = allServerReports.length;

  const projectsWithServerReports = projects.filter(
    (p) => (serverReports[p.id]?.length ?? 0) > 0
  );

  const displayGroups = filterPid
    ? projects
        .filter((p) => p.id === filterPid)
        .map((p) => ({ project: p, reports: serverReports[p.id] ?? [] }))
    : projectsWithServerReports.map((p) => ({ project: p, reports: serverReports[p.id] ?? [] }));

  // Full report detail (for expanded view) â€” store the in-memory copy from the current session
  const inMemoryReports: EvaluationReport[] = projects.flatMap((p) => p.reports);
  const getFullReport = (runId: string) => inMemoryReports.find((r) => r.id === runId) ?? null;

  return (
    <div className="p-6 md:p-10">
      <div className="mb-6">
        <h1 className="font-serif text-2xl md:text-3xl text-[#191919]">Reports</h1>
        <p className="text-sm text-[#191919]/50 mt-1">
          Evaluation reports organized by project - click a run to view per-checkpoint engine verdicts, or download the PDF reports
        </p>
      </div>

      <div className="grid lg:grid-cols-4 gap-6">
        {/* Folder sidebar */}
        <div className="lg:col-span-1">
          <div className="border border-gray-200 rounded-xl overflow-hidden">
            <div className="px-4 py-3.5 border-b border-gray-200">
              <p className="text-[10px] font-bold text-[#191919]/30 tracking-widest uppercase">Project Folders</p>
            </div>
            <button
              onClick={() => setFilterPid(null)}
              className={
                (!filterPid ? "border-[#191919] text-[#191919] bg-[#F4F3F3]" : "border-transparent text-[#191919]/45 hover:bg-gray-50") +
                " w-full text-left px-4 py-3.5 text-sm flex items-center justify-between border-l-2 transition-colors duration-200"
              }
            >
              <span>All Reports</span>
              <span className="text-[10px] text-[#191919]/30">{totalReports}</span>
            </button>
            {projects.map((p) => (
              <button
                key={p.id}
                onClick={() => setFilterPid(p.id)}
                className={
                  (filterPid === p.id ? "border-[#191919] text-[#191919] bg-[#F4F3F3]" : "border-transparent text-[#191919]/45 hover:bg-gray-50") +
                  " w-full text-left px-4 py-3.5 text-sm flex items-center justify-between border-l-2 border-t border-t-gray-100 transition-colors duration-200"
                }
              >
                <span className="truncate">{p.name}</span>
                <span className="text-[10px] text-[#191919]/30 flex-shrink-0 ml-2">
                  {serverReports[p.id]?.length ?? "â€¦"}
                </span>
              </button>
            ))}
            {projects.length === 0 && (
              <p className="px-4 py-8 text-center text-[#191919]/30 text-xs">No projects yet.</p>
            )}
          </div>
        </div>

        {/* Reports list */}
        <div className="lg:col-span-3 space-y-6">
          {loading && (
            <div className="flex items-center gap-2 text-[#191919]/40 p-6">
              <Loader2 className="w-4 h-4 animate-spin" />
              <span className="text-sm">Loading reports from serverâ€¦</span>
            </div>
          )}

          {!loading && displayGroups.every((g) => g.reports.length === 0) && (
            <div className="border border-gray-200 rounded-xl p-14 text-center text-[#191919]/30">
              <p className="text-sm">No reports found.</p>
              <p className="text-xs mt-1">Complete an evaluation to see reports here.</p>
            </div>
          )}

          {displayGroups.map(({ project, reports }) =>
            reports.length > 0 && (
              <div key={project.id}>
                {!filterPid && (
                  <p className="text-xs font-semibold text-[#191919]/40 uppercase tracking-wider mb-2">{project.name}</p>
                )}
                <div className="space-y-3">
                  {reports.map((rpt) => {
                    const isExpanded = expandedRunId === rpt.run_id;
                    const style = VERDICT_STYLE[rpt.verdict] ?? VERDICT_STYLE.FAILED;
                    const VIcon = style.icon;
                    // Try to find full in-memory result for per-checkpoint drill-down
                    const fullReport = getFullReport(rpt.run_id);
                    return (
                      <div key={rpt.run_id} className="border border-gray-200 rounded-xl overflow-hidden">
                        {/* Run header row */}
                        <div className="p-5 flex flex-wrap items-center gap-3">
                          <span className={`text-[10px] font-bold border rounded-full px-3 py-1 ${style.bg} ${style.text}`}>
                            {rpt.verdict}
                          </span>
                          <VIcon className={`w-4 h-4 ${style.text}`} />
                          <div className="flex-1 min-w-0">
                            <p className="text-sm font-semibold text-[#191919]">
                              {rpt.score}% â€” {rpt.stats?.passed ?? 0}P / {rpt.stats?.failed ?? 0}F / {rpt.stats?.inconclusive ?? 0}INC
                            </p>
                            <p className="text-xs text-[#191919]/40">
                              {rpt.timestamp} Â· {rpt.run_id} Â· {rpt.model}
                            </p>
                            {rpt.pipeline && (
                              <p className="text-[10px] text-blue-500/70 mt-0.5 font-mono truncate">
                                ⟳ {rpt.pipeline}
                              </p>
                            )}
                          </div>

                          {/* PDF download links */}
                          {rpt.has_verdict_pdf && (
                            <a
                              href={getReportPdfUrl(project.id, rpt.run_id, "verdict_report")}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="flex items-center gap-1 text-xs px-2.5 py-1.5 rounded-lg bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100 transition-colors"
                              title="Download Verdict Report PDF"
                            >
                              <ExternalLink className="w-3 h-3" />Verdict PDF
                            </a>
                          )}
                          {rpt.has_token_log_pdf && (
                            <a
                              href={getReportPdfUrl(project.id, rpt.run_id, "token_log")}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="flex items-center gap-1 text-xs px-2.5 py-1.5 rounded-lg bg-blue-50 text-blue-700 border border-blue-200 hover:bg-blue-100 transition-colors"
                              title="Download Token Log PDF"
                            >
                              <ExternalLink className="w-3 h-3" />Token Log
                            </a>
                          )}

                          <button
                            onClick={() => setExpandedRunId(isExpanded ? null : rpt.run_id)}
                            className="text-xs text-[#191919]/40 hover:text-[#191919]"
                          >
                            {isExpanded ? "Hide" : "Checkpoints"}
                          </button>
                        </div>

                        {/* Expanded per-checkpoint drill-down */}
                        {isExpanded && (
                          <div className="border-t border-gray-100 px-5 pb-5 pt-4 space-y-2">
                            {fullReport ? (
                              <>
                                <p className="text-[10px] font-bold text-[#191919]/30 uppercase tracking-wider mb-2">Per-Checkpoint Engine Results</p>
                                {fullReport.ruleResults.map((rr: RuleResult) => {
                                  const rs = RULE_VERDICT_STYLE[rr.verdict] ?? RULE_VERDICT_STYLE.UNKNOWN;
                                  const RIcon = rs.icon;
                                  const isCpExpanded = expandedCpId === `${rpt.run_id}-${rr.id}`;
                                  const pdfStyle = RULE_VERDICT_STYLE[rr.pdf_verdict ?? "UNKNOWN"] ?? RULE_VERDICT_STYLE.UNKNOWN;
                                  return (
                                    <div key={rr.id} className="bg-[#F4F3F3] rounded-lg overflow-hidden">
                                      <button
                                        onClick={() => setExpandedCpId(isCpExpanded ? null : `${rpt.run_id}-${rr.id}`)}
                                        className="w-full flex items-center gap-3 px-4 py-2.5 text-left hover:bg-gray-200/50"
                                      >
                                        <RIcon className={`w-3.5 h-3.5 flex-shrink-0 ${rs.color.split(" ")[0]}`} />
                                        <span className={`text-[9px] font-bold border rounded px-1.5 py-0.5 ${rs.color}`}>{rr.verdict}</span>
                                        <span className="text-xs font-mono text-[#191919]/40">{rr.id}</span>
                                        <span className="text-xs text-[#191919]/60 flex-1 truncate">{rr.name ?? ""}</span>
                                        <div className="flex items-center gap-1 flex-shrink-0">
                                          <span className={`text-[8px] font-bold border rounded px-1 ${pdfStyle.color}`}>Engine:{rr.pdf_verdict ?? "?"}</span>
                                        </div>
                                        {isCpExpanded ? <ChevronDown className="w-3 h-3 text-[#191919]/30" /> : <ChevronRight className="w-3 h-3 text-[#191919]/30" />}
                                      </button>
                                      {isCpExpanded && (
                                        <div className="px-4 pb-3 space-y-2">
                                          {/* Pipeline metadata row */}
                                          <div className="flex flex-wrap gap-1.5">
                                            {rr.engine && (
                                              <span className="text-[9px] font-mono bg-slate-100 text-slate-500 border border-slate-200 rounded px-1.5 py-0.5">
                                                engine:{rr.engine}
                                              </span>
                                            )}
                                            {rr.eval_mode && (
                                              <span className="text-[9px] font-mono bg-blue-50 text-blue-500 border border-blue-200 rounded px-1.5 py-0.5">
                                                mode:{rr.eval_mode}
                                              </span>
                                            )}
                                            {rr.word_backend && (
                                              <span className="text-[9px] font-mono bg-violet-50 text-violet-500 border border-violet-200 rounded px-1.5 py-0.5">
                                                word-src:{rr.word_backend}
                                              </span>
                                            )}
                                          </div>
                                          {/* Reason block */}
                                          <div className="rounded border border-blue-200 bg-blue-50 p-2.5">
                                            <p className="text-[10px] font-bold text-blue-600 mb-1 flex items-center gap-1"><FileText className="w-3 h-3" />Evaluation Engine - {rr.pdf_verdict ?? "N/A"}</p>
                                            <p className="text-xs text-[#191919]/70 break-words">{rr.pdf_reason ?? "No PDF result"}</p>
                                          </div>
                                        </div>
                                      )}
                                    </div>
                                  );
                                })}
                              </>
                            ) : (
                              <p className="text-xs text-[#191919]/40 text-center py-4">
                                Per-checkpoint detail available for evaluations run in this session.
                                <br />Download the Verdict PDF for the full report.
                              </p>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )
          )}
        </div>
      </div>
    </div>
  );
}

// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Root Workspace â€” 4-stage orchestrator
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

export function Workspace({ user }: { user?: { id: string; email: string; role: string } | null }) {
  const [stage, setStage] = useState<1 | 2 | 3 | 4>(1);
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  // Selected rule IDs persist at workspace level so they survive stage navigation
  const [selectedRuleIds, setSelectedRuleIds] = useState<string[]>([]);
  // Evaluation state is lifted here so navigating away and back doesn't reset the run
  const [evalState, setEvalState] = useState<EvalState>(EVAL_STATE_IDLE);

  // Normalize a project from the API â€” ensures files/folders/reports always have safe defaults
  const normalizeProject = (p: any): Project => ({
    id: p.id ?? String(Date.now()),
    name: p.name ?? "Untitled",
    created: p.created ?? new Date().toLocaleString(),
    modified: p.modified ?? new Date().toLocaleString(),
    files: {
      proposed_dwg:   p.files?.proposed_dwg   ?? p.files?.diagrams  ?? [],
      existing_plans: p.files?.existing_plans ?? [],
      references:     p.files?.references     ?? [],
      site_photos:    p.files?.site_photos    ?? p.files?.images    ?? [],
    },
    folders: p.folders ?? {},
    reports: p.reports ?? [],
  });

  useEffect(() => {
    if (user?.id) {
      fetch(`http://localhost:5000/api/projects`, {
        headers: { "X-User-Id": user.id },
      })
        .then((res) => res.json())
        .then((data) => {
          if (data.projects) {
            const normalized = (data.projects as any[]).map(normalizeProject);
            setProjects(normalized);
            if (normalized.length > 0) {
              setActiveId(normalized[0].id);
            }
          }
        })
        .catch(() => {});
    }
  }, [user?.id]);

  const active = projects.find((p) => p.id === activeId) || null;

  const stages = [
    { n: 1 as const, label: "Projects" },
    { n: 2 as const, label: "Rules" },
    { n: 3 as const, label: "Evaluation" },
    { n: 4 as const, label: "Reports" },
  ];

  const createProject = async (name: string) => {
    const p = newProjectSeed(name);
    setProjects((ps) => [p, ...ps]);
    setActiveId(p.id);
    try {
      await initProject(p.id, p.name, p.created, p.modified);
    } catch {
      /* offline */
    }
  };

  const deleteProject = async (id: string) => {
    setProjects((ps) => ps.filter((p) => p.id !== id));
    if (activeId === id) setActiveId(null);
    try {
      await deleteProjectApi(id);
    } catch { /* offline */ }
  };

  const renameProject = async (id: string, name: string) => {
    setProjects((ps) =>
      ps.map((p) =>
        p.id === id
          ? { ...p, name, modified: new Date().toLocaleString() }
          : p
      )
    );
    try {
      await renameProjectApi(id, name);
    } catch { /* offline */ }
  };

  const handleFilesUploaded = (
    pid: string,
    cat: FileCategory,
    files: UploadedFile[]
  ) => {
    setProjects((ps) =>
      ps.map((p) =>
        p.id === pid
          ? {
              ...p,
              files: { ...p.files, [cat]: [...p.files[cat], ...files] },
              modified: new Date().toLocaleString(),
            }
          : p
      )
    );
  };

  const handleFileDeleted = (
    pid: string,
    cat: FileCategory,
    fid: string
  ) => {
    setProjects((ps) =>
      ps.map((p) =>
        p.id === pid
          ? {
              ...p,
              files: {
                ...p.files,
                [cat]: p.files[cat].filter((f) => f.id !== fid),
              },
              modified: new Date().toLocaleString(),
            }
          : p
      )
    );
  };

  const handleFolderCreated = (
    pid: string,
    cat: FileCategory,
    name: string
  ) => {
    setProjects((ps) =>
      ps.map((p) =>
        p.id === pid
          ? {
              ...p,
              folders: {
                ...p.folders,
                [cat]: [...(p.folders[cat] ?? []), name],
              },
              modified: new Date().toLocaleString(),
            }
          : p
      )
    );
  };

  const addReport = (report: EvaluationReport) => {
    setProjects((ps) =>
      ps.map((p) =>
        p.id === report.projectId
          ? {
              ...p,
              reports: [report, ...p.reports],
              modified: new Date().toLocaleString(),
            }
          : p
      )
    );
  };

  const deleteReport = (pid: string, rid: string) => {
    setProjects((ps) =>
      ps.map((p) =>
        p.id === pid
          ? { ...p, reports: p.reports.filter((r) => r.id !== rid) }
          : p
      )
    );
  };

  return (
    <div className="pt-16 flex min-h-screen">
      {/* Sidebar */}
      <aside
        className="hidden md:flex flex-col w-56 flex-shrink-0 border-r border-gray-200 sticky top-16 self-start"
        style={{ height: "calc(100vh - 4rem)" }}
      >
        <div className="px-5 pt-8 pb-4">
          <p className="text-[10px] font-bold text-[#191919]/30 tracking-widest uppercase">
            Workflow
          </p>
        </div>
        <nav className="flex-1 px-3">
          {stages.map((s) => (
            <button
              key={s.n}
              onClick={() => setStage(s.n)}
              className={
                (stage === s.n
                  ? "bg-[#191919] text-white"
                  : "text-[#191919]/50 hover:text-[#191919] hover:bg-gray-100") +
                " w-full text-left px-4 py-3 rounded-lg text-sm font-medium transition-colors duration-200 flex items-center gap-3 mb-1"
              }
            >
              <span
                className={
                  (stage === s.n
                    ? "bg-white text-[#191919]"
                    : "bg-gray-200 text-[#191919]/50") +
                  " w-5 h-5 rounded-full text-[10px] font-bold flex items-center justify-center flex-shrink-0"
                }
              >
                {s.n}
              </span>
              {s.label}
            </button>
          ))}
        </nav>

        {/* Active project indicator */}
        {active && (
          <div className="px-5 py-5 border-t border-gray-100">
            <p className="text-[10px] font-bold text-[#191919]/30 tracking-widest uppercase mb-2">
              Active Project
            </p>
            <p className="text-xs font-semibold text-[#191919] truncate">
              {active.name}
            </p>
            <p className="text-[10px] text-[#191919]/40 mt-1">
              {Object.values(active.files).reduce((s, a) => s + a.length, 0)}{" "}
              files Â· {selectedRuleIds.length} rules selected
            </p>
          </div>
        )}

        {/* Model badge */}
        <div className="px-5 py-4 border-t border-gray-100">
          <p className="text-[10px] font-bold text-[#191919]/30 tracking-widest uppercase mb-1.5">
            AI Model
          </p>
          <span className="text-[10px] font-semibold bg-[#191919] text-white px-2 py-1 rounded">
            gemma4:cloud
          </span>
          <p className="text-[9px] text-[#191919]/30 mt-1">via Ollama</p>
        </div>
      </aside>

      {/* Main content area */}
      <main className="flex-1 min-w-0">
        {stage === 1 && (
          <ProjectsStage
            user={user}
            projects={projects}
            activeId={activeId}
            setActiveId={setActiveId}
            onCreate={createProject}
            onDelete={deleteProject}
            onRenameProject={renameProject}
            onFilesUploaded={handleFilesUploaded}
            onFileDeleted={handleFileDeleted}
            onFolderCreated={handleFolderCreated}
            onNext={() => setStage(2)}
          />
        )}
        {stage === 2 && (
          <RulesStage
            selectedRuleIds={selectedRuleIds}
            onSelectedChange={setSelectedRuleIds}
            onNext={() => setStage(3)}
            onBack={() => setStage(1)}
          />
        )}
        {stage === 3 && (
          <EvaluationStage
            project={active}
            selectedRuleIds={selectedRuleIds}
            onBack={() => setStage(2)}
            onRunComplete={(r) => {
              addReport(r);
            }}
            onViewReports={() => setStage(4)}
            evalState={evalState}
            setEvalState={setEvalState}
          />
        )}
        {stage === 4 && (
          <ReportsStage
            projects={projects}
            onDeleteReport={deleteReport}
          />
        )}
      </main>
    </div>
  );
}

