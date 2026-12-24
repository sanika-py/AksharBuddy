import io
import unittest
from unittest.mock import patch
import cv2
import numpy as np
from PIL import Image

from document_intelligence.candidates import preferable
from document_intelligence.image_quality import prepare_page
from document_intelligence.photo import flatten_page
from services.readability import risk, split_coordination
from scripts.reader_client import reader_client
from runtime_build import BUILD


class ReaderQualityTests(unittest.TestCase):
    def test_light_sheet(self):
        frame = np.full((700, 900, 3), 220, np.uint8)
        cv2.fillConvexPoly(frame, np.int32([[75,60],[800,34],[830,655],[53,615]]),
                           (249,249,249))
        self.assertIsNotNone(flatten_page(frame)[1])

    def test_native_pixels_and_mapping(self):
        image = np.full((800, 4800, 3), 255, np.uint8)
        image[300:320, 2510:2530] = 0
        page = prepare_page(image)
        crop, factor = page.source.crop(page.gray[140:170, 1250:1280], 1250, 140)
        self.assertEqual(factor, 2)
        self.assertEqual(crop.shape, (60, 60))
        self.assertEqual(int(crop[30, 20]), 0)
        self.assertEqual(int(crop[0, 0]), 255)

    def test_protect_digits(self):
        def word(text):
            return {"text": text, "confidence": 95}
        self.assertFalse(preferable([word("25.30")], [word("Important information"), word("25.80")]))

    def test_source_splitting(self):
        for lang, text in [
            ("en", "We must check the final report today, and we must submit it before tomorrow morning."),
            ("hi", "बच्चे कल अपना काम पूरा करेंगे और वे शाम को अपना काम शिक्षक को दिखाएंगे।"),
            ("mr", "त्यांनी काम संपल्यानंतर घरी फोन केला आणि त्यांनी सकाळी पुन्हा कार्यालयात येण्याचे ठरवले होते."),
        ]:
            result = split_coordination(text, lang)
            self.assertIsNotNone(result)
            self.assertIsNone(risk(text, result, lang))
        self.assertIsNone(split_coordination("If we leave the building today, and we go to the new park, take water.", "en"))

    def test_fact_and_copy_guards(self):
        self.assertEqual(risk("You must retain it.", "You must submit it.", "en"), "instruction_changed")
        self.assertEqual(risk("Visit Pune on Monday.", "Visit Mumbai on Monday.", "en"), "name_changed")
        self.assertEqual(risk("मूळ अर्ज द्या.", "अर्ज द्या.", "mr"), "instruction_changed")
        self.assertEqual(risk("Read it.", "Read it!", "en"), "cosmetic_change")

    def test_stale_server(self):
        with patch('scripts.reader_client.DesktopClient') as desktop:
            desktop.return_value.get.return_value.json = dict(service="aksharbuddy",
                backendBuild=BUILD + "-stale", ocr={"pipeline": "layout_v1"})
            with self.assertRaises(RuntimeError):
                reader_client(True)

    def test_valid_large_image_passes_size_policy(self):
        from input_processing.image_processor import process_image
        from werkzeug.datastructures import FileStorage
        data = io.BytesIO()
        Image.new("RGB", (2150,1800), "white").save(data, format="PNG", compress_level=0)
        self.assertGreater(data.tell(), 10 * 1024**2)
        data.seek(0)
        with patch("input_processing.image_processor.extract_document_from_bytes",
                   return_value={"text": "ok"}) as extract:
            process_image(FileStorage(data, filename="photo.png"))
            extract.assert_called_once()

    def test_no_price_list_needs_repeated_headings(self):
        from document_intelligence.menu_parser import centered_sections, cluster_rows
        words = [dict(text=t, top=i*32, left=200, height=16, width=100, confidence=92)
                 for i, t in enumerate(["TOOLS", "Brush", "Pencil", "PAPER", "A4", "Card"])]
        words.append(dict(text="~", top=32, left=20, width=15, height=12, confidence=20))
        blocks = centered_sections(cluster_rows(words), 500)
        self.assertEqual([b["title"] for b in blocks], ["TOOLS", "PAPER"])
        self.assertEqual(blocks[0]["lines"], ["Brush", "Pencil"])
        self.assertEqual(blocks[1]["lines"], ["A4", "Card"])
        self.assertIsNone(centered_sections(cluster_rows(words), 1200))

    def test_keep_list_items_separate_during_simplification(self):
        from modules.local_model import process_structured_content
        doc = {"type": "document", "blocks": [
            {"type": "section", "title": "Options", "preserveLabels": True,
             "lines": ["Red", "Light blue"]}]}
        with patch("modules.local_model.process_text_detailed") as model:
            self.assertEqual(process_structured_content(doc), doc)
            model.assert_not_called()

    def test_release_gate_rejects_lost_field_and_different_images(self):
        from scripts.compare_releases import compare
        row = dict(category="label", language="en", cer=.03, inputHash="abc",
                   referenceHash="def", field_hits={"weight": True})
        result = compare({"one": row}, {"one": dict(row, cer=.01, field_hits={"weight": False})})
        self.assertFalse(result["label/en"]["pass"])
        with self.assertRaises(ValueError):
            compare({"one": row}, {"one": dict(row, inputHash="other")})

    def test_hindi_obtain_permission_is_a_safe_paraphrase(self):
        self.assertIsNone(risk("अनुमति प्राप्त करना अनिवार्य है।", "अनुमति लेना अनिवार्य है।", "hi"))
        self.assertEqual(risk("पैसे देना होगा।", "पैसे लेना होगा।", "hi"), "instruction_changed")

    def test_form_word_f1_counts_duplicate_tokens(self):
        from scripts.score_form_words import word_f1
        self.assertEqual(word_f1("Blue Green Blue", "GREEN, blue"), .8)
