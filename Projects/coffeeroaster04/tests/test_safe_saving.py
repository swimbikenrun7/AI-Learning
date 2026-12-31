"""Saving a data file: the new contents replace the old in one step, or not at all.

The live roasts exist only in these files, so a save that stops partway (a crash, a full
disk, a value JSON can't hold) must leave the previous file exactly as it was.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import data_persistence as dp

RECORDS = {
    "r1": {"date": "09/07/2026", "bean_name": "Mysore Nuggets", "green_weight": 202.3}
}
SAVES = (
    ("ROAST_RECORDS_PATH", dp.save_roast_records),
    ("ROAST_PROFILES_PATH", dp.save_roast_profiles),
    ("USERS_PATH", dp.save_users),
)


class TestSafeSaving(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def saved_file(self, constant):
        path = self.folder / f"{constant.lower()}.json"
        patcher = mock.patch.object(dp, constant, path)
        patcher.start()
        self.addCleanup(patcher.stop)
        return path

    def assert_only(self, *paths):
        self.assertEqual(sorted(self.folder.iterdir()), sorted(paths))

    def test_a_save_writes_the_same_file_as_before_and_nothing_else(self):
        for constant, save in SAVES:
            with self.subTest(file=constant):
                path = self.saved_file(constant)
                save(RECORDS)
                self.assertEqual(path.read_text(), json.dumps(RECORDS, indent=4))
                path.unlink()
                self.assert_only()

    def test_data_that_cannot_be_written_leaves_the_old_file_alone(self):
        for constant, save in SAVES:
            with self.subTest(file=constant):
                path = self.saved_file(constant)
                save(RECORDS)
                before = path.read_bytes()
                # json.dump has already written part of the file when it reaches the set.
                with self.assertRaises(TypeError):
                    save({**RECORDS, "bad": {"value": {1, 2}}})
                self.assertEqual(path.read_bytes(), before)
                self.assert_only(path)
                path.unlink()

    def test_a_full_disk_leaves_the_old_file_alone(self):
        path = self.saved_file("ROAST_RECORDS_PATH")
        dp.save_roast_records(RECORDS)
        before = path.read_bytes()
        with (
            mock.patch.object(dp.os, "fsync", side_effect=OSError("No space left")),
            self.assertRaises(OSError),
        ):
            dp.save_roast_records({})
        self.assertEqual(path.read_bytes(), before)
        self.assert_only(path)

    def test_the_old_file_stays_until_the_new_one_is_complete(self):
        path = self.saved_file("ROAST_RECORDS_PATH")
        dp.save_roast_records(RECORDS)
        seen = {}
        replace = dp.os.replace

        def watch(source, target):
            seen["old"] = json.loads(Path(target).read_text())
            seen["new"] = json.loads(Path(source).read_text())
            replace(source, target)

        updated = {**RECORDS, "r2": RECORDS["r1"]}
        with mock.patch.object(dp.os, "replace", watch):
            dp.save_roast_records(updated)
        self.assertEqual(seen, {"old": RECORDS, "new": updated})
        self.assertEqual(json.loads(path.read_text()), updated)

    def test_a_linked_data_file_stays_a_link(self):
        real = self.folder / "real.json"
        real.write_text("{}")
        link = self.folder / "link.json"
        link.symlink_to(real)
        with mock.patch.object(dp, "ROAST_RECORDS_PATH", link):
            dp.save_roast_records(RECORDS)
        self.assertTrue(link.is_symlink())
        self.assertEqual(json.loads(real.read_text()), RECORDS)

    def test_a_missing_data_folder_is_created(self):
        path = self.folder / "new" / "roast_records.json"
        with mock.patch.object(dp, "ROAST_RECORDS_PATH", path):
            dp.save_roast_records(RECORDS)
        self.assertEqual(json.loads(path.read_text()), RECORDS)


if __name__ == "__main__":
    unittest.main()
