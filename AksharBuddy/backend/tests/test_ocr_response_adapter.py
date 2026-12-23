"""Deterministic fixture tests for Phase 5 OCR response adapter & structure fidelity."""

from __future__ import annotations

import io
import unittest

from PIL import Image, ImageDraw

from ocr_providers import (
    OCRSpaceRawResponse,
    PreparedImage,
    adapt_ocrspace_response,
    normalize_overlay_detections,
    parse_engine3_markdown,
)


def _prepared_blank(width: int = 500, height: int = 300) -> PreparedImage:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color="white").save(buf, format="PNG")
    data = buf.getvalue()
    return PreparedImage(
        data=data,
        filename="page.png",
        content_type="image/png",
        submitted_format="PNG",
        submitted_width=width,
        submitted_height=height,
        original_format="PNG",
        original_width=width,
        original_height=height,
        size_bytes=len(data),
    )


def _prepared_grid_table(width: int = 500, height: int = 200) -> PreparedImage:
    img = Image.new("RGB", (width, height), color="white")
    draw = ImageDraw.Draw(img)
    x_lines = [20, 180, 320, 480]
    y_lines = [20, 75, 130, 185]
    for x in x_lines:
        draw.line([(x, y_lines[0]), (x, y_lines[-1])], fill="black", width=3)
    for y in y_lines:
        draw.line([(x_lines[0], y), (x_lines[-1], y)], fill="black", width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()
    return PreparedImage(
        data=data,
        filename="table.png",
        content_type="image/png",
        submitted_format="PNG",
        submitted_width=width,
        submitted_height=height,
        original_format="PNG",
        original_width=width,
        original_height=height,
        size_bytes=len(data),
    )


def _overlay_from_lines(lines: list[list[tuple[str, int, int, int, int]]]) -> dict:
    return {
        "HasOverlay": True,
        "Lines": [
            {
                "Words": [
                    {
                        "WordText": text,
                        "Left": left,
                        "Top": top,
                        "Width": width,
                        "Height": height,
                    }
                    for text, left, top, width, height in words
                ]
            }
            for words in lines
        ],
    }


class Engine2ResponseAdapterTests(unittest.TestCase):
    def test_multilingual_and_mixed_script_preserves_words_and_never_fabricates_confidence(self):
        cases = [
            (
                "en",
                "Mira visited Pune on 14 March 2026.\r\nDo not move 12 boxes.",
                [
                    [("Mira", 20, 20, 40, 18), ("visited", 68, 20, 52, 18), ("Pune", 128, 20, 40, 18), ("on", 176, 20, 20, 18), ("14", 204, 20, 20, 18), ("March", 232, 20, 50, 18), ("2026.", 290, 20, 45, 18)],
                    [("Do", 20, 60, 22, 18), ("not", 50, 60, 28, 18), ("move", 86, 60, 42, 18), ("12", 136, 60, 20, 18), ("boxes.", 164, 60, 52, 18)],
                ],
            ),
            (
                "hi",
                "रीमा के पास 12 किताबें हैं।",
                [
                    [("रीमा", 20, 20, 42, 20), ("के", 70, 20, 20, 20), ("पास", 98, 20, 32, 20), ("12", 138, 20, 22, 20), ("किताबें", 168, 20, 62, 20), ("हैं।", 238, 20, 26, 20)],
                ],
            ),
            (
                "mr+en",
                "नीनाकडे ₹150 आणि 3 Notebooks आहेत.",
                [
                    [("नीनाकडे", 20, 20, 72, 20), ("₹150", 100, 20, 42, 20), ("आणि", 150, 20, 40, 20), ("3", 198, 20, 14, 20), ("Notebooks", 220, 20, 90, 20), ("आहेत.", 318, 20, 48, 20)],
                ],
            ),
        ]
        prep = _prepared_blank(500, 200)
        for label, raw_text, lines in cases:
            with self.subTest(case=label):
                raw = OCRSpaceRawResponse(
                    parsed_text=raw_text,
                    text_overlay=_overlay_from_lines(lines),
                    engine="2",
                    prepared_image=prep,
                )
                result = adapt_ocrspace_response(raw)
                self.assertEqual(result.provider, "ocrspace")
                self.assertEqual(result.engine, "engine2")
                self.assertEqual(result.raw_text, raw_text)
                self.assertTrue(all(d["confidence"] is None for d in result.detections))
                self.assertEqual(result.structure["type"], "document")
                self.assertEqual(result.warnings, [])
                for token in raw_text.replace("\r\n", " ").split():
                    self.assertIn(token, result.text)

    def test_bordered_table_with_empty_cell_uses_submitted_image_grid(self):
        prep = _prepared_grid_table(500, 200)
        overlay = _overlay_from_lines([
            [("Item", 40, 38, 45, 18), ("Qty", 200, 38, 35, 18), ("Price", 350, 38, 48, 18)],
            [("Books", 40, 95, 55, 18), ("2", 200, 95, 14, 18), ("₹120", 350, 95, 45, 18)],
            [("Pens", 40, 150, 45, 18), ("5", 200, 150, 14, 18)],  # Empty Price cell
        ])
        raw = OCRSpaceRawResponse(
            parsed_text="Item\r\nQty\r\nPrice\r\nBooks\r\n2\r\n₹120\r\nPens\r\n5\r\n",
            text_overlay=overlay,
            engine="2",
            prepared_image=prep,
        )
        result = adapt_ocrspace_response(raw)
        block = result.structure["blocks"][0]
        self.assertEqual(block["type"], "table")
        self.assertEqual(block["headers"], ["Item", "Qty", "Price"])
        self.assertEqual(block["rows"], [["Books", "2", "₹120"], ["Pens", "5", ""]])
        self.assertTrue(block["hasEmptyCells"])
        self.assertEqual(result.warnings, [])

    def test_two_column_page_preserves_column_reading_order(self):
        prep = _prepared_blank(500, 240)
        lines = []
        raw_parts = []
        for idx, top in enumerate((20, 60, 100, 140)):
            lines.append([
                (f"L{idx}", 30, top, 28, 18),
                ("left", 66, top, 36, 18),
                (f"R{idx}", 390, top, 28, 18),
                ("right", 426, top, 42, 18),
            ])
            raw_parts.append(f"L{idx} left R{idx} right")
        raw = OCRSpaceRawResponse(
            parsed_text="\r\n".join(raw_parts),
            text_overlay=_overlay_from_lines(lines),
            engine="2",
            prepared_image=prep,
        )
        result = adapt_ocrspace_response(raw)
        block = result.structure["blocks"][0]
        self.assertEqual(block["type"], "columns")
        self.assertEqual(
            block["columns"],
            [
                ["L0 left", "L1 left", "L2 left", "L3 left"],
                ["R0 right", "R1 right", "R2 right", "R3 right"],
            ],
        )
        self.assertLess(result.text.index("L3 left"), result.text.index("R0 right"))

    def test_absent_and_invalid_overlays_skip_geometry_without_inventing_boxes(self):
        prep = _prepared_blank(400, 200)

        # 1) Missing overlay -> plain paragraph, empty detections, no invented boxes
        raw_none = OCRSpaceRawResponse(
            parsed_text="Plain text without overlay.",
            text_overlay=None,
            engine="2",
            prepared_image=prep,
        )
        res_none = adapt_ocrspace_response(raw_none)
        self.assertEqual(res_none.detections, [])
        self.assertEqual(res_none.text, "Plain text without overlay.")
        self.assertEqual(res_none.structure["blocks"][0]["type"], "paragraph")

        # 2) Invalid coordinates (NaN, negative, out-of-bounds, zero width)
        bad_overlay = {
            "HasOverlay": True,
            "Lines": [
                {
                    "Words": [
                        {"WordText": "NaN", "Left": float("nan"), "Top": 10, "Width": 30, "Height": 15},
                        {"WordText": "Zero", "Left": 10, "Top": 10, "Width": 0, "Height": 15},
                        {"WordText": "Far", "Left": 9999, "Top": 10, "Width": 40, "Height": 15},
                        {"WordText": "Neg", "Left": -50, "Top": 10, "Width": 30, "Height": 15},
                    ]
                }
            ],
        }
        detections, had_invalid = normalize_overlay_detections(
            bad_overlay, image_width=400, image_height=200
        )
        self.assertEqual(detections, [])
        self.assertTrue(had_invalid)

        raw_bad = OCRSpaceRawResponse(
            parsed_text="Keep exact raw words 42.",
            text_overlay=bad_overlay,
            engine="2",
            prepared_image=prep,
        )
        res_bad = adapt_ocrspace_response(raw_bad)
        self.assertEqual(res_bad.text, "Keep exact raw words 42.")
        self.assertEqual(res_bad.detections, [])
        self.assertTrue(any("invalid" in w.lower() for w in res_bad.warnings))

    def test_word_loss_safety_guard_falls_back_to_raw_text_with_warning(self):
        # Grid covers y=20..185, but title word sits outside the grid (y=2) ->
        # structure_analyzer's grid table would omit the title; adapter must guard!
        prep = _prepared_grid_table(500, 200)
        overlay = _overlay_from_lines([
            [("InvoiceTitle", 40, 2, 110, 14)],
            [("Item", 40, 38, 45, 18), ("Qty", 200, 38, 35, 18), ("Price", 350, 38, 48, 18)],
            [("Book", 40, 95, 45, 18), ("2", 200, 95, 14, 18), ("100", 350, 95, 35, 18)],
        ])
        raw = OCRSpaceRawResponse(
            parsed_text="InvoiceTitle\r\nItem Qty Price\r\nBook 2 100",
            text_overlay=overlay,
            engine="2",
            prepared_image=prep,
        )
        result = adapt_ocrspace_response(raw)
        self.assertIn("InvoiceTitle", result.text)
        self.assertEqual(result.structure["blocks"][0]["type"], "paragraph")
        self.assertTrue(any("keep all extracted words" in w.lower() for w in result.warnings))


class Engine3MarkdownAdapterTests(unittest.TestCase):
    def test_engine3_markdown_heading_and_table_preserve_empty_cells_and_marathi(self):
        md = (
            "# साहित्य यादी\r\n\r\n"
            "| वस्तू | संख्या | किंमत | शेरा |\r\n"
            "|---|---|---|---|\r\n"
            "| पुस्तक | 2 | 140 | मराठी |\r\n"
            "| पेन्सिल | 6 | 30 |  |\r\n"
            "| वही | 4 | 160 | मोठी |\r\n"
        )
        raw = OCRSpaceRawResponse(
            parsed_text=md,
            text_overlay=None,
            engine="3",
            prepared_image=_prepared_blank(),
        )
        result = adapt_ocrspace_response(raw)
        self.assertEqual(result.engine, "engine3")
        self.assertEqual(result.raw_text, md)
        self.assertEqual(result.detections, [])
        self.assertEqual(result.warnings, [])
        blocks = result.structure["blocks"]
        self.assertEqual(blocks[0], {"type": "paragraph", "text": "साहित्य यादी"})
        self.assertEqual(blocks[1]["type"], "table")
        self.assertEqual(blocks[1]["headers"], ["वस्तू", "संख्या", "किंमत", "शेरा"])
        self.assertEqual(blocks[1]["rows"][1], ["पेन्सिल", "6", "30", ""])
        self.assertTrue(blocks[1]["hasEmptyCells"])
        self.assertIn("साहित्य यादी", result.text)
        self.assertIn("पेन्सिल | 6 | 30 | ", result.text)

    def test_engine3_malformed_table_degrades_safely_with_warning_and_no_html_exec(self):
        bad_md = (
            "| Col1 | Col2 |\n"
            "|---|---|\n"
            "| <b>safe</b> | two | EXTRA_COL |\n"
        )
        structure, warnings = parse_engine3_markdown(bad_md)
        self.assertIsNone(structure)
        self.assertTrue(warnings)

        raw = OCRSpaceRawResponse(
            parsed_text=bad_md,
            text_overlay=None,
            engine="3",
            prepared_image=_prepared_blank(),
        )
        result = adapt_ocrspace_response(raw)
        self.assertEqual(result.structure["blocks"][0]["type"], "paragraph")
        self.assertIn("<b>safe</b>", result.text)
        self.assertIn("EXTRA_COL", result.text)
        self.assertTrue(result.warnings)


if __name__ == "__main__":
    unittest.main()
