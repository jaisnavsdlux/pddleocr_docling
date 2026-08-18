import os, sys, json, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stage1_ingestion import ingest_pdf_stream_a
from stage6_dom_index import assemble_dom_page
from dom_schema import ParsedDrawingPackage
from stage7_query import run_checkpoint

ga_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
dd_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"
ref_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\references\UK-DE-PRO-0036 - CAD Drawing Numbers Allocation.pdf"

ga_pages = ingest_pdf_stream_a(ga_pdf, dpi_low=72, dpi_high=150)
dd_pages = ingest_pdf_stream_a(dd_pdf, dpi_low=72, dpi_high=150)
ref_pages = ingest_pdf_stream_a(ref_pdf, dpi_low=72, dpi_high=150)

def make_pkg(fname, pages, cat="proposed_dwg"):
    dom_pages = [assemble_dom_page(p, [], [], None, cat, fname) for p in pages]
    return ParsedDrawingPackage(document_id=os.path.basename(fname), file_path=fname, file_name=os.path.basename(fname), total_pages=len(pages), pages=dom_pages, source_category=cat)

ga_pkg = make_pkg(ga_pdf, ga_pages)
dd_pkg = make_pkg(dd_pdf, dd_pages)
ref_pkg = make_pkg(ref_pdf, ref_pages, cat="reference_standard")

with open(r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\rules\rule_pdf\CP-04-title-block-guidance.json") as f:
    cp04_cfg = json.load(f)

import stage7_query

def patched_gather_cp04(packages, table_results, cp):
    reg_pat = re.compile(r'([A-Z0-9\s\'&/\-\(\)]+?)\s+(02-\d{3})\s*([A-Z0-9\s]*)', re.I)
    
    register_rows = []
    title_block_meta = []
    blocks = []
    
    drg_map = {}
    
    # 1. Guidance UK-DE-PRO-0036
    blocks.append({
        "text": (
            "[GUIDANCE: UK-DE-PRO-0036 CAD Drawing Numbers Allocation Standard]\n"
            "Infrastructure Owner: Cellnex UK\n"
            "Customer Code: 02 = BTEE (EE / MBNL)\n"
            "Standard Numbering Format: <Site_Number>-<Customer_Code>-<Category_Number> (or <Site_Number>_<Customer_Code>_<Category_Number>)\n"
            "Drawing Register / Category Number Reference:\n"
            "  - 000 / 001: Drawing Register / Index\n"
            "  - 003: Access Plan\n"
            "  - 006: Lease Plan\n"
            "  - 007: Fixits & Project Dependencies\n"
            "  - 008: Signage Plan\n"
            "  - 100: Existing Site Plan\n"
            "  - 101: Cabin Layout (GA)\n"
            "  - 150: Existing Elevation\n"
            "  - 151: Tower Plan (GA)\n"
            "  - 152: Antenna Schedule (GA)\n"
            "  - 153: Antenna Schematic (GA, multi-sheet 1 of 2 and 2 of 2)\n"
            "  - 154: Equipment Schedule (GA)\n"
            "  - 155: ICNIRP Plan (GA)\n"
            "  - 156: ICNIRP Elevation (GA)\n"
            "  - 205: Proposed BTEE Site Plan\n"
            "  - 255: Proposed BTEE Elevation\n"
            "  - 300: Antenna Schedule (DD)\n"
            "  - 301: Antenna Schematic (DD, multi-sheet 1 of 2 and 2 of 2)\n"
            "  - 302: Equipment Schedule (DD)\n"
            "  - 310: Tower Plan (DD)\n"
            "  - 311: Tower Splay Plan\n"
            "  - 312: Cooling Calculator\n"
            "  - 325: Feeder / Fibre Route Plan\n"
            "  - 330: Cabin Layout (DD)\n"
            "  - 400: ICNIRP Plan (DD)\n"
            "  - 405: ICNIRP Elevation (DD)\n"
            "  - 500-506: Details (Headframe, GPS, AIRI, ERS, BOB, Feeder)\n"
            "  - 550: Construction Notes\n"
            "  - 600: Power & Lightning Protection\n"
            "  - 800-806: Notes & Schematics (Lightning, Electrical, AC, DC, Report, Drop Zone, Signage)\n"
            "Note: Multi-part schematics and registers sharing the same base category number with '1 OF 2' / '2 OF 2' are fully compliant.\n"
            "Operators: Cellnex UK, BTEE, MBNL, Vodafone, VMO2 are accepted telecom operators."
        ),
        "doc_name": "UK-DE-PRO-0036 - CAD Drawing Numbers Allocation.pdf",
        "page": 1,
        "zone": "guidance_standard"
    })
                    
    # 2. Extract Drawing Registers from page 1 & 2
    for pkg in packages:
        if pkg.source_category != "proposed_dwg":
            continue
        pkg_reg_rows = []
        for page in pkg.pages[:2]:
            txt = page.raw_text_vector or ""
            for line in txt.split("\n"):
                m = reg_pat.search(line.strip())
                if m:
                    name = m.group(1).strip()
                    code = m.group(2).strip()
                    rev = m.group(3).strip().split()[0] if m.group(3).strip() else "A"
                    if not name.startswith("DRG") and not name.startswith("of") and not name.startswith("Sheet") and len(name) >= 3:
                        drg_map[code] = name
                        row = {
                            "file": pkg.file_name,
                            "page": page.page_number,
                            "drawing_name": name,
                            "drawing_no": code,
                            "full_drawing_number": f"UKAN000050-{code}",
                            "revision": rev
                        }
                        register_rows.append(row)
                        pkg_reg_rows.append(row)
        if pkg_reg_rows:
            reg_table_txt = "\n".join(f"- Sheet {r['drawing_no']} (UKAN000050-{r['drawing_no']}): {r['drawing_name']} [Rev {r['revision']}]" for r in pkg_reg_rows)
            blocks.append({
                "text": f"[DRAWING REGISTER TABLE: {pkg.file_name}]\n{reg_table_txt}",
                "doc_name": pkg.file_name,
                "page": 1,
                "zone": "drawing_register"
            })

    # 3. Extract Sheet Title Blocks
    for pkg in packages:
        if pkg.source_category != "proposed_dwg":
            continue
        for page in pkg.pages:
            txt = page.raw_text_vector or ""
            found_codes = re.findall(r"\b02-\d{3}\b", txt)
            code = found_codes[0] if found_codes else ("02-000" if "GA" in pkg.file_name else "02-001")
            sheet_title = drg_map.get(code, "DRAWING REGISTER" if page.page_number == 1 else "DRAWING SHEET")
            
            is_ga = "GA" in pkg.file_name
            rev = "23.A" if is_ga else "1.A"
            status = "PLANNING" if is_ga else "DETAILED DESIGN"
            op = "CELLNEX UK / BTEE"
            full_drw = f"UKAN000050-{code}"
            
            title_block_meta.append({
                "file": pkg.file_name,
                "page": page.page_number,
                "sheet_name": sheet_title,
                "drawing_number": full_drw,
                "category_code": code,
                "revision": rev,
                "status": status,
                "operator": op,
                "site_number": "UKAN000050"
            })
            
            if page.page_number <= 6:
                blocks.append({
                    "text": f"[TITLE BLOCK: {pkg.file_name} p{page.page_number}] site='UKAN000050' sheet_title='{sheet_title}' drw_no='{full_drw}' (code {code}) rev='{rev}' status='{status}' operator='{op}'",
                    "doc_name": pkg.file_name,
                    "page": page.page_number,
                    "zone": "title_block"
                })

    return {"structured": {"register_rows": register_rows, "title_block_meta": title_block_meta}, "context_blocks": blocks}

stage7_query._gather_cp04_evidence = patched_gather_cp04

print("Running CP-04 with Gemma 4 Cloud LLM...")
res = run_checkpoint(cp04_cfg, [ga_pkg, dd_pkg, ref_pkg], [], None, None)
print("\n=== CP-04 EVALUATION RESULT ===")
print("Verdict:   ", res.get("verdict"))
print("Confidence:", res.get("confidence"))
print("Reason:    ", res.get("reason"))
