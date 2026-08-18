import pdfplumber

ga_path = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
dd_path = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"

CHANGE_KEYWORDS = {"PROPOSED", "REMOVAL", "REMOVE", "REMOVED", "UPGRADE", "UPGRADED", "INSTALL", "INSTALLED", "RELOCATE", "RELOCATED", "REPLACE", "REPLACED"}

EXCLUDED_PAGE_TITLES = ["STANDARD FIXINGS", "LIGHTNING PROTECTION", "SIGNAGE"]

def test_accurate_boxing(path, name, scoped_sheets):
    print(f"\n==========================================")
    print(f"ACCURATE BOXING VALIDATION: {name}")
    print(f"==========================================")
    with pdfplumber.open(path) as pdf:
        total_boxed = 0
        total_unboxed = 0
        total_excluded = 0
        
        for pnum, page in enumerate(pdf.pages):
            txt = page.extract_text() or ""
            txt_upper = txt.upper()
            
            # Scoped check
            if not any(sn in txt_upper for sn in scoped_sheets):
                continue
            if any(p in txt_upper for p in EXCLUDED_PAGE_TITLES):
                continue
                
            words = page.extract_words()
            rects = page.rects
            lines = page.lines
            curves = page.curves
            page_w, page_h = page.width, page.height
            
            p_boxed = 0
            p_unboxed = 0
            unboxed_items = []
            
            for w in words:
                text_clean = w["text"].upper().strip(".,;:()[]{}")
                if text_clean not in CHANGE_KEYWORDS:
                    continue
                    
                wx0, wtop, wx1, wbot = w["x0"], w["top"], w["x1"], w["bottom"]
                
                # Exclude title block (right margin or bottom right)
                if wx0 >= page_w * 0.85 or (wx0 >= page_w * 0.5 and wtop >= page_h * 0.6) or wtop < page_h * 0.04 or wbot > page_h * 0.96:
                    total_excluded += 1
                    continue
                    
                # Exclude view title / captions
                line_words = [w2["text"].upper().strip(".,;:()[]{}") for w2 in words if abs(w2["top"] - wtop) <= 4 and abs(w2["x0"] - wx0) <= 300]
                if any(cap in line_words for cap in ["ELEVATION", "SITE PLAN", "TOWER PLAN", "CABIN LAYOUT", "1:100", "1:50", "1:200", "1:20", "1:25", "NTS", "FIGURE", "FIG", "PHOTO", "PHOTOGRAPH"]):
                    total_excluded += 1
                    continue
                    
                # Exclude Schedule & Takeoff table headers
                if any(t in line_words for t in ["SCHEDULE", "TAKEOFF", "TAKE-OFF", "LEGEND", "KEY", "DETAILS", "SPECIFICATION"]):
                    total_excluded += 1
                    continue
                    
                # Check enclosing rect
                margin = 8.0
                is_boxed = False
                for r in rects:
                    rx0, rtop, rx1, rbot = r["x0"], r["top"], r["x1"], r["bottom"]
                    if (rx1 - rx0) > page_w * 0.9 or (rbot - rtop) > page_h * 0.9 or (rx1 - rx0) < 15 or (rbot - rtop) < 8:
                        continue
                    if rx0 <= wx0 + margin and rx1 >= wx1 - margin and rtop <= wtop + margin and rbot >= wbot - margin:
                        is_boxed = True
                        break
                        
                if not is_boxed:
                    # Check enclosing curves
                    for c in curves:
                        cx0, ctop, cx1, cbot = c["x0"], c["top"], c["x1"], c["bottom"]
                        if (cx1 - cx0) > page_w * 0.9 or (cbot - ctop) > page_h * 0.9 or (cx1 - cx0) < 15 or (cbot - ctop) < 8:
                            continue
                        if cx0 <= wx0 + margin and cx1 >= wx1 - margin and ctop <= wtop + margin and cbot >= wbot - margin:
                            is_boxed = True
                            break
                            
                if not is_boxed:
                    # Check surrounding lines
                    h_lines = [l for l in lines if abs(l["top"] - l["bottom"]) < 2 and l["x0"] <= wx1 + margin and l["x1"] >= wx0 - margin]
                    v_lines = [l for l in lines if abs(l["x0"] - l["x1"]) < 2 and l["top"] <= wbot + margin and l["bottom"] >= wtop - margin]
                    above = any(l["top"] <= wtop + 15 for l in h_lines)
                    below = any(l["top"] >= wbot - 15 for l in h_lines)
                    left  = any(l["x0"] <= wx0 + 15 for l in v_lines)
                    right = any(l["x0"] >= wx1 - 15 for l in v_lines)
                    if above and below and left and right:
                        is_boxed = True
                        
                if is_boxed:
                    p_boxed += 1
                    total_boxed += 1
                else:
                    p_unboxed += 1
                    total_unboxed += 1
                    phrase = " ".join([w2["text"] for w2 in words if abs(w2["top"] - wtop) <= 3 and abs(w2["x0"] - wx0) <= 150])
                    unboxed_items.append(f"'{w['text']}' in \"{phrase}\" at ({wx0:.0f},{wtop:.0f})")
                    
            print(f"Page {pnum+1:02d}: Boxed={p_boxed}, Unboxed={p_unboxed}")
            if unboxed_items:
                for u in unboxed_items[:3]:
                    print(f"   Unboxed: {u}")
                    
        print(f"\nTOTAL {name}: Boxed={total_boxed}, Unboxed={total_unboxed}, Excluded={total_excluded}")

ga_scoped = ["ICNIRP ELEVATION", "ICNIRP PLAN", "TOWER PLAN", "ELEVATION", "CABIN LAYOUT", "SITE PLAN"]
dd_scoped = [
    "ACCESS PLAN", "LEASE PLAN", "SIGNAGE PLAN", "SITE PLAN", "ELEVATION",
    "PROPOSED SITE PLAN", "PROPOSED ELEVATION", "TOWER PLAN", "TOWER SPLAY PLAN",
    "FEEDER & FIBRE ROUTE PLAN", "CABIN LAYOUT", "ICNIRP PLAN", "ICNIRP ELEVATION",
    "RING HEADFRAME PLAN DETAIL", "RING HEADFRAME ELEVATION DETAIL",
    "GPS FIXING DETAIL", "AIRI CABINET DETAIL", "ERS MOUNTING DETAIL",
    "BOB FIXING DETAIL", "FEEDER BRACKET DETAIL", "POWER LIGHTNING PROTECTION"
]

test_accurate_boxing(ga_path, "GA FILE", ga_scoped)
test_accurate_boxing(dd_path, "DD FILE", dd_scoped)
