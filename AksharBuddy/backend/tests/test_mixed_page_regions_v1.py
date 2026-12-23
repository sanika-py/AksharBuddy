"""Step 07 tests for borderless tables, mixed pages, and word ownership."""

from __future__ import annotations

import unittest

from input_processing.structure_analyzer import analyze_structure, render_structure


def _w(text: str, left: int, top: int, *, width: int = 50, height: int = 18):
    return {
        "text": text,
        "left": left,
        "top": top,
        "width": width,
        "height": height,
        "confidence": 98.0,
        "lineKey": (1, 1, 1),
    }


class MixedPageAndBorderlessTableTests(unittest.TestCase):
    def test_heading_paragraph_table_footer_preserves_order_and_every_token_once(self):
        detections = [
            # Heading
            _w("RECEIPT", 30, 10, width=85),
            # Intro paragraph
            _w("Order", 30, 48, width=50),
            _w("summary", 90, 48, width=75),
            _w("below.", 175, 48, width=55),
            # Borderless table
            _w("Item", 30, 100, width=45),
            _w("Qty", 250, 100, width=35),
            _w("Price", 440, 100, width=50),
            _w("Dosa", 30, 140, width=45),
            _w("2", 250, 140, width=18),
            _w("₹160", 440, 140, width=45),
            _w("Idli", 30, 180, width=35),
            _w("1", 250, 180, width=18),
            _w("₹50", 440, 180, width=40),
            # Footer
            _w("Thank", 30, 250, width=55),
            _w("you.", 95, 250, width=35),
        ]
        doc = analyze_structure((340, 600), detections, None, "", pipeline="layout_v1")
        kinds = [b["type"] for b in doc["blocks"]]
        self.assertEqual(kinds, ["section", "table", "paragraph"])

        flat = render_structure(doc)
        for token in ["RECEIPT", "Order", "summary", "below.", "Dosa", "₹160", "Idli", "₹50", "Thank", "you."]:
            self.assertEqual(flat.count(token), 1, f"Expected '{token}' once in:\n{flat}")
        self.assertLess(flat.index("RECEIPT"), flat.index("Order summary below."))
        self.assertLess(flat.index("Order summary below."), flat.index("Item | Qty | Price"))
        self.assertLess(flat.index("Idli | 1 | ₹50"), flat.index("Thank you."))

    def test_two_independent_borderless_tables_on_same_page(self):
        detections = [
            # Table 1
            _w("Item", 30, 20),
            _w("Price", 320, 20),
            _w("Dosa", 30, 60),
            _w("₹80", 320, 60),
            _w("Idli", 30, 100),
            _w("₹50", 320, 100),
            # Table 2 (separated by gap)
            _w("Item", 30, 210),
            _w("Cost", 320, 210),
            _w("Tea", 30, 250),
            _w("₹20", 320, 250),
            _w("Coffee", 30, 290),
            _w("₹30", 320, 290),
        ]
        doc = analyze_structure((380, 500), detections, None, "", pipeline="layout_v1")
        tables = [b for b in doc["blocks"] if b["type"] == "table"]
        self.assertEqual(len(tables), 2)
        self.assertEqual(tables[0]["rows"], [["Dosa", "₹80"], ["Idli", "₹50"]])
        self.assertEqual(tables[1]["rows"], [["Tea", "₹20"], ["Coffee", "₹30"]])

    def test_borderless_comparison_table_with_missing_value(self):
        detections = [
            _w("Feature", 30, 20, width=70),
            _w("Basic", 240, 20, width=50),
            _w("Pro", 420, 20, width=40),
            _w("Offline", 30, 60, width=65),
            _w("Yes", 240, 60, width=35),
            _w("Yes", 420, 60, width=35),
            _w("Sync", 30, 100, width=45),
            _w("Yes", 420, 100, width=35),
        ]
        doc = analyze_structure((200, 540), detections, None, "", pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        table = doc["blocks"][0]
        self.assertEqual(table["type"], "table")
        self.assertEqual(table["headers"], ["Feature", "Basic", "Pro"])
        self.assertEqual(table["rows"], [["Offline", "Yes", "Yes"], ["Sync", "", "Yes"]])
        self.assertTrue(table["hasEmptyCells"])

    def test_multi_column_prose_with_full_width_heading_boundary(self):
        detections = [
            _w("DAILY", 30, 10, width=60),
            _w("NOTES", 100, 10, width=65),
            # Left column (x=30..240) & Right column (x=540..760)
            _w("Left", 30, 60, width=45),
            _w("one", 85, 60, width=35),
            _w("Right", 540, 60, width=50),
            _w("one", 600, 60, width=35),
            _w("Left", 30, 95, width=45),
            _w("two", 85, 95, width=35),
            _w("Right", 540, 95, width=50),
            _w("two", 600, 95, width=35),
            _w("Left", 30, 130, width=45),
            _w("three", 85, 130, width=50),
            _w("Right", 540, 130, width=50),
            _w("three", 600, 130, width=50),
        ]
        doc = analyze_structure((220, 820), detections, None, "", pipeline="layout_v1")
        self.assertEqual([b["type"] for b in doc["blocks"]], ["paragraph", "columns"])
        self.assertEqual(doc["blocks"][0]["text"], "DAILY NOTES")
        self.assertEqual(
            doc["blocks"][1]["columns"],
            [["Left one", "Left two", "Left three"], ["Right one", "Right two", "Right three"]],
        )

    def test_mixed_latin_devanagari_page_and_numbered_list_not_table(self):
        detections = [
            _w("1.", 30, 20, width=18),
            _w("Read", 58, 20, width=45),
            _w("carefully", 112, 20, width=75),
            _w("2.", 30, 55, width=18),
            _w("कृपया", 58, 55, width=50),
            _w("तपासा.", 118, 55, width=60),
        ]
        doc = analyze_structure((150, 400), detections, None, "", pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        self.assertEqual(doc["blocks"][0]["type"], "paragraph")
        self.assertIn("1. Read carefully", doc["blocks"][0]["text"])
        self.assertIn("2. कृपया तपासा.", doc["blocks"][0]["text"])


if __name__ == "__main__":
    unittest.main()
