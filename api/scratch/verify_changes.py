import json
import glob
import sys
import py_compile
from pathlib import Path

print("=== 1. CHECKING RULE JSON FILES ===")
for p in sorted(glob.glob("rules/rule_pdf/*.json")):
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
        print(f"{data.get('id')}: {data.get('name')} -> target_drawing_type = {data.get('target_drawing_type')}")

print("\n=== 2. COMPILING PYTHON MODULES ===")
py_compile.compile("api/stage7_query.py", doraise=True)
print("api/stage7_query.py compiled successfully.")
py_compile.compile("api/langgraph_pipeline.py", doraise=True)
print("api/langgraph_pipeline.py compiled successfully.")
py_compile.compile("api/server.py", doraise=True)
print("api/server.py compiled successfully.")

print("\n=== 3. TESTING _filter_packages_by_target_type ===")
sys.path.insert(0, "api")
from stage7_query import _filter_packages_by_target_type
from dom_schema import ParsedDrawingPackage

p_ex = ParsedDrawingPackage(document_id="doc_ex", file_path="UKAN000050_02_200_G0002.pdf", file_name="UKAN000050_02_200_G0002.pdf", source_category="existing_plans")
p_ga = ParsedDrawingPackage(document_id="doc_ga", file_path="UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf", file_name="UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf", source_category="proposed_dwg")
p_dd = ParsedDrawingPackage(document_id="doc_dd", file_path="UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf", file_name="UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf", source_category="proposed_dwg")

pkgs = [p_ex, p_ga, p_dd]
res_ga = _filter_packages_by_target_type(pkgs, "GA")
print("GA filter result:", [p.file_name for p in res_ga])
assert len(res_ga) == 2, "Should contain existing and GA, but NOT DD"
assert "UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf" not in [p.file_name for p in res_ga]

res_dd = _filter_packages_by_target_type(pkgs, "DD")
print("DD filter result:", [p.file_name for p in res_dd])
assert len(res_dd) == 2, "Should contain existing and DD, but NOT GA"
assert "UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf" not in [p.file_name for p in res_dd]

res_all = _filter_packages_by_target_type(pkgs, "ALL")
print("ALL filter result:", [p.file_name for p in res_all])
assert len(res_all) == 3, "Should contain all 3"

print("\nALL VERIFICATION TESTS PASSED SUCCESSFULLY!")
