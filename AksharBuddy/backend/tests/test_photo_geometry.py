"""Geometry regressions independent of the scored document templates."""
import unittest

import cv2
import numpy as np

from document_intelligence.image_quality import prepare_page
from document_intelligence.photo import (
    article_under_rule, flatten_page, normalize_light, small_print_scale, suppress_patterns,
)
from document_intelligence.ruled_table import detect_local_grids


class PhotoGeometryTests(unittest.TestCase):
    def test_oblique_sheet_and_projection_round_trip(self):
        rgb = np.full((600, 800, 3), 60, np.uint8)
        corners = np.int32([[104, 36], [731, 58], [765, 546], [44, 529]])
        cv2.fillConvexPoly(rgb, corners, (235, 235, 235))
        page = prepare_page(rgb)
        self.assertEqual(page.transform.forward.shape, (3, 3))
        for point in corners.tolist() + [[351, 218]]:
            flat = page.transform.map_point_forward(*point)
            restored = page.transform.map_point_inverse(*flat)
            np.testing.assert_allclose(restored, point, atol=1e-5)
        np.testing.assert_array_equal(page.original_rgb, rgb)

    def test_reject_small_inset_or_unframed_document(self):
        for shade in (55, 255):
            rgb = np.full((400, 550, 3), shade, np.uint8)
            rgb[100:300, 100:450] = 243
            self.assertIsNone(flatten_page(rgb)[1])

    def test_gradient_preserves_dark_strokes(self):
        image = np.tile(np.linspace(105, 249, 600, dtype=np.uint8), (400, 1))
        image[195:202, 110:422] = 14
        out = normalize_light(image)
        self.assertLess(out[100].std(), image[100].std()/3)
        self.assertLess(out[198, 150], 50)

    def test_border_and_bars_leave_text_area_untouched(self):
        image = np.full((650, 550), 252, np.uint8)
        for y in range(40, 610, 50):
            cv2.circle(image, (40, y), 15, 10, 2)
        for x in range(110, 380, 7):
            cv2.line(image, (x, 505), (x, 570), 0, 2)
        cv2.putText(image, "456", (150, 420), cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2)
        out = suppress_patterns(image)
        np.testing.assert_array_equal(out[355:460,100:], image[355:460,100:])
        self.assertGreater(out[:, :65].min(), 200)
        self.assertGreater(out[500:580,100:].min(), 200)
        self.assertEqual(image[530,110], 0)

    def test_stems_do_not_form_false_grid_columns(self):
        image = np.full((250, 520), 255, np.uint8)
        for x in (20,260,500):
            cv2.line(image, (x,20), (x,230), 0, 2)
        for y in (20,90,160,230):
            cv2.line(image, (20,y), (500,y), 0, 2)
        for y in (35,105,175):
            cv2.line(image, (290,y), (290,y+36), 0, 2)
        self.assertEqual(len(detect_local_grids(image)[0]["xLines"]), 3)

    def test_scale_only_for_small_print(self):
        img = np.full((600, 1050), 255, np.uint8)
        self.assertEqual(small_print_scale(img), 1)
        for x in range(35, 999, 22):
            img[100:111, x:x+7] = 0
        self.assertEqual(small_print_scale(img), 2)

    def test_article_gutters_below_spanning_rule(self):
        img = np.full((490, 910), 255, np.uint8)
        img[24:47, 330:580] = 0
        img[70:73,20:890] = 0
        for x in (25,325,625):
            for y in range(120,440,54):
                img[y:y+17, x:x+230] = 0
        self.assertEqual(len(article_under_rule(img)["columnCuts"]), 4)

    def test_currency_markers_must_not_match_inside_column_names(self):
        from document_intelligence.ruled_table import _looks_like_data_row
        self.assertFalse(_looks_like_data_row(["Hours", "Course", "Instructors"]))
        self.assertTrue(_looks_like_data_row(["Rs.25", "INR 20"]))
