"""Layout and sentence checks independent of any training image."""
import unittest

import numpy as np

from document_intelligence.image_quality import remove_leaders, _supports_skew
from services.lexical_fallback import alternatives


class ScanTests(unittest.TestCase):
    def test_leaders_do_not_remove_decimal_points(self):
        for spacing in [6, 9, 11]:
            page = np.full((140, 450), 255, np.uint8)
            for y in [43, 113]:
                page[y-15:y, 15:60] = 0
                page[y-15:y, 370:390] = 0
                page[y:y+3, 393:396] = 0
                page[y-15:y, 400:430] = 0
            original = page.copy()
            for x in range(77, 340, spacing):
                for y in [43, 113]:
                    page[y:y+3, x:x+3] = 0
            np.testing.assert_array_equal(remove_leaders(page), original)
            self.assertEqual(page[43, 77], 0)

    def test_discard_unsubstantiated_rotation(self):
        ink = np.zeros((300, 600), np.uint8)
        for y in range(10, 250, 38):
            ink[y:y+6, :280] = 255
            ink[y+10:y+16, 320:] = 255
        self.assertFalse(_supports_skew(ink, 2))

    def test_contrast_preserves_words_and_avoids_lists(self):
        text = "Most seeds require sunlight, but  they also need water to grow."
        self.assertIn("Most seeds require sunlight. But they also need water to grow.",
                      list(alternatives(text, "en")))
        self.assertEqual(list(alternatives("The basket contains fruit, but no nuts.", "en")), [])
        self.assertEqual(list(alternatives("Tickets cost $45, but we can pay later.", "en")), [])

    def test_remove_only_detached_rules(self):
        page = np.full((120, 600), 255, np.uint8)
        for y in [30, 85]:
            page[y-15:y, 25:110] = 0
            page[y-15:y, 480:535] = 0
        original = page.copy()
        for y in [30, 85]:
            page[y:y+2, 150:410] = 0
        np.testing.assert_array_equal(remove_leaders(page), original)

    def test_columns_do_not_need_shared_baselines(self):
        from document_intelligence.region_planner import _try_columns_region
        words = [
            dict(left=x+col*42, top=y+row*60, height=14, width=35, text=text)
            for x, y, text in [(20, 10, "west"), (310, 39, "east")]
            for row in range(6) for col in range(3)
        ]
        block = _try_columns_region(words, 500)
        self.assertEqual(block["columns"], [["west west west"]*6, ["east east east"]*6])
