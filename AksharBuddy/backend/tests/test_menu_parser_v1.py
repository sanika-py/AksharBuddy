"""Step 04 tests for layout_v1 menu parser: currency formats, Half/Full tables, and legacy vs v1 diff."""

from __future__ import annotations

import unittest

from input_processing.structure_analyzer import analyze_structure


def _w(text: str, left: int, top: int, row: int, *, width: int = 70, height: int = 20):
    return {
        "text": text,
        "left": left,
        "top": top,
        "width": width,
        "height": height,
        "confidence": 99.0,
        "lineKey": (1, 1, row),
    }


class MenuParserV1Tests(unittest.TestCase):
    def test_legacy_vs_layout_v1_before_after_on_identical_dosa_boxes(self):
        detections = [
            _w("SNACKS", 30, 0, 1),
            _w("Dosa", 30, 50, 2),
            _w("₹80", 800, 50, 2),
            _w("Idli", 30, 100, 3),
            _w("₹50", 800, 100, 3),
            _w("Poha", 30, 150, 4),
            _w("₹40", 800, 150, 4),
        ]
        rendered = "SNACKS\nDosa  ₹80\nIdli  ₹50\nPoha  ₹40"
        legacy_doc = analyze_structure((500, 1000), detections, None, rendered, pipeline="legacy")
        v1_doc = analyze_structure((500, 1000), detections, None, rendered, pipeline="layout_v1")

        # Legacy still exhibits midpoint split (preserved for rollback parity).
        self.assertEqual(len(legacy_doc["blocks"]), 2)
        # layout_v1 produces exact 1 section, 3 ordered pairs, no description, no price-only items.
        self.assertEqual(len(v1_doc["blocks"]), 1)
        self.assertEqual(
            v1_doc["blocks"][0],
            {
                "type": "menu_section",
                "title": "SNACKS",
                "items": [
                    {"name": "Dosa", "description": "", "price": "₹80"},
                    {"name": "Idli", "description": "", "price": "₹50"},
                    {"name": "Poha", "description": "", "price": "₹40"},
                ],
            },
        )

    def test_currency_variants_preserve_original_glyphs(self):
        detections = [
            _w("MAIN", 30, 0, 1),
            _w("Paneer", 30, 50, 2),
            _w("₹", 740, 50, 2, width=18),
            _w("150/-", 770, 50, 2),
            _w("Dal", 30, 100, 3),
            _w("Rs.", 740, 100, 3, width=32),
            _w("120", 785, 100, 3),
            _w("Roti", 30, 150, 4),
            _w("INR", 740, 150, 4, width=38),
            _w("40", 790, 150, 4),
        ]
        doc = analyze_structure((400, 1000), detections, None, "", pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        self.assertEqual(
            [(i["name"], i["price"]) for i in doc["blocks"][0]["items"]],
            [
                ("Paneer", "₹ 150/-"),
                ("Dal", "Rs. 120"),
                ("Roti", "INR 40"),
            ],
        )

    def test_half_full_size_headings_emit_existing_table_schema(self):
        detections = [
            _w("Biryani", 30, 10, 1),
            _w("Half", 500, 10, 1),
            _w("Full", 760, 10, 1),
            _w("Veg", 30, 60, 2),
            _w("Biryani", 110, 60, 2),
            _w("₹120", 500, 60, 2),
            _w("₹220", 760, 60, 2),
            _w("Paneer", 30, 110, 3),
            _w("Biryani", 110, 110, 3),
            _w("₹150", 500, 110, 3),
            _w("₹260", 760, 110, 3),
        ]
        doc = analyze_structure((300, 1000), detections, None, "", pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 1)
        table = doc["blocks"][0]
        self.assertEqual(table["type"], "table")
        self.assertEqual(table["headers"], ["Item", "Half", "Full"])
        self.assertEqual(
            table["rows"],
            [
                ["Veg Biryani", "₹120", "₹220"],
                ["Paneer Biryani", "₹150", "₹260"],
            ],
        )
        self.assertEqual(table["columnCount"], 3)
        self.assertFalse(table["hasEmptyCells"])


if __name__ == "__main__":
    unittest.main()
