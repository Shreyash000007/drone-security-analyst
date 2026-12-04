import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from analysis import analyse_patrol, extract_objects
from storage import initialize, process_patrol, read_results, save_patrol, search_frames

DATA = Path(__file__).resolve().parents[1] / "data"


def sample(name="sample_patrol.json"):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class AnalysisTests(unittest.TestCase):
    def test_sample_objects_and_evidence(self):
        result = analyse_patrol(sample())
        self.assertEqual(len(result["events"]), 6)
        self.assertEqual(result["events"][0]["object_type"], "truck")
        self.assertEqual(result["events"][0]["color"], "blue")
        self.assertEqual(result["events"][0]["activity"], "entering")
        self.assertEqual(result["events"][1]["activity"], "parked")
        self.assertEqual([a["rule"] for a in result["alerts"]], ["night_gate_loitering", "restricted_zone_presence"])
        self.assertEqual(result["alerts"][0]["evidence_frame_ids"], ["F003", "F004", "F005"])
        self.assertEqual(result["alerts"][0]["timestamp"], "2026-12-05T00:02:00+05:30")
        self.assertEqual(result["alerts"][1]["evidence_frame_ids"], ["F006"])

    def test_normal_and_negation(self):
        self.assertEqual(analyse_patrol(sample("normal_patrol.json"))["alerts"], [])
        frame = sample()["frames"][0]
        for description in ("No person is present.", "There is not a truck at the gate.", "An empty yard."):
            frame["description"] = description
            self.assertEqual(extract_objects(frame), [])

    def test_no_loitering_without_identity_or_at_daytime(self):
        for mode in ("no_identity", "different_identity", "daytime", "long_gap"):
            patrol = sample()
            patrol["frames"] = patrol["frames"][2:5]
            for i, frame in enumerate(patrol["frames"]):
                if mode == "no_identity":
                    frame.pop("simulation_actor_id")
                elif mode == "different_identity":
                    frame["simulation_actor_id"] = f"person_{i}"
                elif mode == "daytime":
                    frame["timestamp"] = f"2026-12-04T12:0{i * 2}:00+05:30"
                elif mode == "long_gap":
                    frame["timestamp"] = f"2026-12-05T00:{i * 4:02}:00+05:30"
            self.assertEqual(analyse_patrol(patrol)["alerts"], [], mode)

    def test_exact_threshold_and_interrupted_presence(self):
        patrol = sample()
        patrol["frames"] = patrol["frames"][2:5]
        patrol["frames"][-1]["timestamp"] = "2026-12-05T00:01:00+05:30"
        self.assertEqual(analyse_patrol(patrol)["alerts"], [])
        patrol["frames"][-1]["timestamp"] = "2026-12-05T00:02:00+05:30"
        patrol["frames"][1]["description"] = "The gate is empty."
        self.assertEqual(analyse_patrol(patrol)["alerts"], [])

    def test_only_one_loiter_alert_per_episode(self):
        patrol = sample()
        extra = copy.deepcopy(patrol["frames"][4])
        extra.update(frame_id="F007", timestamp="2026-12-05T00:03:00+05:30")
        patrol["frames"].append(extra)
        result = analyse_patrol(patrol)
        self.assertEqual(sum(a["rule"] == "night_gate_loitering" for a in result["alerts"]), 1)
        reversed_patrol = copy.deepcopy(patrol)
        reversed_patrol["frames"].reverse()
        self.assertEqual(analyse_patrol(reversed_patrol), result)

    def test_low_battery_episodes_and_threshold(self):
        patrol = sample("battery_patrol.json")
        result = analyse_patrol(patrol)
        self.assertEqual(len(result["alerts"]), 1)
        self.assertEqual(result["alerts"][0]["evidence_frame_ids"], ["B002"])
        for frame in patrol["frames"]:
            frame["telemetry"]["battery_pct"] = 20
        self.assertEqual(analyse_patrol(patrol)["alerts"], [])
        for index, battery in enumerate([19, 20, 19]):
            patrol["frames"][index]["telemetry"]["battery_pct"] = battery
        self.assertEqual(len(analyse_patrol(patrol)["alerts"]), 2)

    def test_invalid_battery(self):
        for value in (-1, 101, float("nan"), "low", True):
            patrol = sample()
            patrol["frames"][0]["telemetry"]["battery_pct"] = value
            with self.assertRaises(ValueError):
                analyse_patrol(patrol)

    def test_actor_moving_away_resets_gate_track(self):
        patrol = sample()
        patrol["frames"] = patrol["frames"][2:5]
        patrol["frames"][1]["location"] = "parking_area"
        patrol["frames"][1]["description"] = "The same person is standing in the parking area."
        self.assertEqual(analyse_patrol(patrol)["alerts"], [])


class ProcessingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "patrol.db"
        initialize(self.db)

    def test_run_is_persistent_and_duplicate_safe(self):
        patrol = sample()
        first = process_patrol(patrol, self.db)
        second = process_patrol(patrol, self.db)
        self.assertEqual(first["new_frames"], 6)
        self.assertEqual(second["new_frames"], 0)
        stored = read_results(patrol["patrol_id"], self.db)
        self.assertEqual(stored["events"], first["events"])
        self.assertEqual(stored["alerts"], first["alerts"])
        self.assertEqual(stored["run"]["frame_count"], 6)
        self.assertEqual(len(search_frames(patrol["patrol_id"], db_path=self.db)), 6)
        self.assertEqual(len(search_frames(patrol["patrol_id"], object_type="truck", db_path=self.db)), 2)
        self.assertEqual(len(search_frames(patrol["patrol_id"], object_type="person", location="main_gate", db_path=self.db)), 3)

    def test_scenarios_are_isolated_and_old_results_replaced(self):
        night, normal = sample(), sample("normal_patrol.json")
        process_patrol(night, self.db)
        process_patrol(normal, self.db)
        normal_results = read_results(normal["patrol_id"], self.db)
        self.assertIsNotNone(normal_results["run"])
        self.assertEqual(normal_results["alerts"], [])
        night["frames"] = night["frames"][:2]
        process_patrol(night, self.db)
        self.assertEqual(len(search_frames(night["patrol_id"], db_path=self.db)), 2)
        self.assertEqual(read_results(night["patrol_id"], self.db)["alerts"], [])
        self.assertEqual(read_results(normal["patrol_id"], self.db), normal_results)

    def test_failed_write_rolls_back_entire_snapshot(self):
        patrol = sample()
        process_patrol(patrol, self.db)
        before = read_results(patrol["patrol_id"], self.db)
        frames_before = search_frames(patrol["patrol_id"], db_path=self.db)
        bad_result = analyse_patrol(patrol)
        bad_result["events"].append(bad_result["events"][0])
        with patch("analysis.analyse_patrol", return_value=bad_result):
            with self.assertRaises(sqlite3.IntegrityError):
                process_patrol(patrol, self.db)
        self.assertEqual(read_results(patrol["patrol_id"], self.db), before)
        self.assertEqual(search_frames(patrol["patrol_id"], db_path=self.db), frames_before)

    def test_raw_reimport_invalidates_old_analysis(self):
        patrol = sample()
        process_patrol(patrol, self.db)
        save_patrol(patrol, self.db)
        result = read_results(patrol["patrol_id"], self.db)
        self.assertIsNone(result["run"])
        self.assertEqual(result["events"], [])
        self.assertEqual(result["alerts"], [])
        self.assertEqual(len(search_frames(patrol["patrol_id"], db_path=self.db)), 6)


if __name__ == "__main__":
    unittest.main()
