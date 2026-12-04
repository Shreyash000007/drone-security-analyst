import tempfile
import unittest
import zipfile
from pathlib import Path

from tools.package_release import package


class ReleaseTests(unittest.TestCase):
    def test_release_has_runnable_source_without_local_state(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "release.zip"
            manifest = package(output)
            with zipfile.ZipFile(output) as archive:
                names = archive.namelist()
                self.assertIn("app.py", names)
                self.assertIn("requirements.txt", names)
                self.assertIn(".streamlit/config.toml", names)
                self.assertIn("data/sample_patrol.json", names)
                self.assertNotIn(".streamlit/secrets.toml", names)
                self.assertFalse(any(name.endswith((".db", ".env", ".pyc", ".pdf")) for name in names))
                self.assertFalse(any("__pycache__" in name or ".venv" in name for name in names))
                self.assertEqual(archive.testzip(), None)
            self.assertEqual(manifest["file_count"], len(names))


if __name__ == "__main__":
    unittest.main()
