# Strelza — Universal Telecom CAD & Drawing Perception Engine

## Architecture

**Neuro-Symbolic LangGraph Pipeline** — 7-stage graph-based verification engine for UK telecom CSD engineering drawings (GA, DD, MD, SSR, Schematics).

### Core Principles
- **Deterministic-First**: Computational vector geometry, pdfplumber boxing checks, regex extractors — 100% mathematical certainty, 0 LLM tokens for CP-06 and fast-path checkpoints.
- **Dual-Stream Ingestion**: Plot Vector PDF (PyMuPDF + pdfplumber) + Native CAD DWG/DXF (ODAFileConverter + ezdxf).
- **Zero Tesseract**: All OCR is either native PDF vector extraction or PaddleOCR PP-OCRv4 ONNX for rotated title block ribbons.
- **No LayoutLMv3**: Replaced by `nomic-embed-text` (768-D) via Ollama for DOM chunk embeddings.

### Pipeline Stages

| Stage | Module | Description |
|-------|--------|-------------|
| 1 | `stage1_ingestion.py` | Dual-stream PDF + DWG/DXF ingestion |
| 2 | `stage2_ocr.py` | Zone segmentation + PaddleOCR PP-OCRv4 |
| 3 | `stage3_tables.py` | Docling TableFormer schedule grid reconstruction |
| 4 | `stage4_geometry.py` | Deterministic vector boxing engine (pdfplumber) |
| 5 | `stage5_viewports.py` | 300 DPI multi-scale viewport crop extraction |
| 6 | `stage6_dom_index.py` | Pydantic DOM assembly + hybrid vector index |
| 7 | `stage7_query.py` | Dual-lane router: deterministic fast-path + Gemma 4 Cloud |
| — | `langgraph_pipeline.py` | LangGraph StateGraph orchestration |
| — | `report_generator.py` | final_report.json + PDFs |
| — | `server.py` | Lean Flask API (100% backward-compatible routes) |

### Checkpoint Routing

| Checkpoint | Lane | Method |
|------------|------|--------|
| CP-01: Project Identifiers | A→B | Regex cross-match; LLM on conflict |
| CP-02: ICNIRP + ProX5 | A→B | Token overlap; LLM on missing |
| CP-03: BT Skyline ATE/TE | A→B | Site name suffix; LLM on missing Skyline |
| CP-04: Title Block | A→B | Field validator; LLM for register rows |
| CP-05: Feint Note | A→B | Keyword scan; LLM on not-found |
| CP-06: Change Annotation Boxing | A | pdfplumber vector geometry (always deterministic) |

---

## Setup

### Prerequisites
- Python 3.11+
- Node.js 18+ (for frontend)
- [Ollama](https://ollama.com/) running locally with `gemma4:cloud` and `nomic-embed-text` pulled
- ODA File Converter installed at `C:\Program Files\ODA\ODAFileConverter 27.1.0\`

### Install Backend

```powershell
cd api
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
```

### Install Frontend

```powershell
npm install
npm run dev
```

### Start Backend

```powershell
cd api
.\venv\Scripts\activate
python server.py
```

Backend starts at `http://localhost:5000`.

---

## Project Structure

```
strelza_ui/
├── api/
│   ├── server.py              # Flask API server (lean orchestrator)
│   ├── langgraph_pipeline.py  # LangGraph StateGraph (7 stages)
│   ├── dom_schema.py          # Pydantic v2 DOM data contract
│   ├── stage1_ingestion.py    # Dual-stream ingestion
│   ├── stage2_ocr.py          # Zone segmentation + PaddleOCR
│   ├── stage3_tables.py       # Docling TableFormer
│   ├── stage4_geometry.py     # Deterministic boxing engine
│   ├── stage5_viewports.py    # 300 DPI viewport slicing
│   ├── stage6_dom_index.py    # DOM assembly + vector index
│   ├── stage7_query.py        # Dual-lane QA router
│   ├── report_generator.py    # PDF & JSON artifact generator
│   ├── requirements.txt       # Python dependencies
│   ├── strelza_db.json        # Users / auth / audit DB
│   └── projects/              # Per-project data store
├── rules/
│   ├── rule_pdf/              # CP-01 through CP-06 JSON rule files
│   └── rule_dwg/              # DWG-specific rules (reserved)
├── src/                       # React/TypeScript frontend (Vite)
├── INPUT/                     # Source engineering drawing packages
└── README.md
```

---

## Default Credentials

| Role | Email | Password |
|------|-------|----------|
| Super Admin | admin@gmail.com | admin@1234 |
| Engineer | engineer01@gmail.com | engineer01@1234 |
| Engineer | engineer02@gmail.com | engineer02@1234 |

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `STRELZA_ODA_EXEC` | `C:\Program Files\ODA\...` | ODA File Converter path |
| `STRELZA_EMBED_MODEL` | `nomic-embed-text` | Ollama embed model |
