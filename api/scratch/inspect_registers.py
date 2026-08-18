import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from stage1_ingestion import ingest_pdf_stream_a
from stage3_tables import run_stage3_tables
from stage6_dom_index import assemble_dom_page, _extract_sheet_metadata
from dom_schema import ParsedDrawingPackage, ExtractedTable

ga_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_MD001_BTEE_EEVS_GA_A.pdf"
dd_pdf = r"c:\Users\Dlux-user\OneDrive - DLUX TECH PRIVATE LIMITED\Desktop\ui\strelza_ui\api\projects\COL.MOD.UK.0009210 -BT WHITEHEAD (M)\proposed_dwg\UKAN000050_ANT229_10023_NA_G0002_BTEE_EEVS_DD_B.pdf"

print("Ingesting GA & DD...")
ga_pages = ingest_pdf_stream_a(ga_pdf, dpi_low=72, dpi_high=150)
dd_pages = ingest_pdf_stream_a(dd_pdf, dpi_low=72, dpi_high=150)

# Check Page 1 of GA and DD text for drawing register
print("\n--- GA Page 1 Text (first 500 chars) ---")
print(ga_pages[0]["raw_text"][:500])

print("\n--- DD Page 1 Text (first 500 chars) ---")
print(dd_pages[0]["raw_text"][:500])
