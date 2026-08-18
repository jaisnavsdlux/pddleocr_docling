import re, os, sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stage1_ingestion import ingest_pdf_stream_a
from stage6_dom_index import _extract_sheet_metadata
from stage7_query import _gather_cp04_evidence, run_checkpoint
from dom_schema import ParsedDrawingPackage, ParsedDrawingPage, SheetMetadata

ga_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
dd_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"
ref_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\references\UK-DE-PRO-0036 - CAD Drawing Numbers Allocation.pdf"

with open(r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\rules\rule_pdf\CP-04-title-block-guidance.json") as f:
    cp04_cfg = json.load(f)

# Test Drawing Register line parser on DD text
with open(ga_pdf, "rb"):
    ga_pages = ingest_pdf_stream_a(ga_pdf, dpi_low=72, dpi_high=150)
with open(dd_pdf, "rb"):
    dd_pages = ingest_pdf_stream_a(dd_pdf, dpi_low=72, dpi_high=150)
with open(ref_pdf, "rb"):
    ref_pages = ingest_pdf_stream_a(ref_pdf, dpi_low=72, dpi_high=150)

def extract_register_rows_from_text(pages):
    rows = []
    # Register patterns: e.g. "ACCESS PLAN 02-003 A PLANNING" or "PROPOSED SITE PLAN 02-205 1.A"
    pattern = re.compile(r"([A-Z0-9\s'&/\-\(\)]+?)\s+(02-\d{3}|\d{3})\s+([0-9A-Z.]+)?(?:\s+(PLANNING|DETAILED DESIGN|PROPOSED|CONSTRUCTION|EXISTING))?", re.I)
    for p in pages[:3]:
        txt = p.get("raw_text", "")
        for line in txt.split("\n"):
            line_s = line.strip()
            m = pattern.search(line_s)
            if m:
                title = m.group(1).strip()
                code = m.group(2).strip()
                rev = m.group(3).strip() if m.group(3) else ""
                status = m.group(4).strip() if m.group(4) else ""
                if len(title) >= 3 and not title.startswith("of") and not title.startswith("DRG"):
                    rows.append({"drawing_name": title, "drawing_no": code, "revision": rev, "status": status})
    return rows

dd_reg_rows = extract_register_rows_from_text(dd_pages)
print(f"Extracted {len(dd_reg_rows)} Drawing Register rows from DD:")
for r in dd_reg_rows[:10]:
    print(" ", r)
