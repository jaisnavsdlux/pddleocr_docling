"""
Direct extraction test: reads the actual PDF files, extracts key fields,
and reports what each CP rule would find vs what is expected.
"""
import sys, re, json
from pathlib import Path

sys.path.insert(0, ".")

BASE = Path("projects/COL.MOD.UK.0009210 -BT WHITEHEAD (M)")
PROPOSED_DD = BASE / "proposed_dwg" / "UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"
PROPOSED_GA = BASE / "proposed_dwg" / "UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
EXISTING_MD = BASE / "existing_plans" / "UKAN000050_MD.pdf"
PROX5       = BASE / "references" / "ULC direct PROx5 - WHITEHEAD M.pdf"

import pdfplumber

def extract_text(pdf_path, max_pages=5):
    pages = []
    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            for i, page in enumerate(pdf.pages[:max_pages]):
                t = page.extract_text() or ""
                pages.append({"page": i+1, "text": t[:2000]})
    except Exception as e:
        pages.append({"page": 0, "text": f"ERROR: {e}"})
    return pages

def extract_all_pages_titles(pdf_path):
    """Extract first 150 chars of each page to see sheet names."""
    titles = []
    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            for i, page in enumerate(pdf.pages):
                t = (page.extract_text() or "")[:200].replace("\n", " ")
                titles.append(f"  p{i+1}: {t}")
    except Exception as e:
        titles.append(f"ERROR: {e}")
    return titles

print("=" * 70)
print("DOCUMENT EXTRACTION TEST")
print("=" * 70)

# ----------------------------------------------------------------
# FILE EXISTENCE
# ----------------------------------------------------------------
files = {
    "DD (proposed)": PROPOSED_DD,
    "GA (proposed)": PROPOSED_GA,
    "MD/existing":   EXISTING_MD,
    "ProX5 report":  PROX5,
}
print("\n[FILE CHECK]")
for label, p in files.items():
    print(f"  {label}: {'EXISTS' if p.exists() else 'MISSING'} ({p.name})")

# ----------------------------------------------------------------
# CP-01: Project identifiers
# ----------------------------------------------------------------
print("\n\n[CP-01] Project No / BTEE No / MBNL No extraction")
RE_PROJ  = re.compile(r"PROJECT[_\s]*NO[.:]?\s*([A-Z0-9.\-]{5,30})", re.I)
RE_BTEE  = re.compile(r"BTEE[_\s]*(?:NO)?[.:]?\s*([A-Z0-9.\-]{3,20})", re.I)
RE_MBNL  = re.compile(r"MBNL[_\s]*(?:NO)?[.:]?\s*([A-Z0-9.\-]*\d[A-Z0-9.\-]{0,19})", re.I)
RE_UKAN  = re.compile(r"UKAN\d+_([A-Z]+\d+)_(\d{4,6})_", re.I)

for label, pdf_path in [("DD", PROPOSED_DD), ("GA", PROPOSED_GA), ("Existing MD", EXISTING_MD)]:
    if not pdf_path.exists():
        print(f"  {label}: FILE MISSING")
        continue
    proj, btee, mbnl = set(), set(), set()
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages[:6]:
            t = page.extract_text() or ""
            for m in RE_PROJ.finditer(t): proj.add(m.group(1).strip().upper())
            for m in RE_BTEE.finditer(t): btee.add(m.group(1).strip().upper())
            for m in RE_MBNL.finditer(t): mbnl.add(m.group(1).strip().upper())
    for m in RE_UKAN.finditer(pdf_path.name):
        mbnl.add(m.group(1).upper()); btee.add(m.group(2).upper())
    print(f"  [{label}] ProjectNo={sorted(proj)} BTEE={sorted(btee)} MBNL={sorted(mbnl)}")

# ----------------------------------------------------------------
# CP-02: Design compliance note
# ----------------------------------------------------------------
print("\n\n[CP-02] Design compliance note / ProX5 date")
RE_DATE = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
ICNIRP_REF = "UK-DE-PRO-0020"
COMP_STRINGS = ["DESIGN COMPLIES", "COMPLIES", "STANDARD"]
for label, pdf_path in [("DD", PROPOSED_DD), ("GA", PROPOSED_GA), ("ProX5", PROX5)]:
    if not pdf_path.exists(): continue
    found_comp, found_icnirp, dates = [], False, []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            t = (page.extract_text() or "").upper()
            for cs in COMP_STRINGS:
                if cs in t and cs not in found_comp: found_comp.append(cs)
            if ICNIRP_REF in t: found_icnirp = True
            dates.extend(RE_DATE.findall(t))
    print(f"  [{label}] compliance_strings={found_comp} ICNIRP={found_icnirp} dates={sorted(set(dates))[:5]}")

# ----------------------------------------------------------------
# CP-03: Site name / BT Skyline
# ----------------------------------------------------------------
print("\n\n[CP-03] Site name and BT Skyline")
RE_SITENAME = re.compile(r"SITE[_\s]*NAME[_\s:]+([A-Z][A-Z0-9\s\(\)\-\.]{2,35})", re.I)
RE_SKYLINE  = re.compile(r"(?:BT\s*)?SKYLINE[_\s#:\-]*([A-Z0-9]+)", re.I)
for label, pdf_path in [("DD", PROPOSED_DD), ("GA", PROPOSED_GA)]:
    if not pdf_path.exists(): continue
    sites, skylines = set(), set()
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages[:8]:
            t = page.extract_text() or ""
            for m in RE_SITENAME.finditer(t): sites.add(m.group(1).strip()[:40])
            for m in RE_SKYLINE.finditer(t):  skylines.add(m.group(1).strip())
    print(f"  [{label}] sites={sorted(sites)} skylines={sorted(skylines)}")

# ----------------------------------------------------------------
# CP-04: Title block fields (status, operator, sheet name)
# ----------------------------------------------------------------
print("\n\n[CP-04] Title block: status, operator, drawing number (first 8 pages)")
RE_STATUS = re.compile(r"\b(PROPOSED|CONSTRUCTION|EXISTING)\b", re.I)
RE_OPERATOR = re.compile(r"\b(BTEE\s*LTD|VODAFONE|VMO2\s*LTD|H3G)\b", re.I)
RE_DRW_NO = re.compile(r"(?:DRAWING|SHEET)[_\s]*NO[.:]?\s*([A-Z0-9\-]{3,20})", re.I)
for label, pdf_path in [("DD", PROPOSED_DD), ("GA", PROPOSED_GA)]:
    if not pdf_path.exists(): continue
    with pdfplumber.open(str(pdf_path)) as pdf:
        for i, page in enumerate(pdf.pages[:8]):
            t = page.extract_text() or ""
            statuses  = RE_STATUS.findall(t)
            operators = RE_OPERATOR.findall(t)
            drw_nos   = RE_DRW_NO.findall(t)
            if statuses or operators or drw_nos:
                print(f"  [{label} p{i+1}] status={statuses[:2]} operator={operators[:2]} drw_no={drw_nos[:2]}")

# ----------------------------------------------------------------
# CP-05: Feint note per page (scan all pages of DD)
# ----------------------------------------------------------------
print("\n\n[CP-05] Feint note scan per page - DD file")
FEINT_STRINGS = ["FEINT","UNAPPROVED","NOT FOR MANUFACTURE","NOT FOR CONSTRUCTION","CHECKING PURPOSES","BACKGROUND","FOR INFORMATION","DO NOT SCALE","NOT TO SCALE"]
if PROPOSED_DD.exists():
    with pdfplumber.open(str(PROPOSED_DD)) as pdf:
        missing = []
        for i, page in enumerate(pdf.pages):
            t = (page.extract_text() or "").upper()
            found = [f for f in FEINT_STRINGS if f in t]
            if not found:
                snippet = t[:80].replace("\n"," ")
                missing.append(f"p{i+1}: MISSING ({snippet}...)")
        print(f"  DD: {len(pdf.pages)} total pages, {len(missing)} pages missing feint note")
        for m in missing[:10]:
            print(f"    {m}")

# ----------------------------------------------------------------
# CP-06: Scoped page identification
# ----------------------------------------------------------------
print("\n\n[CP-06] Scoped page identification in DD and GA")
DD_SCOPED = ["ACCESS PLAN","LEASE PLAN","SIGNAGE PLAN","SITE PLAN","ELEVATION",
             "PROPOSED SITE PLAN","PROPOSED ELEVATION","TOWER PLAN","TOWER SPLAY PLAN",
             "FEEDER & FIBRE ROUTE PLAN","CABIN LAYOUT","ICNIRP PLAN","ICNIRP ELEVATION",
             "RING HEADFRAME PLAN DETAIL","RING HEADFRAME ELEVATION DETAIL","GPS FIXING DETAIL",
             "AIRI CABINET DETAIL","ERS MOUNTING DETAIL","BOB FIXING DETAIL",
             "FEEDER BRACKET DETAIL","POWER LIGHTNING PROTECTION"]
GA_SCOPED = ["ICNIRP ELEVATION","ICNIRP PLAN","TOWER PLAN","ELEVATION","CABIN LAYOUT","SITE PLAN"]

for label, pdf_path, scoped_list in [("DD", PROPOSED_DD, DD_SCOPED), ("GA", PROPOSED_GA, GA_SCOPED)]:
    if not pdf_path.exists(): continue
    matched = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        print(f"  [{label}] Total pages: {len(pdf.pages)}")
        for i, page in enumerate(pdf.pages):
            t = (page.extract_text() or "").upper()
            # Check first 200 chars for sheet name (title block area)
            first200 = t[:200]
            found_names = [sn for sn in scoped_list if sn in first200 or sn in t[:500]]
            if found_names:
                matched.append(f"p{i+1}:{found_names[0]}")
        print(f"  [{label}] Matched scoped pages: {len(matched)}")
        for m in matched:
            print(f"    {m}")
