import os, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stage1_ingestion import ingest_pdf_stream_a
from stage4_geometry import run_stage4_geometry
from stage6_dom_index import assemble_dom_page
from dom_schema import ParsedDrawingPackage
from stage7_query import run_checkpoint

project_dir = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)"
rules_dir = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\rules\rule_pdf"

ga_pdf = os.path.join(project_dir, "proposed_dwg", "UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf")
dd_pdf = os.path.join(project_dir, "proposed_dwg", "UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf")
ref_pdf = os.path.join(project_dir, "references", "UK-DE-PRO-0036 - CAD Drawing Numbers Allocation.pdf")

print("1. Ingesting packages...")
ga_pages = ingest_pdf_stream_a(ga_pdf, dpi_low=72, dpi_high=150)
dd_pages = ingest_pdf_stream_a(dd_pdf, dpi_low=72, dpi_high=150)
ref_pages = ingest_pdf_stream_a(ref_pdf, dpi_low=72, dpi_high=150)

# Stage 4 Geometry
with open(os.path.join(rules_dir, "CP-06-proposed-removal-upgrade-text-box.json")) as f:
    cp06_cfg = json.load(f)

print("2. Running Stage 4 Geometry on GA and DD...")
ga_geo = run_stage4_geometry(ga_pages, [1,2,3,4,5,6,7,8,9,10,11], set(), True, True, cp06_cfg, ga_pdf)
dd_geo = run_stage4_geometry(dd_pages, [3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38], set(), True, False, cp06_cfg, dd_pdf)

all_annotations = ga_geo["all_annotations"] + dd_geo["all_annotations"]
geo_results = {
    "all_annotations": all_annotations,
    "unboxed_count": ga_geo["unboxed_count"] + dd_geo["unboxed_count"],
    "boxed_count": ga_geo["boxed_count"] + dd_geo["boxed_count"],
    "excluded_count": ga_geo["excluded_count"] + dd_geo["excluded_count"],
    "scoped_pages_processed": len(ga_pages) + len(dd_pages)
}

print(f"Geometry summary: {geo_results['boxed_count']} boxed, {geo_results['unboxed_count']} unboxed, {geo_results['excluded_count']} excluded")

def make_pkg(fname, pages, cat="proposed_dwg"):
    dom_pages = [assemble_dom_page(p, [], [], None, cat, fname) for p in pages]
    return ParsedDrawingPackage(document_id=os.path.basename(fname), file_path=fname, file_name=os.path.basename(fname), total_pages=len(pages), pages=dom_pages, source_category=cat)

packages = [
    make_pkg(ga_pdf, ga_pages, "proposed_dwg"),
    make_pkg(dd_pdf, dd_pages, "proposed_dwg"),
    make_pkg(ref_pdf, ref_pages, "reference_standard")
]

cp_files = [
    "CP-01-project-identifiers.json",
    "CP-02-design-compliance-note.json",
    "CP-03-bt-skyline-conditional.json",
    "CP-04-title-block-guidance.json",
    "CP-05-feint-note.json",
    "CP-06-proposed-removal-upgrade-text-box.json"
]

print("\n3. Evaluating all 6 Checkpoints...")
results = []
for cpf in cp_files:
    with open(os.path.join(rules_dir, cpf)) as f:
        cp_cfg = json.load(f)
    print(f"\nEvaluating {cp_cfg['id']} — {cp_cfg['name']} ...")
    t0 = time.time()
    res = run_checkpoint(cp_cfg, packages, [], geo_results, [])
    elapsed = int((time.time() - t0) * 1000)
    print(f"  -> Verdict: {res['verdict']} | Confidence: {res['confidence']}% | Lane: {res['lane']} | Time: {elapsed}ms")
    print(f"     Reason:  {res['reason']}")
    results.append(res)

print("\n=== FINAL SUMMARY ===")
pass_count = sum(1 for r in results if r["verdict"] == "PASS")
fail_count = sum(1 for r in results if r["verdict"] == "FAIL")
print(f"PASSED: {pass_count}/6 | FAILED: {fail_count}/6")
