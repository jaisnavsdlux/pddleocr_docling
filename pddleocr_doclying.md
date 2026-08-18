# Strelza DFC — Complete Architecture Deep Dive
## Neuro-Symbolic 7-Stage LangGraph Evaluation Pipeline

---

## 1. Executive Summary & Purpose

Strelza DFC is an automated **telecom engineering CAD drawing compliance auditing platform**. When telecommunications infrastructure operators (such as Cellnex UK, BTEE/EE, MBNL, Vodafone, VMO2) commission site construction, equipment swaps, or antenna upgrades, engineering contractors submit complex multi-page drawing packages (General Arrangement `GA`, Detailed Design `DD`, Site Surveys, and Structural Calculations).

The system executes an automated, deterministic and semantic compliance audit across **6 standard telecom checkpoints (CP-01 through CP-06)** defined by CAD standards (such as `UK-DE-PRO-0036` and BTEE design rules):
1. **CP-01:** Project Identifiers, BTEE Site Number, and MBNL Site ID consistency across all packages.
2. **CP-02:** Design Compliance Standard Note & PRO X5 compliance sign-off date verification.
3. **CP-03:** BT Skyline Conditional Requirement (conditional on site naming ending in `ATE`/`TE`).
4. **CP-04:** Title Block & Drawing Register Compliance (reasoned dynamically against `UK-DE-PRO-0036`).
5. **CP-05:** Feint/Background Information Note Presence across all non-schedule/non-index drawing sheets.
6. **CP-06:** Proposed Change Vector Annotation Boxing (verifying that every proposed/removal callout in the drawing canvas is enclosed in a drawn CAD vector box).

### Neuro-Symbolic Hybrid Philosophy
- **Symbolic (Deterministic Engine):** Geometry bounding box containment, vector polyline intersection, regex token matching, and spatial coordinate math — executing with 100% mathematical certainty at microsecond speed.
- **Neural (Semantic Engine):** Local/Cloud LLM reasoning (`gemma4:cloud`) with 768-D semantic retrieval (`nomic-embed-text`) over a structured Document Object Model (DOM) — resolving contextual ambiguity, multi-document cross-referencing, and standard guidance interpretation.

---

## 2. End-to-End Data Flow Diagram

```mermaid
flowchart TD
    A[Input Packages: PDFs, DWGs, DXFs] --> B[Stage 1: Dual-Stream Ingestion]
    B --> C[Stage 2: Multi-Angle PaddleOCR PP-OCRv4]
    C --> D[Stage 3: Docling TableFormer Grid Reconstruction]
    D --> E[Stage 4: Vector Geometry Boxing Engine]
    E --> F[Stage 5: 300 DPI Viewport Slicing]
    F --> G[Stage 6: DOM Assembly & nomic-embed-text 768-D Index]
    G --> H[Stage 7: Dual-Lane Checkpoint Query Engine]
    H --> I[Artifact Generation: final_report.json, verdict_report.pdf, token_log.json]
```

---

## 3. The Unified DOM Schema (`dom_schema.py`)

All 7 stages communicate through a single, strictly typed Document Object Model (DOM) tree:

```
ParsedDrawingPackage (One per document)
  │  ├── document_id: str
  │  ├── file_name: str
  │  ├── source_category: "proposed_dwg" | "existing_plans" | "references"
  │  ├── dxf_layer_data: Dict[layer_name, List[CADEntity]]
  │  └── pages: List[ParsedDrawingPage]
  │
  └── ParsedDrawingPage (One per drawing sheet)
        ├── page_number: int
        ├── dimensions: { width_pt: float, height_pt: float }
        ├── metadata: SheetMetadata
        │     ├── site_number: str
        │     ├── drawing_number: str (e.g. UKAN000050-02-100)
        │     ├── sheet_name: str (e.g. PROPOSED SITE PLAN)
        │     ├── sheet_sequence: str (e.g. Sheet 1 of 2)
        │     ├── revision: str (e.g. 1.A)
        │     ├── status: str (e.g. DETAILED DESIGN)
        │     └── operator: str (e.g. CELLNEX UK / BTEE)
        ├── raw_text_vector: str (PyMuPDF vector glyph stream)
        ├── raw_text_ocr: str (PaddleOCR rotated title ribbon text)
        ├── viewports: List[DrawingViewport]
        │     └── annotations: List[AnnotationNode]
        │           ├── tag: str ("PROPOSED", "REMOVE", "UPGRADE")
        │           ├── bbox: [x0, top, x1, bottom] (PDF points)
        │           ├── is_boxed: bool
        │           └── box_type: "rect" | "polyline_closure"
        └── tables: List[ExtractedTable]
              └── rows: List[TableRow]
```

---

## 4. Stage-by-Stage Architecture Deep Dive with Input/Output Snapshots

---

### Stage 1: Dual-Stream Ingestion (`stage1_ingestion.py`)

#### Pipeline Mechanics:
- **Stream A (PDF Stream):** Uses `PyMuPDF (fitz)` to extract floating-point vector glyph bounding boxes `(x0, y0, x1, y1)` and renders dual buffers: **150 DPI** (for OCR segmentation) and **300 DPI** (for high-resolution visual evidence crops). Uses `pdfplumber` to extract native vector geometry primitives (`rects`, `lines`, `curves`).
- **Stream B (CAD Stream):** DWG files are converted to DXF using ODA Converter; `ezdxf` extracts layer geometries (`STEELWORK`, `TEXT_AND_DIMENSIONS`, `CABIN`, `BORDER`).

#### Input Snapshot (Raw File Path):
```json
{
  "file_path": "projects/COL.MOD.UK.0009210 -BT WHITEHEAD (M)/proposed_dwg/UKAN000050_..._DD_B.pdf",
  "category": "proposed_dwg"
}
```

#### Output Snapshot (`RawPageData`):
```json
{
  "page_number": 1,
  "width_pt": 841.89,
  "height_pt": 595.28,
  "vector_words_count": 1420,
  "geometry": {
    "rects_count": 34,
    "lines_count": 182,
    "curves_count": 12
  },
  "raw_text_snippet": "CELLNEX UK ... SITE No UK-AN-000050 ... TITLE DRAWING REGISTER ..."
}
```

---

### Stage 2: Multi-Angle PaddleOCR (`stage2_ocr.py`)

#### Pipeline Mechanics:
Engineering title blocks often have vertical revision strips and sideways rotated metadata.
1. The page image (150 DPI) is segmented into zones: Main Canvas, Right Title Block Strip, and Bottom Margin.
2. Rotated strips are passed to **PaddleOCR PP-OCRv4 ONNX (CPU-optimized)** with multi-angle orientation detection ($0^\circ, 90^\circ, 180^\circ, 270^\circ$).
3. Extracted text ribbons are normalized into the page's OCR stream.

#### Output Snapshot:
```json
{
  "page_number": 1,
  "ocr_text_length": 840,
  "detected_vertical_ribbons": [
    {
      "text": "1.A DETAILED DESIGN 30-04-26 ULC ULC",
      "angle": 90,
      "confidence": 0.984
    },
    {
      "text": "PURPOSE OF ISSUE: DETAILED DESIGN",
      "angle": 90,
      "confidence": 0.991
    }
  ]
}
```

---

### Stage 3: Docling TableFormer Grid Reconstruction (`stage3_tables.py`)

#### Pipeline Mechanics:
Reconstructs complex CAD tables without relying solely on visual borders:
1. **Drawing Register / Index Extraction:** Detects multi-column schedule lines matching `<Drawing Name> <Customer-Category Code> <Revision>`.
2. **Antenna Takeoff & Feeder Schedules:** Reconstructs cell matrices mapping Antenna ID, Height AGL, Azimuth, Tilt, Feeder Length, and Status (`EXISTING` / `PROPOSED`).

#### Output Snapshot (`ExtractedTable`):
```json
{
  "table_type": "DRAWING_REGISTER",
  "page_number": 1,
  "row_count": 28,
  "rows": [
    {
      "drawing_name": "DRAWING REGISTER 1 OF 2",
      "drawing_no": "02-001",
      "revision": "A"
    },
    {
      "drawing_name": "PROPOSED SITE PLAN",
      "drawing_no": "02-205",
      "revision": "A"
    },
    {
      "drawing_name": "PROPOSED ELEVATION",
      "drawing_no": "02-255",
      "revision": "A"
    }
  ]
}
```

---

### Stage 4: Vector Geometry Boxing Engine (`stage4_geometry.py`)

#### Pipeline Mechanics:
Ensures all proposed modifications are explicitly boxed in CAD to alert construction crews.
1. **Model Canvas Isolation:** Excludes title blocks (rightmost 25% column) and sheet margins.
2. **Caption & Heading Exclusion Filter:** Excludes viewport headings (`PROPOSED SITE PLAN`, `PROPOSED ELEVATION`, scale labels, photo captions).
3. **Deterministic Enclosure Math:**
   For each proposed callout bounding box $B = [x_0, y_0, x_1, y_1]$:
   - **Bounding Box Match:** Searches vector `rects` where $R.x_0 \le x_0 + \epsilon$, $R.y_0 \le y_0 + \epsilon$, $R.x_1 \ge x_1 - \epsilon$, $R.y_1 \ge y_1 - \epsilon$.
   - **Polyline / Curve Closure:** Combines CAD lines/curves into connected polygons; checks point-in-polygon enclosure for all 4 corners of $B$.
4. **Scope Isolation:** Only evaluates scoped proposed drawings (skipping external survey markups).

#### Mathematical Enclosure Condition:
$$\text{Boxed}(B) = \exists R \in \text{Rectangles} \cup \text{ClosedPolylines} \quad \text{s.t.} \quad B \subset \text{Expand}(R, \delta)$$

#### Output Snapshot:
```json
{
  "scoped_pages_processed": 19,
  "boxed_count": 141,
  "unboxed_count": 0,
  "excluded_count": 47,
  "annotations_sample": [
    {
      "text": "PROPOSED BTEE GPS TO BE BONDED",
      "page": 7,
      "bbox": [164.2, 388.1, 245.8, 396.4],
      "is_boxed": true,
      "box_type": "rect"
    }
  ]
}
```

---

### Stage 5: 300 DPI Viewport Slicing (`stage5_viewports.py`)

#### Pipeline Mechanics:
1. Identifies discrete drawing viewports from CAD title anchors (e.g. `PROPOSED SITE PLAN`, `TOWER ELEVATION`).
2. Generates ultra-sharp 300 DPI cropped PNGs stored under `projects/<id>/crops/`.
3. Passes crop file paths directly into the DOM for visual provenance in final reports.

#### Output Snapshot:
```json
{
  "viewport_id": "VP-UKAN000050-DD-P7-01",
  "sheet_name": "PROPOSED SITE PLAN",
  "crop_path": "projects/COL.MOD.UK.0009210 -BT WHITEHEAD (M)/crops/UKAN000050_DD_p7_crop1.png",
  "resolution_dpi": 300,
  "bbox": [36.0, 45.0, 580.0, 550.0]
}
```

---

### Stage 6: DOM Assembly & nomic-embed-text Indexing (`stage6_dom_index.py`)

#### Pipeline Mechanics:
1. Merges vector text, OCR text, geometry annotations, tables, and viewport crops into the unified DOM.
2. Chunks document text into semantic nodes (Title Block Node, Schedule Node, Drawing Canvas Node).
3. Embeds each node into a **768-dimensional vector space** using `nomic-embed-text` via Ollama and persists local vector indexes (`vector_index_<doc>.json`).

#### Output Snapshot (`VectorChunk`):
```json
{
  "chunk_id": "CHK-UKAN000050-DD-P1-002",
  "doc_name": "UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf",
  "page_number": 1,
  "zone": "drawing_register",
  "text": "[DRAWING REGISTER TABLE] - Sheet 02-001: DRAWING REGISTER 1 OF 2 [Rev A] ...",
  "embedding_dim": 768
}
```

---

### Stage 7: Dual-Lane Neuro-Symbolic Query Engine (`stage7_query.py`)

#### Execution Routing:
- **Lane A (Pure Deterministic Symbolic Evaluation):**
  - **CP-01:** Regex project ID alignment (`COL.MOD.UK.0009210`, `10023`, `ANT229`).
  - **CP-03:** Site name suffix conditional (`WHITEHEAD (M)` $\rightarrow$ No `ATE`/`TE` suffix $\rightarrow$ PASS).
  - **CP-05:** Universal feint note string search across all scoped non-schedule pages.
  - **CP-06:** Deterministic geometry unboxed count ($0 \rightarrow \text{PASS}$).
- **Lane B (Neural LLM Evaluation via Gemma 4 Cloud):**
  - **CP-02:** Semantic compliance note & PRO X5 completion date verification.
  - **CP-04:** Drawing Register & Title Block reasoning against `UK-DE-PRO-0036` CAD standards.

#### CP-04 Generalized Multi-Sheet Prompt & Logic:
```json
{
  "checkpoint_id": "CP-04",
  "verdict": "PASS",
  "confidence": 95,
  "reason": "All examined title blocks comply with UK-DE-PRO-0036. Category codes align with standard guidance (001 Drawing Register, 100 Site Plan, 205 Proposed Site Plan, 255 Proposed Elevation). Multi-sheet Drawing Register (Sheet 1 of 2 and Sheet 2 of 2) properly share category code 02-001. Operator 'CELLNEX UK / BTEE' is valid."
}
```

---

## 5. Summary of Compliance Checkpoints

| Checkpoint ID | Checkpoint Name | Engine Lane | Primary Evaluation Method |
| :--- | :--- | :---: | :--- |
| **CP-01** | Project, BTEE & MBNL Identifier Match | **Lane A** | Deterministic token regex cross-correlation |
| **CP-02** | Design Compliance Standard Note Present | **Lane B** | Vector/OCR semantic retrieval + Gemma 4 confirmation |
| **CP-03** | BT Skyline Conditional Requirement | **Lane A** | Deterministic site name suffix parser (`ATE`/`TE`) |
| **CP-04** | Title Block & Drawing Register Compliance | **Lane B** | `UK-DE-PRO-0036` CAD standard reasoning via Gemma 4 |
| **CP-05** | Feint Note Presence on Non-Schedule Sheets | **Lane A** | Deterministic per-sheet keyword search |
| **CP-06** | Proposed Change Vector Annotation Boxing | **Lane A** | Mathematical vector polyline enclosure ($0\text{ unboxed}$) |

---

## 6. Telemetry and Report Generation

Upon completion of Stage 7:
1. **`final_report.json`**: Machine-readable JSON containing per-checkpoint verdicts, confidence scores, execution latencies, token consumption, and failure provenance.
2. **`verdict_report.pdf`**: Audit-ready human PDF with visual status badges, failure callouts, and crop thumbnails.
3. **`token_log.json` / `token_log.pdf`**: Latency, input/output token counts, and GPU/CPU utilization telemetry.
