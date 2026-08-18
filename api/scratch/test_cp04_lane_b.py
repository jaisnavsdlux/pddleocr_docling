import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stage1_ingestion import ingest_pdf_stream_a
from stage2_ocr import run_stage2_ocr_and_titleblock
from stage3_tables import run_stage3_tables
from stage7_query import run_checkpoint, _gather_cp04_evidence
from dom_schema import ParsedDrawingPackage

ga_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
dd_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"
ref_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\references\UK-DE-PRO-0036 - CAD Drawing Numbers Allocation.pdf"

print("Ingesting GA, DD, and UK-DE-PRO-0036 for CP-04...")
ga_pages = ingest_pdf_stream_a(ga_pdf, dpi_low=72, dpi_high=150)
dd_pages = ingest_pdf_stream_a(dd_pdf, dpi_low=72, dpi_high=150)
ref_pages = ingest_pdf_stream_a(ref_pdf, dpi_low=72, dpi_high=150)

# Build packages
pkg_ga = ParsedDrawingPackage(
    document_id="ga_doc", file_name=os.path.basename(ga_pdf), file_path=ga_pdf,
    source_category="proposed_dwg", total_pages=len(ga_pages)
)
pkg_ga.pages = run_stage2_ocr_and_titleblock(ga_pages, is_dwg=False)

pkg_dd = ParsedDrawingPackage(
    document_id="dd_doc", file_name=os.path.basename(dd_pdf), file_path=dd_pdf,
    source_category="proposed_dwg", total_pages=len(dd_pages)
)
pkg_dd.pages = run_stage2_ocr_and_titleblock(dd_pages, is_dwg=False)

pkg_ref = ParsedDrawingPackage(
    document_id="ref_doc", file_name=os.path.basename(ref_pdf), file_path=ref_pdf,
    source_category="reference", total_pages=len(ref_pages)
)
pkg_ref.pages = run_stage2_ocr_and_titleblock(ref_pages, is_dwg=False)

print("Extracting tables...")
tbl_ga = run_stage3_tables(ga_pages, is_dwg=False)
tbl_dd = run_stage3_tables(dd_pages, is_dwg=False)
table_results = [
    {"file_path": ga_pdf, "tables": tbl_ga},
    {"file_path": dd_pdf, "tables": tbl_dd},
]

with open(r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\rules\rule_pdf\CP-04-title-block-guidance.json") as f:
    cp04_cfg = json.load(f)

print("Running CP-04 Checkpoint via Lane B...")
res04 = run_checkpoint(cp04_cfg, [pkg_ga, pkg_dd, pkg_ref], [], table_results=table_results)
print("  -> CP-04 Verdict:", res04["verdict"])
print("  -> CP-04 Confidence:", res04["confidence"])
print("  -> CP-04 Reason:", res04["reason"])
