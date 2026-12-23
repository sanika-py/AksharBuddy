"""Step 02 deterministic failure reproduction tests for offline OCR layout.

Separates recognition from reconstruction. Intentionally includes normal
regression assertions that currently FAIL against the legacy analyzer (notably
the Dosa ₹80 / Idli ₹50 / Poha ₹40 midpoint-split menu defect, Devanagari
prices, missing-heading menu, quantity/discount disambiguation, and mixed
heading+table+footer pages) so subsequent steps turn them green.
"""

from __future__ import annotations

import io
from pathlib import Path
import shutil
import unittest

import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont
from werkzeug.datastructures import FileStorage

from input_processing.pdf_processor import process_pdf
from input_processing.structure_analyzer import analyze_structure, render_structure
from modules import ocr as local_ocr


def _word(text: str, left: int, top: int, row_index: int, *, width: int = 70, height: int = 20, conf: float = 99.0):
    return {
        "text": text,
        "left": left,
        "top": top,
        "width": width,
        "height": height,
        "confidence": conf,
        "lineKey": (1, 1, row_index),
    }


def _load_verified_latin_font(size: int = 24):
    for candidate in (
        Path(r"C:\Windows\Fonts\arial.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ):
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def _make_synthetic_menu_image() -> Image.Image:
    """Create a clean high-contrast synthetic menu image with verified glyphs."""
    img = Image.new("RGB", (900, 320), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = _load_verified_latin_font(26)
    draw.text((40, 25), "SNACKS", fill=(0, 0, 0), font=font)
    rows = [
        ("Dosa", "Rs. 80", 90),
        ("Idli", "Rs. 50", 150),
        ("Poha", "Rs. 40", 210),
    ]
    for name, price, y in rows:
        draw.text((40, y), name, fill=(0, 0, 0), font=font)
        draw.text((700, y), price, fill=(0, 0, 0), font=font)
    return img


def _make_two_page_pdf_bytes() -> tuple[bytes, str, str]:
    page1_truth = "SNACKS\nDosa - Rs. 80\nIdli - Rs. 50"
    page2_truth = "All snacks are prepared fresh daily between 8 AM and 11 AM."
    doc = fitz.open()
    p1 = doc.new_page(width=500, height=300)
    p1.insert_text((40, 60), page1_truth, fontsize=14)
    p2 = doc.new_page(width=500, height=300)
    p2.insert_text((40, 60), page2_truth, fontsize=14)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes, page1_truth, page2_truth


class MenuReconstructionReproTests(unittest.TestCase):
    """First milestone and menu layout edge cases (pure box reconstruction)."""

    def test_milestone_single_panel_menu_dosa_idli_poha(self):
        # Exact Step 02 specification:
        # image_shape=(500, 1000), grid=None, heading SNACKS at (30, 0),
        # Dosa/Idli/Poha at x=30 and ₹80/₹50/₹40 at x=800 on y=50, 100, 150.
        detections = [
            _word("SNACKS", 30, 0, 1),
            _word("Dosa", 30, 50, 2),
            _word("₹80", 800, 50, 2),
            _word("Idli", 30, 100, 3),
            _word("₹50", 800, 100, 3),
            _word("Poha", 30, 150, 4),
            _word("₹40", 800, 150, 4),
        ]
        rendered_text = "SNACKS\nDosa  ₹80\nIdli  ₹50\nPoha  ₹40"
        doc = analyze_structure((500, 1000), detections, None, rendered_text, pipeline="layout_v1")

        self.assertEqual(doc["type"], "document")
        self.assertEqual(len(doc["blocks"]), 1, f"Expected 1 menu_section, got: {doc['blocks']}")
        section = doc["blocks"][0]
        self.assertEqual(section["type"], "menu_section")
        self.assertEqual(section["title"], "SNACKS")
        self.assertEqual(
            section["items"],
            [
                {"name": "Dosa", "description": "", "price": "₹80"},
                {"name": "Idli", "description": "", "price": "₹50"},
                {"name": "Poha", "description": "", "price": "₹40"},
            ],
        )

    def test_two_genuine_menu_panels(self):
        detections = [
            # Left panel (x=30..360)
            _word("SNACKS", 30, 0, 1),
            _word("Dosa", 30, 50, 2),
            _word("₹80", 340, 50, 2),
            _word("Idli", 30, 100, 3),
            _word("₹50", 340, 100, 3),
            # Right panel (x=540..880)
            _word("DRINKS", 540, 0, 4),
            _word("Tea", 540, 50, 5),
            _word("₹20", 860, 50, 5),
            _word("Coffee", 540, 100, 6),
            _word("₹30", 860, 100, 6),
        ]
        rendered_text = "SNACKS  DRINKS\nDosa  ₹80  Tea  ₹20\nIdli  ₹50  Coffee  ₹30"
        doc = analyze_structure((500, 1000), detections, None, rendered_text, pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 2)
        self.assertEqual(doc["blocks"][0]["type"], "menu_section")
        self.assertEqual(doc["blocks"][0]["title"], "SNACKS")
        self.assertEqual(
            [(i["name"], i["price"]) for i in doc["blocks"][0]["items"]],
            [("Dosa", "₹80"), ("Idli", "₹50")],
        )
        self.assertEqual(doc["blocks"][1]["type"], "menu_section")
        self.assertEqual(doc["blocks"][1]["title"], "DRINKS")
        self.assertEqual(
            [(i["name"], i["price"]) for i in doc["blocks"][1]["items"]],
            [("Tea", "₹20"), ("Coffee", "₹30")],
        )

    def test_single_item_menu(self):
        detections = [
            _word("SPECIAL", 30, 0, 1),
            _word("Thali", 30, 50, 2),
            _word("₹150", 800, 50, 2),
        ]
        doc = analyze_structure((300, 1000), detections, None, "SPECIAL\nThali  ₹150", pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        self.assertEqual(doc["blocks"][0]["type"], "menu_section")
        self.assertEqual(
            doc["blocks"][0]["items"],
            [{"name": "Thali", "description": "", "price": "₹150"}],
        )

    def test_missing_heading_menu(self):
        detections = [
            _word("Dosa", 30, 50, 1),
            _word("₹80", 800, 50, 1),
            _word("Idli", 30, 100, 2),
            _word("₹50", 800, 100, 2),
        ]
        doc = analyze_structure((300, 1000), detections, None, "Dosa  ₹80\nIdli  ₹50", pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        self.assertEqual(doc["blocks"][0]["type"], "menu_section")
        self.assertEqual(
            [(i["name"], i["price"]) for i in doc["blocks"][0]["items"]],
            [("Dosa", "₹80"), ("Idli", "₹50")],
        )

    def test_wrapped_description_under_menu_item(self):
        detections = [
            _word("SNACKS", 30, 0, 1),
            _word("Masala", 30, 50, 2),
            _word("Dosa", 110, 50, 2),
            _word("₹90", 800, 50, 2),
            _word("Served", 50, 82, 3),
            _word("with", 130, 82, 3),
            _word("sambar", 210, 82, 3),
            _word("and", 50, 110, 4),
            _word("chutney", 130, 110, 4),
            _word("Idli", 30, 165, 5),
            _word("₹50", 800, 165, 5),
        ]
        rendered = "SNACKS\nMasala Dosa  ₹90\nServed with sambar\nand chutney\nIdli  ₹50"
        doc = analyze_structure((400, 1000), detections, None, rendered, pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        self.assertEqual(doc["blocks"][0]["type"], "menu_section")
        items = doc["blocks"][0]["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["name"], "Masala Dosa")
        self.assertEqual(items[0]["price"], "₹90")
        self.assertEqual(items[0]["description"], "Served with sambar and chutney")
        self.assertEqual(items[1]["name"], "Idli")
        self.assertEqual(items[1]["price"], "₹50")

    def test_quantity_250_ml_not_misread_as_price(self):
        detections = [
            _word("DRINKS", 30, 0, 1),
            _word("Mango", 30, 50, 2),
            _word("Juice", 110, 50, 2),
            _word("250", 190, 50, 2),
            _word("ml", 270, 50, 2),
            _word("₹60", 800, 50, 2),
            _word("Lassi", 30, 100, 3),
            _word("250", 110, 100, 3),
            _word("ml", 190, 100, 3),
            _word("₹70", 800, 100, 3),
        ]
        rendered = "DRINKS\nMango Juice 250 ml  ₹60\nLassi 250 ml  ₹70"
        doc = analyze_structure((300, 1000), detections, None, rendered, pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        self.assertEqual(doc["blocks"][0]["type"], "menu_section")
        self.assertEqual(
            [(i["name"], i["price"]) for i in doc["blocks"][0]["items"]],
            [("Mango Juice 250 ml", "₹60"), ("Lassi 250 ml", "₹70")],
        )

    def test_discounted_price_excludes_percentage_discount(self):
        detections = [
            _word("OFFERS", 30, 0, 1),
            _word("Combo", 30, 50, 2),
            _word("20%", 110, 50, 2),
            _word("off", 190, 50, 2),
            _word("₹120", 800, 50, 2),
            _word("Family", 30, 100, 3),
            _word("10%", 110, 100, 3),
            _word("off", 190, 100, 3),
            _word("₹250", 800, 100, 3),
        ]
        rendered = "OFFERS\nCombo 20% off  ₹120\nFamily 10% off  ₹250"
        doc = analyze_structure((300, 1000), detections, None, rendered, pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        self.assertEqual(doc["blocks"][0]["type"], "menu_section")
        self.assertEqual(
            [(i["name"], i["price"]) for i in doc["blocks"][0]["items"]],
            [("Combo 20% off", "₹120"), ("Family 10% off", "₹250")],
        )

    def test_hindi_and_marathi_digits_in_menu(self):
        detections = [
            _word("नाश्ता", 30, 0, 1, width=90, height=26),
            _word("पोहे", 30, 50, 2),
            _word("₹४०", 800, 50, 2),
            _word("डोसा", 30, 100, 3),
            _word("₹१५०", 800, 100, 3),
            _word("थाली", 30, 150, 4),
            _word("१५०", 720, 150, 4),
            _word("रुपये", 800, 150, 4),
        ]
        rendered = "नाश्ता\nपोहे  ₹४०\nडोसा  ₹१५०\nथाली  १५० रुपये"
        doc = analyze_structure((400, 1000), detections, None, rendered, pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        self.assertEqual(doc["blocks"][0]["type"], "menu_section")
        self.assertEqual(
            [(i["name"], i["price"]) for i in doc["blocks"][0]["items"]],
            [("पोहे", "₹४०"), ("डोसा", "₹१५०"), ("थाली", "१५० रुपये")],
        )


class ProseTableAndMixedPageReproTests(unittest.TestCase):
    def test_paragraph_containing_years_stays_paragraph(self):
        detections = [
            _word("In", 30, 40, 1, width=25),
            _word("2024", 65, 40, 1, width=45),
            _word("and", 120, 40, 1, width=35),
            _word("2025,", 165, 40, 1, width=50),
            _word("the", 225, 40, 1, width=35),
            _word("school", 270, 40, 1, width=65),
            _word("held", 345, 40, 1, width=45),
            _word("events.", 400, 40, 1, width=70),
        ]
        rendered = "In 2024 and 2025, the school held events."
        doc = analyze_structure((300, 800), detections, None, rendered)
        self.assertEqual(doc["blocks"], [{"type": "paragraph", "text": rendered}])

    def test_bordered_grid_with_blank_middle_cell(self):
        detections = [
            _word("Item", 20, 10, 1, width=45),
            _word("Notes", 140, 10, 1, width=55),
            _word("Price", 260, 10, 1, width=50),
            _word("Dosa", 20, 60, 2, width=45),
            _word("₹80", 260, 60, 2, width=40),
        ]
        grid = {"xLines": [0, 120, 240, 360], "yLines": [0, 45, 95]}
        doc = analyze_structure((120, 380), detections, grid, "Item Notes Price\nDosa ₹80")
        self.assertEqual(len(doc["blocks"]), 1)
        table = doc["blocks"][0]
        self.assertEqual(table["type"], "table")
        self.assertEqual(table["headers"], ["Item", "Notes", "Price"])
        self.assertEqual(table["rows"], [["Dosa", "", "₹80"]])
        self.assertTrue(table["hasEmptyCells"])

    def test_borderless_table_rows_and_order(self):
        detections = [
            _word("Item", 30, 20, 1, width=50),
            _word("Qty", 250, 20, 1, width=40),
            _word("Price", 450, 20, 1, width=55),
            _word("Dosa", 30, 65, 2, width=50),
            _word("2", 250, 65, 2, width=20),
            _word("₹160", 450, 65, 2, width=50),
            _word("Idli", 30, 110, 3, width=45),
            _word("1", 250, 110, 3, width=20),
            _word("₹50", 450, 110, 3, width=45),
        ]
        rendered = "Item  Qty  Price\nDosa  2  ₹160\nIdli  1  ₹50"
        doc = analyze_structure((250, 600), detections, None, rendered)
        self.assertEqual(len(doc["blocks"]), 1)
        table = doc["blocks"][0]
        self.assertEqual(table["type"], "table")
        self.assertEqual(table["headers"], ["Item", "Qty", "Price"])
        self.assertEqual(table["rows"], [["Dosa", "2", "₹160"], ["Idli", "1", "₹50"]])

    def test_heading_followed_by_table_and_footer_preserves_all_regions(self):
        detections = [
            # Heading above table
            _word("INVOICE", 30, 10, 1, width=85),
            # Borderless table in middle
            _word("Item", 30, 70, 2, width=50),
            _word("Qty", 250, 70, 2, width=40),
            _word("Price", 450, 70, 2, width=55),
            _word("Dosa", 30, 115, 3, width=50),
            _word("2", 250, 115, 3, width=20),
            _word("₹160", 450, 115, 3, width=50),
            _word("Idli", 30, 160, 4, width=45),
            _word("1", 250, 160, 4, width=20),
            _word("₹50", 450, 160, 4, width=45),
            # Footer below table
            _word("Thank", 30, 260, 5, width=60),
            _word("you", 100, 260, 5, width=40),
            _word("for", 150, 260, 5, width=30),
            _word("visiting.", 190, 260, 5, width=75),
        ]
        rendered = "INVOICE\nItem  Qty  Price\nDosa  2  ₹160\nIdli  1  ₹50\nThank you for visiting."
        doc = analyze_structure((350, 600), detections, None, rendered, pipeline="layout_v1")
        flat = render_structure(doc)
        self.assertIn("INVOICE", flat)
        self.assertIn("Dosa | 2 | ₹160", flat)
        self.assertIn("Thank you for visiting.", flat)
        self.assertLess(flat.index("INVOICE"), flat.index("Dosa"))
        self.assertLess(flat.index("Idli"), flat.index("Thank you for visiting."))


class EndToEndSyntheticFixtureTests(unittest.TestCase):
    def test_two_page_pdf_fixture_preserves_source_truth_order(self):
        pdf_bytes, p1_truth, p2_truth = _make_two_page_pdf_bytes()
        upload = FileStorage(io.BytesIO(pdf_bytes), filename="two_page_fixture.pdf")
        result = process_pdf(upload, language="en")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["sourceType"], "pdf")
        self.assertEqual(result["ocrMetadata"]["nativePages"], 2)
        self.assertIn("Dosa - Rs. 80", result["extractedText"])
        self.assertIn(p2_truth, result["extractedText"])
        self.assertLess(
            result["extractedText"].index("SNACKS"),
            result["extractedText"].index(p2_truth),
        )

    @unittest.skipUnless(
        shutil.which("tesseract") is not None,
        "Tesseract executable is not installed on PATH; live image recognition skipped.",
    )
    def test_synthetic_menu_image_end_to_end_recognition(self):
        image = _make_synthetic_menu_image()
        doc = local_ocr.extract_document(image, language="en")
        self.assertIn("SNACKS", doc["text"])
        self.assertIn("Dosa", doc["text"])
        self.assertIn("80", doc["text"])


if __name__ == "__main__":
    unittest.main()
