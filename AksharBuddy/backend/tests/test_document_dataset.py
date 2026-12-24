import json
import tempfile
import unittest
from pathlib import Path

from scripts.score_document_dataset import cases_for_run, score


class DocumentDatasetTests(unittest.TestCase):
    def test_only_explicitly_matched_captures(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps([dict(source_id="sample", variant=v)
                                        for v in ("clean", "camera")]), encoding="utf8")
            folder = path.parent / "phone"
            folder.mkdir()
            (folder / "other.jpg").touch()
            with self.assertRaises(ValueError):
                cases_for_run(path, True)
            (folder / "sample.jpg").touch()
            photos = cases_for_run(path, True)
            self.assertEqual(len(photos), 1)
            self.assertEqual(photos[0]["file"], "phone/sample.jpg")
            self.assertFalse(photos[0]["synthetic"])

    def test_cell_positions_and_missing_data(self):
        case = dict(file="a.png", category="timetable", variant="clean", language="en",
                    text="A | B", cells=[[1, 0, 0, 0, "A"], [1, 0, 0, 1, "B"]])
        result = dict(originalText="B | A", structuredContent={
            "blocks": [dict(type="table", headers=["B", "A"], rows=[])]})
        row = score(case, result)
        self.assertEqual((row["correct"], row["expected"], row["returned"]), (0, 2, 2))
        self.assertGreater(row["cer"], 0)
        self.assertEqual(score(case, dict(originalText=""))["returned"], 0)

    def test_live_reader_releases_its_completed_job(self):
        from unittest.mock import Mock
        from scripts.verify_live_reader import extract
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.png"
            path.write_bytes(b"fixture")
            client = Mock()
            client.post.return_value.status_code = 202
            client.post.return_value.json = {"jobId": "example"}
            client.get.return_value.json = {"state": "complete", "result": {"text": "ok"}}
            self.assertEqual(extract(client, path, "en"), {"text": "ok"})
            client.delete.assert_called_once_with("/api/extraction-jobs/example")
