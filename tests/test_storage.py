import copy
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from storage import initialize, save_patrol, search_frames


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "patrol.db"
        self.patrol = json.loads((Path(__file__).resolve().parents[1] / "data" / "sample_patrol.json").read_text(encoding="utf-8"))
        self.pid = self.patrol["patrol_id"]
        initialize(self.db)

    def query(self, **filters):
        return search_frames(self.pid, db_path=self.db, **filters)

    def test_persistence_and_repeat_import(self):
        self.assertEqual(save_patrol(self.patrol, self.db), 6)
        self.assertEqual(save_patrol(self.patrol, self.db), 0)
        initialize(self.db)
        rows = self.query()
        self.assertEqual(len(rows), 6)
        self.assertEqual(json.loads(rows[0]["raw_json"]), self.patrol["frames"][0])
        changed = copy.deepcopy(self.patrol)
        changed["frames"][0]["description"] = "Updated description"
        self.assertEqual(save_patrol(changed, self.db), 0)
        self.assertEqual(self.query()[0]["description"], "Updated description")

    def test_search_and_combined_filters(self):
        save_patrol(self.patrol, self.db)
        self.assertEqual(len(self.query(keyword="TRUCK")), 2)
        self.assertEqual(len(self.query(keyword="person")), 4)
        self.assertEqual(len(self.query(keyword="person", location="main_gate")), 3)
        self.assertEqual(self.query(keyword="helicopter"), [])
        self.assertEqual(self.query(keyword="%' OR 1=1 --"), [])
        self.assertEqual(self.query(keyword="%"), [])
        self.assertEqual(search_frames("another-patrol", db_path=self.db), [])

    def test_time_order_and_inclusive_boundaries_across_midnight(self):
        reversed_patrol = copy.deepcopy(self.patrol)
        reversed_patrol["frames"].reverse()
        save_patrol(reversed_patrol, self.db)
        self.assertEqual([r["frame_id"] for r in self.query()], [f"F{i:03}" for i in range(1, 7)])
        start = datetime.fromisoformat("2026-12-05T00:00:00+05:30").timestamp()
        end = datetime.fromisoformat("2026-12-05T00:03:00+05:30").timestamp()
        self.assertEqual([r["frame_id"] for r in self.query(start=start, end=end)], ["F004", "F005", "F006"])
        self.assertEqual(len(self.query(start=start, end=start)), 1)
        with self.assertRaises(ValueError):
            self.query(start=end, end=start)

    def test_invalid_batch_does_not_partially_save(self):
        invalid = copy.deepcopy(self.patrol)
        invalid["frames"][-1]["timestamp"] = "2026-12-05T00:03:00"
        with self.assertRaises(ValueError):
            save_patrol(invalid, self.db)
        self.assertEqual(self.query(), [])
        invalid = copy.deepcopy(self.patrol)
        invalid["frames"][-1]["frame_id"] = "F001"
        with self.assertRaises(ValueError):
            save_patrol(invalid, self.db)
        self.assertEqual(self.query(), [])


if __name__ == "__main__":
    unittest.main()
