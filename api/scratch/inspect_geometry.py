import pdfplumber
import fitz
from pathlib import Path

ga_path = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
dd_path = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"

def analyze_file(path, label):
    print(f"==================================================")
    print(f"ANALYZING {label}: {Path(path).name}")
    print(f"==================================================")
    with pdfplumber.open(path) as pdf:
        for pnum, page in enumerate(pdf.pages):
            words = page.extract_words()
            rects = page.rects
            lines = page.lines
            curves = page.curves
            
            # Find phrases / words
            unboxed_samples = []
            boxed_samples = []
            
            for w in words:
                text_clean = w["text"].upper().strip(".,;:()[]{}")
                if text_clean in ["PROPOSED", "UPGRADE", "INSTALLED", "REMOVED", "REMOVE", "INSTALL"]:
                    x0, top, x1, bot = w["x0"], w["top"], w["x1"], w["bottom"]
                    
                    # Title block check
                    if x0 >= page.width * 0.85 or (x0 >= page.width * 0.5 and top >= page.height * 0.6):
                        continue
                    
                    # Check enclosing rects
                    enclosed_rect = [r for r in rects if r["x0"] <= x0 + 10 and r["x1"] >= x1 - 10 and r["top"] <= top + 10 and r["bottom"] >= bot - 10]
                    # Check enclosing lines (surrounding box)
                    horiz_above = [l for l in lines if abs(l["top"] - l["bottom"]) <= 2 and l["x0"] <= x0 + 10 and l["x1"] >= x1 - 10 and l["top"] <= top + 10 and l["top"] >= top - 25]
                    horiz_below = [l for l in lines if abs(l["top"] - l["bottom"]) <= 2 and l["x0"] <= x0 + 10 and l["x1"] >= x1 - 10 and l["bottom"] >= bot - 10 and l["bottom"] <= bot + 25]
                    vert_left = [l for l in lines if abs(l["x0"] - l["x1"]) <= 2 and l["top"] <= top + 10 and l["bottom"] >= bot - 10 and l["x0"] <= x0 + 10 and l["x0"] >= x0 - 25]
                    vert_right = [l for l in lines if abs(l["x0"] - l["x1"]) <= 2 and l["top"] <= top + 10 and l["bottom"] >= bot - 10 and l["x1"] >= x1 - 10 and l["x1"] <= x1 + 25]
                    
                    is_line_boxed = bool(horiz_above and horiz_below and vert_left and vert_right)
                    
                    # Also check curves (polylines/rectangles drawn as paths/curves)
                    surrounding_curves = [c for c in curves if c["x0"] <= x0 + 10 and c["x1"] >= x1 - 10 and c["top"] <= top + 10 and c["bottom"] >= bot - 10]

                    is_boxed = bool(enclosed_rect or is_line_boxed or surrounding_curves)
                    
                    # Look for surrounding sentence/phrase context
                    same_line_words = [w2["text"] for w2 in words if abs(w2["top"] - top) <= 3 and abs(w2["x0"] - x0) <= 200]
                    phrase = " ".join(same_line_words)
                    
                    sample_info = f"'{w['text']}' in \"{phrase}\" at ({x0:.0f},{top:.0f}) | rects={len(enclosed_rect)}, line_boxed={is_line_boxed}, curves={len(surrounding_curves)}"
                    if is_boxed:
                        boxed_samples.append(sample_info)
                    else:
                        unboxed_samples.append(sample_info)
            
            if unboxed_samples or boxed_samples:
                print(f"\n--- PAGE {pnum+1} (Total words: {len(words)}, Rects: {len(rects)}, Lines: {len(lines)}, Curves: {len(curves)}) ---")
                if boxed_samples:
                    print(f"  [BOXED ({len(boxed_samples)})]:")
                    for b in boxed_samples[:3]:
                        print(f"    + {b}")
                if unboxed_samples:
                    print(f"  [UNBOXED ({len(unboxed_samples)})]:")
                    for u in unboxed_samples[:5]:
                        print(f"    - {u}")

analyze_file(ga_path, "GA FILE")
analyze_file(dd_path, "DD FILE")
