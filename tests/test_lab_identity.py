"""Regression tests for permanent lab identities.

    python -m unittest discover -s tests -p test_lab_identity.py
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "launcher"))
import build_lab
import cisc179


LAB = """---
lab_id: loops
---
# Loops

## Set 1: Loops
### P1.1 Question
#### text
##### Solution
Answer.
"""


class LabIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.labs = self.root / "labs"
        self.labs.mkdir()
        self.source = self.labs / "loops.md"
        self.source.write_text(LAB, encoding="utf-8")

    def build(self, source=None, *options):
        error = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(error):
            result = build_lab.main([str(source or self.source), *map(str, options)])
        return result, error.getvalue()

    def test_rename_keeps_published_identity_and_student_answers(self):
        self.assertEqual(self.build()[0], 0)
        lab_file = self.labs / "loops.json"
        original = json.loads(lab_file.read_text(encoding="utf-8"))
        version_file = self.root / "versions" / f"loops-{original['version']}.json"
        self.assertTrue(version_file.exists())
        settings = self.root / "settings"
        answers = self.root / "answers"
        server = cisc179.make_server(cisc179.FolderSource(str(self.labs)), 0, str(answers), str(settings))
        self.addCleanup(server.server_close)
        server.store.refresh()
        room = server.room("loops")
        state = {"format": cisc179.ANSWERS_FORMAT, "lab": "loops", "lab_version": original["version"],
                 "parts": {"1.1": {"attempt": "my answer"}}}
        self.assertIsNone(room.bad_answers(state))
        room.save_state(state)

        renamed = self.labs / "A new filename.md"
        self.source.rename(renamed)
        self.assertEqual(self.build(renamed)[0], 0)
        updated = json.loads(lab_file.read_text(encoding="utf-8"))
        index = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(updated["version"], original["version"])
        self.assertEqual([(e["lab"], e["file"]) for e in index["labs"]], [("loops", "labs/loops.json")])
        self.assertFalse(renamed.with_suffix(".json").exists())
        server.store.refresh()
        self.assertEqual(server.room("loops").load_state()["parts"], state["parts"])
        self.assertEqual(server.room("loops").save_path, str(answers / "loops-answers.json"))

        renamed.write_text(LAB.replace("# Loops", "# Updated loops"), encoding="utf-8")
        self.assertEqual(self.build(renamed)[0], 0)
        changed = json.loads(lab_file.read_text(encoding="utf-8"))
        self.assertNotEqual(changed["version"], original["version"])
        restarted = cisc179.make_server(cisc179.FolderSource(str(self.labs)), 0, str(answers), str(settings))
        self.addCleanup(restarted.server_close)
        restarted.store.refresh()
        self.assertEqual(restarted.room("loops").lab["version"], changed["version"])
        self.assertEqual(restarted.room("loops").load_state()["parts"], state["parts"])
        self.assertTrue(version_file.exists())

        renamed.write_text(LAB.replace("P1.1", "P1.2"), encoding="utf-8")
        result, error = self.build(renamed)
        self.assertEqual(result, 1)
        self.assertIn("1.1", error)
        self.assertEqual(json.loads(lab_file.read_text(encoding="utf-8"))["version"], changed["version"])

    def test_output_directory_uses_identity(self):
        destination = self.root / "preview" / "labs"
        renamed = self.labs / "Different name.md"
        self.source.rename(renamed)
        self.assertEqual(self.build(renamed, "--out-dir", destination)[0], 0)
        self.assertTrue((destination / "loops.json").exists())
        self.assertFalse((destination / "Different name.json").exists())

    def test_invalid_or_missing_identity_never_builds(self):
        for line in ("", "lab_id: bad id\n", "lab_id: 123\n", "lab_id: hello\n", "lab_id: api\n",
                     "lab_id: loops\nlab_id: other\n"):
            with self.subTest(line=line):
                self.source.write_text(LAB.replace("lab_id: loops\n", line), encoding="utf-8")
                result, error = self.build()
                self.assertEqual(result, 1)
                self.assertIn("lab_id", error)
                self.assertFalse((self.root / "index.json").exists())
                self.assertFalse((self.labs / "loops.json").exists())

    def test_explicit_output_cannot_overwrite_another_lab(self):
        self.assertEqual(self.build()[0], 0)
        old = (self.labs / "loops.json").read_bytes()
        self.source.write_text(LAB.replace("lab_id: loops", "lab_id: another"), encoding="utf-8")
        result, error = self.build(None, "-o", self.labs / "loops.json")
        self.assertEqual(result, 1)
        self.assertIn("another lab", error)
        self.assertEqual((self.labs / "loops.json").read_bytes(), old)


if __name__ == "__main__":
    unittest.main()
