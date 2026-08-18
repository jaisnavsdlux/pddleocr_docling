import pdfplumber

dd_path = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"

with pdfplumber.open(dd_path) as pdf:
    p10 = pdf.pages[9]
    print("Page 10 Rectangles:")
    for r in p10.rects:
        print(f"  Rect: ({r['x0']:.1f}, {r['top']:.1f}) -> ({r['x1']:.1f}, {r['bottom']:.1f}) w={r['width']:.1f} h={r['height']:.1f}")
    
    print("\nPage 10 Words with REMOVED / PROPOSED / INSTALLED:")
    for w in p10.extract_words():
        if any(k in w["text"].upper() for k in ["REMOVED", "PROPOSED", "INSTALLED", "UPGRADE"]):
            print(f"  Word: '{w['text']}' at ({w['x0']:.1f}, {w['top']:.1f}) -> ({w['x1']:.1f}, {w['bottom']:.1f})")
