"""Regression cases for mixed layouts and independent simplification."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from document_intelligence.image_quality import prepare_page
from document_intelligence.menu_parser import clean_item_name
from document_intelligence.pipeline import _read_bands
from document_intelligence.ruled_table import detect_local_grids, reconstruct_ruled_table_v1
from services.lexical_fallback import alternatives
from services.text_simplifier import TextSimplifierService


def word(text, x, y, confidence=90):
    return dict(text=text, left=x, top=y, width=20, height=9,
                confidence=confidence, order=0, lineKey=(0, y))


class ReaderRegressions(unittest.TestCase):
    def test_preserve_real_suffixes_and_reject_leaders(self):
        self.assertEqual(clean_item_name([word("Coffee.....", 0, 0)]), "Coffee")
        self.assertEqual(clean_item_name([word("Toast.....", 0, 0), word("vee", 90, 0, 9)]), "Toast")
        self.assertEqual(clean_item_name([word("Toast.....", 0, 0), word("XL", 90, 0)]), "Toast..... XL")
        self.assertEqual(clean_item_name([word("Combo", 0, 0), word("1000", 90, 0, 9)]), "Combo 1000")

    def test_repeated_merged_titles_start_new_tables(self):
        gray = np.full((320, 430), 255, np.uint8)
        tokens = []
        for k in [0, 150]:
            for y in range(10+k, 161+k, 50):
                cv2.line(gray, (10, y), (410, y), 0, 2)
            for x in [10, 210, 410]:
                cv2.line(gray, (x, k+(60 if x == 210 else 10)), (x, k+160), 0, 2)
            tokens.extend([word("Group"+str(k), 100, k+25), word("Day", 30, k+72),
                           word("Time", 260, k+72), word("Mon", 30, k+120),
                           word("09:30", 260, k+120)])
        grid = detect_local_grids(gray)[0]
        blocks = reconstruct_ruled_table_v1(tokens, grid)["blocks"]
        self.assertEqual([b["type"] for b in blocks], ["paragraph", "table"]*2)
        self.assertEqual(blocks[3]["rows"], [["Mon", "09:30"]])

    def test_small_tilt_recovered(self):
        a = np.full((400, 500, 3), 255, np.uint8)
        for y in range(20, 390, 25):
            cv2.line(a, (20, y), (480, y), (0, 0, 0), 1)
        for x in (20, 220, 480):
            cv2.line(a, (x, 20), (x, 370), (0, 0, 0), 1)
        rotated = cv2.warpAffine(a, cv2.getRotationMatrix2D((250, 200), 1, 1),
                                 (500, 400), borderValue=(255,)*3)
        self.assertGreaterEqual(len(detect_local_grids(prepare_page(rotated).gray)[0]["yLines"]), 14)

    def test_sidebar_is_read_separately_from_intro(self):
        calls = []
        def read(a, language, psm):
            calls.append(tuple(n-8 for n in a.shape))
            return [word("test", 0, 0)]
        plan = dict(bodyTop=100, sidebarTop=30, columnCuts=[0, 100, 200, 300])
        words = _read_bands(np.full((500, 300), 255), plan, read, "mr", 1)
        self.assertEqual(calls[:3], [(30, 300), (70, 200), (470, 100)])
        self.assertEqual([(w["left"], w["top"]) for w in words[:3]], [(0,0), (100,30), (0,30)])

    def test_dense_sentence_isolated_even_when_both_fit(self):
        service = TextSimplifierService()
        service._inference_config = {"max_input_length": 256}
        first = "These " + "observations " * 24 + "matter."
        with patch.object(service, "_count_input_tokens", return_value=50):
            self.assertEqual(service.segment_paragraph(first+" Next sentence.", "en"),
                             [(first, True), ("Next sentence.", True)])
        self.assertIn("It does not mean failure.", list(alternatives("It does not entail failure.", "en")))
