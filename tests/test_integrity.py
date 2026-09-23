import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from demo import integrity


class TestIntegrity(unittest.TestCase):
    def test_tamper_detected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "CommonCare"
            (root / "sub").mkdir(parents=True)
            (root / "a.py").write_text("x=1\n")
            (root / "sub" / "b.py").write_text("y=2\n")
            manifest = Path(td) / "CommonCare.manifest.json"
            with patch.object(integrity, "EXAMPLE_DIR", root), \
                 patch.object(integrity, "MANIFEST_PATH", manifest):
                integrity.build_manifest()
                ok, changed, added, missing = integrity.verify()
                self.assertTrue(ok)
                # tamper: change, add, delete
                (root / "a.py").write_text("x=2\n")
                (root / "c.py").write_text("new\n")
                (root / "sub" / "b.py").unlink()
                ok, changed, added, missing = integrity.verify()
                self.assertFalse(ok)
                self.assertEqual(changed, ["a.py"])
                self.assertEqual(added, ["c.py"])
                self.assertEqual(missing, ["sub/b.py"])

    def test_missing_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.object(integrity, "EXAMPLE_DIR", Path(td)), \
                 patch.object(integrity, "MANIFEST_PATH",
                              Path(td) / "nope.json"):
                ok, *_ = integrity.verify()
                self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
