"""Negative checks for data added outside the packager's resource rules."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle
import notices


class ResourceTest(unittest.TestCase):
    def test_one_notice_cannot_stand_in_for_a_set(self):
        from hashlib import sha256
        paths = ["pypdfium2/licenses/data/windows_x64/BUILD_LICENSES/" + name for name in notices.PDFIUM]
        paths += ["pillow/licenses/LICENSE", "pillow/supplement/mac.txt", "defusedxml/LICENSE"]
        required = {name: name.encode() for name in paths}
        manifest = {"lic/" + k: [sha256(data).hexdigest()] for k, data in required.items()}
        notices.verify_texts(manifest, "lic/", required)
        for name in paths:
            for missing in (True, False):
                with self.subTest(name=name, missing=missing):
                    changed = manifest.copy()
                    if missing:
                        del changed["lic/" + name]
                    else:
                        changed["lic/" + name] = [sha256(b"short").hexdigest()]
                    with self.assertRaisesRegex(ValueError, "Missing or altered"):
                        notices.verify_texts(changed, "lic/", required)

    def test_omitted_assistant_vocabulary_fails_the_build(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder)
            name = "assistant/common_words.txt"
            words = app / bundle.PACKAGE / name
            words.parent.mkdir(parents=True)
            words.write_bytes(b"example\n")
            self.assertEqual(dict(bundle.source_files(app))[name], words.read_bytes())
            with patch.object(bundle, "_selected_files", return_value=[]):
                with self.assertRaisesRegex(ValueError, name):
                    list(bundle.source_files(app))

    def test_all_unclassified_files_fail_even_in_unselected_directories(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder)
            pkg = app / bundle.PACKAGE
            for rel in ("assistant/words.txt", "new/data.bin", ".cache/draft", "web/new.format"):
                with self.subTest(name=rel):
                    path = pkg / rel
                    path.parent.mkdir(exist_ok=True, parents=True)
                    path.write_bytes(b"unexpected data")
                    with self.assertRaisesRegex(ValueError, "Unbundled application data"):
                        list(bundle.source_files(app))
                    with patch.dict(bundle.DATA_EXCLUSIONS, {rel: " "}):
                        with self.assertRaisesRegex(ValueError, "Invalid data exclusion"):
                            list(bundle.source_files(app))
                    with patch.dict(bundle.DATA_EXCLUSIONS, {rel: "Synthetic test data"}):
                        self.assertEqual(list(bundle.source_files(app)), [])
                    path.unlink()


if __name__ == "__main__":
    unittest.main()
