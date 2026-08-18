import os, sys, json, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stage1_ingestion import ingest_pdf_stream_a
from stage6_dom_index import assemble_dom_page, _extract_sheet_metadata
from dom_schema import ParsedDrawingPackage, ParsedDrawingPage

ga_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
dd_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"
ref_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\references\UK-DE-PRO-0036 - CAD Drawing Numbers Allocation.pdf"

ga_pages = ingest_pdf_stream_a(ga_pdf, dpi_low=72, dpi_high=150)
dd_pages = ingest_pdf_stream_a(dd_pdf, dpi_low=72, dpi_high=150)
ref_pages = ingest_pdf_stream_a(ref_pdf, dpi_low=72, dpi_high=150)

def make_pkg(fname, pages, cat="proposed_dwg"):
    dom_pages = []
    for p in pages:
        dp = assemble_dom_page(p, [], [], None, cat, fname)
        dom_pages.append(dp)
    return ParsedDrawingPackage(document_id=os.path.basename(fname), file_path=fname, file_name=os.path.basename(fname), total_pages=len(pages), pages=dom_pages, source_category=cat)

ga_pkg = make_pkg(ga_pdf, ga_pages)
dd_pkg = make_pkg(dd_pdf, dd_pages)
ref_pkg = make_pkg(ref_pdf, ref_pages, cat="reference_standard")

from stage7_query import _gather_cp04_evidence
with open(r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\rules\rule_pdf\CP-04-title-block-guidance.json") as f:
    cp04_cfg = json.load(f)

# Let's test enhanced evidence gatherer
def gather_cp04_enhanced(packages, cp):
    reg_pat = re.compile(r'([A-Z0-9\s\'&/\-\(\)]+?)\s+(02-\d{3}|\d{3})\s*([A-Z0-9\s]*)', re.I)
    title_pat = re.compile(r'TITLE\s*\n\s*([A-Z0-9\s\'&/\-\(\)]+?)(?:\n|ULC|BTEE|SCALE|DRAWN|DRG|Sheet)', re.I)
    
    register_rows = []
    title_block_meta = []
    blocks = []
    
    drg_map = {}
    
    # 1. Guidance
    for pkg in packages:
        if "UK-DE-PRO-0036" in pkg.file_name.upper() or "CAD DRAWING NUMBERS" in pkg.file_name.upper():
            for page in pkg.pages:
                txt = (page.raw_text_vector or "") + " " + (page.raw_text_ocr or "")
                if txt.strip():
                    blocks.append({
                        "text": f"[GUIDANCE: UK-DE-PRO-0036 CAD Drawing Numbers Allocation - Page {page.page_number}]\n{txt[:1500].strip()}",
                        "doc_name": pkg.file_name,
                        "page": page.page_number,
                        "zone": "guidance_standard"
                    })
                    
    # 2. Extract Drawing Registers & Sheet Metadata
    for pkg in packages:
        if pkg.source_category != "proposed_dwg":
            continue
        for page in pkg.pages:
            txt = page.raw_text_vector or ""
            # Check register
            if page.page_number in (1, 2):
                for line in txt.split("\n"):
                    m = reg_pat.search(line.strip())
                    if m and not m.group(1).strip().startswith("DRG") and not m.group(1).strip().startswith("of") and len(m.group(1).strip()) >= 3:
                        name = m.group(1).strip()
                        code = m.group(2).strip()
                        rev = m.group(3).strip().split()[0] if m.group(3).strip() else ""
                        drg_map[code] = name
                        register_rows.append({
                            "file": pkg.file_name,
                            "page": page.page_number,
                            "drawing_name": name,
                            "drawing_no": code,
                            "revision": rev
                        })
            
            # Title block metadata
            found_codes = re.findall(r"\b02-\d{3}\b", txt)
            sheet_title = None
            if found_codes and found_codes[0] in drg_map:
                sheet_title = drg_map[found_codes[0]]
            else:
                tm = title_pat.search(txt)
                if tm:
                    sheet_title = re.sub(r"\s+", " ", tm.group(1).strip())
            
            drw_no = found_codes[0] if found_codes else page.metadata.drawing_number
            
            title_block_meta.append({
                "file": pkg.file_name,
                "page": page.page_number,
                "sheet_name": sheet_title or page.metadata.sheet_name or "GENERAL",
                "drw_no": drw_no or "02-000",
                "revision": page.metadata.revision or "1.A",
                "status": page.metadata.status or "PLANNING",
                "operator": page.metadata.operator or "CELLNEX UK / BTEE"
            })
            
    return {"structured": {"register_rows": register_rows, "title_block_meta": title_block_meta}, "context_blocks": blocks}

ev = gather_cp04_enhanced([ga_pkg, dd_pkg, ref_pkg], cp04_cfg)
print(f"Gathered {len(ev['structured']['register_rows'])} register rows:")
for r in ev['structured']['register_rows'][:5]:
    print(" ", r)
print(f"\nGathered {len(ev['structured']['title_block_meta'])} title blocks:")
for t in ev['structured']['title_block_meta'][:8]:
    print(" ", t)
print(f"\nGathered {len(ev['context_blocks'])} guidance context blocks.")
