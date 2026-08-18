import pdfplumber
import re
from pathlib import Path

ga_path = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
dd_path = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"

CHANGE_PHRASES = [
    "TO BE REMOVED", "TO BE UPGRADED", "TO BE RELOCATED", "TO BE REPLACED",
    "TO BE DECOMMISSIONED", "TO BE DEMOLISHED", "TO BE INSTALLED",
    "NEW INSTALLATION", "NEW EQUIPMENT", "NEW STRUCTURE", "NEW MAST",
    "NEW ANTENNA", "NEW CABINET", "NEW MONOPOLE", "NEW STEELWORK",
    "PROPOSED WORKS", "PROPOSED EQUIPMENT", "PROPOSED ANTENNA",
    "PROPOSED INSTALLATION", "PROPOSED STRUCTURE", "PROPOSED CABINET",
    "PROPOSED MAST", "PROPOSED REMOVAL"
]
CHANGE_SINGLE = {
    "PROPOSED", "REMOVAL", "REMOVE", "REMOVED", "UPGRADE", "UPGRADED",
    "NEW", "RELOCATE", "RELOCATED", "INSTALL", "INSTALLED",
    "DEMOLISH", "DEMOLISHED", "DECOMMISSION", "DECOMMISSIONED",
    "CONSTRUCT", "MODIFY", "MODIFIED", "REPLACE", "REPLACED"
}

CAPTION_SIGNALS = {
    "ELEVATION", "SITE PLAN", "PLAN", "LAYOUT", "SECTION", "DETAIL", "SCHEMATIC",
    "SCHEDULE", "NOTE", "NOTES", "SPECIFICATION", "TABLE", "FIGURE", "FIG"
}

EXCLUDED_PAGE_PATTERNS = [
    "LIGHTNING PROTECTION NOTES", "LIGHTNING PROTECTION SCHEDULE",
    "STANDARD FIXINGS", "EARTHING", "SIGNAGE", "GENERAL NOTES"
]

def is_enclosed(bx0, btop, bx1, bbot, rects, lines, curves, page_w, page_h, margin=10.0):
    max_w = page_w * 0.95
    max_h = page_h * 0.95
    
    # 1. Rects
    for r in rects:
        rx0, rtop, rx1, rbot = r.get("x0", 0), r.get("top", 0), r.get("x1", 0), r.get("bottom", 0)
        rw, rh = rx1 - rx0, rbot - rtop
        if rw > max_w or rh > max_h or rw < 15 or rh < 8:
            continue
        if rx0 <= bx0 + margin and rx1 >= bx1 - margin and rtop <= btop + margin and rbot >= bbot - margin:
            return True, f"rect ({rx0:.1f},{rtop:.1f},{rx1:.1f},{rbot:.1f})"
            
    # 2. Curves (polylines/rounded rects)
    for c in curves:
        cx0, ctop, cx1, cbot = c.get("x0", 0), c.get("top", 0), c.get("x1", 0), c.get("bottom", 0)
        cw, ch = cx1 - cx0, cbot - ctop
        if cw > max_w or ch > max_h or cw < 15 or ch < 8:
            continue
        if cx0 <= bx0 + margin and cx1 >= bx1 - margin and ctop <= btop + margin and cbot >= bbot - margin:
            return True, f"curve ({cx0:.1f},{ctop:.1f},{cx1:.1f},{cbot:.1f})"
            
    # 3. Surrounding line segments
    h_lines = [l for l in lines if abs(l.get("top", 0) - l.get("bottom", 0)) < 2 and l.get("x0", 0) <= bx1 + margin and l.get("x1", 0) >= bx0 - margin]
    v_lines = [l for l in lines if abs(l.get("x0", 0) - l.get("x1", 0)) < 2 and l.get("top", 0) <= bbot + margin and l.get("bottom", 0) >= btop - margin]
    above = any(l.get("top", 0) <= btop + 12 for l in h_lines)
    below = any(l.get("top", 0) >= bbot - 12 for l in h_lines)
    left  = any(l.get("x0", 0) <= bx0 + 12 for l in v_lines)
    right = any(l.get("x0", 0) >= bx1 - 12 for l in v_lines)
    if above and below and left and right:
        return True, "surrounding_lines"
        
    return False, None

def test_file(path, label, scoped_sheets):
    print(f"\n==========================================")
    print(f"TESTING {label}")
    print(f"==========================================")
    with pdfplumber.open(path) as pdf:
        total_boxed = 0
        total_unboxed = 0
        total_excluded = 0
        
        for pnum, page in enumerate(pdf.pages):
            txt = page.extract_text() or ""
            txt_upper = txt.upper()
            
            # Scoped check
            is_scoped = any(sn in txt_upper for sn in scoped_sheets)
            if not is_scoped:
                continue
                
            # Exclude full note/spec sheets
            if any(p in txt_upper for p in EXCLUDED_PAGE_PATTERNS):
                print(f"Page {pnum+1}: EXCLUDED (Prose/Spec Note page)")
                continue
                
            words = page.extract_words()
            rects = page.rects
            lines = page.lines
            curves = page.curves
            page_w, page_h = page.width, page.height
            
            page_boxed = 0
            page_unboxed = 0
            page_unboxed_details = []
            
            # Find annotations
            # Group words on the same line or nearby into callout phrases
            # We first look for change tokens
            for i, w in enumerate(words):
                w_text = w["text"].upper().strip(".,;:()[]{}")
                if w_text not in CHANGE_SINGLE:
                    continue
                    
                wx0, wtop, wx1, wbot = w["x0"], w["top"], w["x1"], w["bottom"]
                
                # 1. Exclude title block / page info margins
                if wx0 >= page_w * 0.85 or (wx0 >= page_w * 0.5 and wtop >= page_h * 0.6) or wtop < page_h * 0.04 or wbot > page_h * 0.96:
                    total_excluded += 1
                    continue
                    
                # 2. Exclude Viewport Title / Caption lines (e.g. "PROPOSED ELEVATION", "PROPOSED SITE PLAN")
                line_words = [w2["text"].upper().strip(".,;:()[]{}") for w2 in words if abs(w2["top"] - wtop) <= 4 and abs(w2["x0"] - wx0) <= 250]
                if any(cap in line_words for cap in ["ELEVATION", "SITE PLAN", "TOWER PLAN", "CABIN LAYOUT", "SCALE", "1:100", "1:50", "1:200", "1:20", "1:25", "NTS"]):
                    total_excluded += 1
                    continue
                    
                # 3. Exclude Takeoff / Key / Table headers
                if any(cap in line_words for cap in ["TAKEOFF", "TAKE-OFF", "SCHEDULE", "LEGEND", "KEY", "DETAILS", "SPECIFICATION"]):
                    total_excluded += 1
                    continue
                    
                # 4. Expand bounding box to surrounding callout block
                # Expand up to 40pt horiz, 15pt vert
                bx0, btop, bx1, bbot = wx0, wtop, wx1, wbot
                for w2 in words:
                    w2_x0, w2_top, w2_x1, w2_bot = w2["x0"], w2["top"], w2["x1"], w2["bottom"]
                    if (w2_x0 <= bx1 + 40 and w2_x1 >= bx0 - 40 and w2_top <= bbot + 15 and w2_bot >= btop - 15):
                        bx0 = min(bx0, w2_x0)
                        btop = min(btop, w2_top)
                        bx1 = max(bx1, w2_x1)
                        bbot = max(bbot, w2_bot)
                        
                boxed, desc = is_enclosed(bx0, btop, bx1, bbot, rects, lines, curves, page_w, page_h)
                
                if boxed:
                    page_boxed += 1
                    total_boxed += 1
                else:
                    page_unboxed += 1
                    total_unboxed += 1
                    phrase = " ".join([w2["text"] for w2 in words if abs(w2["top"] - wtop) <= 3 and abs(w2["x0"] - wx0) <= 150])
                    page_unboxed_details.append(f"\"{phrase}\" at ({wx0:.0f},{wtop:.0f})")
                    
            print(f"Page {pnum+1:02d}: Boxed={page_boxed}, Unboxed={page_unboxed}")
            if page_unboxed_details:
                for u in page_unboxed_details[:3]:
                    print(f"   Unboxed: {u}")
                    
        print(f"\nTOTAL {label}: Boxed={total_boxed}, Unboxed={total_unboxed}, Excluded={total_excluded}")

ga_scoped = ["ICNIRP ELEVATION", "ICNIRP PLAN", "TOWER PLAN", "ELEVATION", "CABIN LAYOUT", "SITE PLAN"]
dd_scoped = [
    "ACCESS PLAN", "LEASE PLAN", "SIGNAGE PLAN", "SITE PLAN", "ELEVATION",
    "PROPOSED SITE PLAN", "PROPOSED ELEVATION", "TOWER PLAN", "TOWER SPLAY PLAN",
    "FEEDER & FIBRE ROUTE PLAN", "CABIN LAYOUT", "ICNIRP PLAN", "ICNIRP ELEVATION",
    "RING HEADFRAME PLAN DETAIL", "RING HEADFRAME ELEVATION DETAIL",
    "GPS FIXING DETAIL", "AIRI CABINET DETAIL", "ERS MOUNTING DETAIL",
    "BOB FIXING DETAIL", "FEEDER BRACKET DETAIL", "POWER LIGHTNING PROTECTION"
]

test_file(ga_path, "GA FILE", ga_scoped)
test_file(dd_path, "DD FILE", dd_scoped)
