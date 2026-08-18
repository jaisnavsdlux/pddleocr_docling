import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stage1_ingestion import ingest_pdf_stream_a
from stage4_geometry import run_stage4_geometry
from stage7_query import run_checkpoint, _gather_cp04_evidence
from dom_schema import ParsedDrawingPackage

dd_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"

print("Step 1: Ingesting DD...")
dd_pages = ingest_pdf_stream_a(dd_pdf, dpi_low=72, dpi_high=150)

# Scoped pages for DD (all scoped drawing sheets):
dd_scoped_pnums = [3, 4, 7, 8, 9, 10, 15, 16, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 30, 33, 35]

with open(r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\rules\rule_pdf\CP-06-proposed-removal-upgrade-text-box.json") as f:
    cp06_cfg = json.load(f)

print("Step 2: Testing Stage 4 Geometry on DD (scoped pages)...")
geo_res = run_stage4_geometry(dd_pages, scoped_page_numbers=dd_scoped_pnums, is_ga_file=False, rule_cfg=cp06_cfg)
print(f"  -> DD Geometry: Boxed={geo_res['boxed_count']}, Unboxed={geo_res['unboxed_count']}, Excluded={geo_res['excluded_count']}")

if geo_res['unboxed_count'] > 0:
    print("  Remaining Unboxed in DD:")
    for a in geo_res["all_annotations"]:
        if a.is_boxed is False:
            print(f"    - '{a.tag}' at ({a.bbox.x0:.1f}, {a.bbox.top:.1f})")

res06 = run_checkpoint(cp06_cfg, [], [], geometry_results=geo_res)
print("  -> CP-06 Result:", res06["verdict"], "| Confidence:", res06["confidence"])
