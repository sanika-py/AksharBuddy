"""Step 06 tests for local ruled table detection, cell reconstruction, and retries."""

from __future__ import annotations

import unittest

import cv2
import numpy as np

from document_intelligence.ruled_table import (
    detect_local_grids,
    reconstruct_ruled_table_v1,
    retry_uncertain_cells,
)
from input_processing.structure_analyzer import analyze_structure, render_structure


def _w(text: str, left: int, top: int, *, width: int = 50, height: int = 18, conf: float = 98.0):
    return {
        "text": text,
        "left": left,
        "top": top,
        "width": width,
        "height": height,
        "confidence": conf,
        "lineKey": (1, 1, 1),
    }


def _draw_ruled_table_image(*, merged_top_row: bool = False, damaged_gap: bool = False) -> np.ndarray:
    """Draw a 3-column, 3-row ruled table inside a larger white page."""
    gray = np.full((420, 620), 255, dtype=np.uint8)
    x_lines = [50, 210, 390, 570]
    y_lines = [60, 120, 200, 280]

    for y in y_lines:
        cv2.line(gray, (x_lines[0], y), (x_lines[-1], y), 0, 2)
    for idx, x in enumerate(x_lines):
        if merged_top_row and idx in (1, 2):
            # Omit inner vertical rules in row 0 (merged full-width heading).
            cv2.line(gray, (x, y_lines[1]), (x, y_lines[-1]), 0, 2)
        else:
            cv2.line(gray, (x, y_lines[0]), (x, y_lines[-1]), 0, 2)
    if damaged_gap:
        # Erase a tiny 2px damage gap in a corner.
        gray[y_lines[1] - 1 : y_lines[1] + 2, x_lines[1] - 1 : x_lines[1] + 2] = 255
    return gray


class RuledTableV1Tests(unittest.TestCase):
    def test_detect_local_grids_finds_partial_page_table_and_rejects_underlines(self):
        # Standalone underlines / page decorations must be rejected.
        deco = np.full((300, 500), 255, dtype=np.uint8)
        cv2.line(deco, (40, 80), (460, 80), 0, 2)
        cv2.line(deco, (40, 160), (460, 160), 0, 2)
        cv2.line(deco, (40, 240), (460, 240), 0, 2)
        self.assertEqual(detect_local_grids(deco), [])

        # Real 3x3 ruled table with small damaged corner is detected locally.
        table_img = _draw_ruled_table_image(damaged_gap=True)
        grids = detect_local_grids(table_img)
        self.assertEqual(len(grids), 1)
        self.assertEqual(len(grids[0]["xLines"]), 4)
        self.assertEqual(len(grids[0]["yLines"]), 4)

    def test_three_column_table_blank_center_currency_devanagari_wrapped_and_footer(self):
        grid = {"xLines": [50, 210, 390, 570], "yLines": [60, 120, 200, 280]}
        detections = [
            # Headers
            _w("Item", 70, 80),
            _w("Notes", 230, 80),
            _w("Amount", 410, 80, width=70),
            # Row 1: blank center cell + currency ₹1,250.50
            _w("Course", 70, 145, width=60),
            _w("Fee", 140, 145, width=40),
            _w("₹1,250.50", 410, 145, width=90),
            # Row 2: wrapped multiline notes + १५%
            _w("Discount", 70, 220, width=75),
            _w("Early", 230, 215, width=45),
            _w("bird", 285, 215, width=40),
            _w("offer", 230, 245, width=45),
            _w("१५%", 410, 225, width=45),
            # Paragraph below table (must remain unchanged and ordered)
            _w("Payment", 50, 320, width=70),
            _w("due", 130, 320, width=35),
            _w("Friday.", 175, 320, width=60),
        ]

        doc = analyze_structure((420, 620), detections, grid, "", pipeline="layout_v1")
        self.assertEqual(len(doc["blocks"]), 2)
        table = doc["blocks"][0]
        self.assertEqual(table["type"], "table")
        self.assertEqual(table["headers"], ["Item", "Notes", "Amount"])
        self.assertEqual(
            table["rows"],
            [
                ["Course Fee", "", "₹1,250.50"],
                ["Discount", "Early bird offer", "१५%"],
            ],
        )
        self.assertEqual(table["columnCount"], 3)
        self.assertTrue(table["hasEmptyCells"])

        footer = doc["blocks"][1]
        self.assertEqual(footer, {"type": "paragraph", "text": "Payment due Friday."})

        flat = render_structure(doc)
        self.assertIn("Course Fee |  | ₹1,250.50", flat)
        self.assertIn("Discount | Early bird offer | १५%", flat)
        self.assertTrue(flat.endswith("Payment due Friday."))

    def test_merged_heading_row_preserved_once_without_shifting_columns(self):
        gray = _draw_ruled_table_image(merged_top_row=True)
        grids = detect_local_grids(gray)
        self.assertEqual(len(grids), 1)
        grid = grids[0]

        detections = [
            # Merged full-width heading in row 0
            _w("FEE", 240, 80, width=40),
            _w("SUMMARY", 290, 80, width=85),
            # Real headers in row 1
            _w("Item", 70, 150),
            _w("Notes", 230, 150),
            _w("Price", 410, 150),
            # Data row in row 2
            _w("Books", 70, 230),
            _w("₹500", 410, 230),
        ]
        doc = reconstruct_ruled_table_v1(detections, grid)
        self.assertIsNotNone(doc)
        assert doc is not None
        self.assertEqual(len(doc["blocks"]), 2)
        self.assertEqual(doc["blocks"][0], {"type": "paragraph", "text": "FEE SUMMARY"})
        table = doc["blocks"][1]
        self.assertEqual(table["type"], "table")
        self.assertEqual(table["headers"], ["Item", "Notes", "Price"])
        self.assertEqual(table["rows"], [["Books", "", "₹500"]])

    def test_headerless_data_grid_never_fabricates_headers_or_drops_row0(self):
        grid = {"xLines": [50, 250, 450], "yLines": [60, 120, 180]}
        detections = [
            _w("Dosa", 70, 80),
            _w("₹80.00", 280, 80),
            _w("Idli", 70, 140),
            _w("₹50.00", 280, 140),
        ]
        doc = reconstruct_ruled_table_v1(detections, grid)
        self.assertIsNotNone(doc)
        assert doc is not None
        self.assertEqual(doc["blocks"][0]["type"], "paragraph")
        self.assertIn("Dosa | ₹80.00", doc["blocks"][0]["text"])
        self.assertIn("Idli | ₹50.00", doc["blocks"][0]["text"])

    def test_selective_cell_retry_recovers_missed_ink_cell_and_skips_empty_cells(self):
        gray = _draw_ruled_table_image()
        # Draw ink ONLY inside cell (row=1, col=2) so col=1 stays truly empty!
        cv2.rectangle(gray, (430, 145), (520, 175), 0, -1)
        grid = detect_local_grids(gray)[0]
        first_pass = [
            _w("Item", 70, 80),
            _w("Notes", 230, 80),
            _w("Price", 410, 80),
            _w("Dosa", 70, 150),
        ]
        calls = []

        def fake_cell_ocr(crop, lang, psm, timeout):
            calls.append(psm)
            return [{"text": "₹80", "left": 8, "top": 8, "width": 40, "height": 18, "confidence": 94.0}]

        updated, attempted = retry_uncertain_cells(
            gray,
            grid,
            first_pass,
            "en",
            recognize_crop_fn=fake_cell_ocr,
            max_crops=8,
        )
        self.assertEqual(attempted, 1)
        self.assertIn(calls[0], (6, 7, 8))
        doc = reconstruct_ruled_table_v1(updated, grid)
        assert doc is not None
        table = doc["blocks"][0]
        self.assertEqual(table["rows"][0], ["Dosa", "", "₹80"])


if __name__ == "__main__":
    unittest.main()
