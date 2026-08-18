import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from stage1_ingestion import ingest_pdf_stream_a
from stage4_geometry import run_stage4_geometry

ga_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
ga_pages = ingest_pdf_stream_a(ga_pdf, dpi_low=72, dpi_high=150)
geo_res = run_stage4_geometry(ga_pages, is_ga_file=True)

print("UNBOXED ITEMS IN GA:")
for a in geo_res["all_annotations"]:
    if a.is_boxed is False:
        print(f"  Unboxed: '{a.tag}' at ({a.bbox.x0:.1f}, {a.bbox.top:.1f}, {a.bbox.x1:.1f}, {a.bbox.bottom:.1f})")
