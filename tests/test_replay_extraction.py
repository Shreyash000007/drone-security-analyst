import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from ai_client import AIUnavailable, InvalidAnswer
from assistant import evidence_context
from evaluation import run_evaluation, score
from extraction import AIFrameExtractor, validate_extraction
from replay import replay_step
from storage import initialize, read_results, search_frames

ROOT = Path(__file__).resolve().parents[1]


def load_sample():
    return json.loads((ROOT / "data/sample_patrol.json").read_text(encoding="utf-8"))


class ExtractionTests(unittest.TestCase):
    def test_rejects_missing_unknown_and_duplicate_evidence(self):
        for frames in ([], [{"frame_id": "wrong", "objects": []}], [{"frame_id": "F001", "objects": []}] * 2):
            with self.assertRaises(InvalidAnswer):
                validate_extraction(json.dumps({"frames": frames}), {"F001"})

    def test_rejects_invalid_objects_and_invented_identity(self):
        valid = {"object_type": "truck", "color": "blue", "activity": "entering"}
        for obj in ({**valid, "object_type": "drone"}, {**valid, "activity": "suspicious"},
                    {**valid, "actor_id": "invented"}, {"object_type": "person", "color": "red", "activity": "remaining"}):
            with self.assertRaises(InvalidAnswer):
                validate_extraction(json.dumps({"frames": [{"frame_id": "F001", "objects": [obj]}]}), {"F001"})

    def test_cache_uses_description_but_identity_stays_in_simulation(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "test.db"
            initialize(db)
            frame = load_sample()["frames"][2]
            client = Mock()
            def generate(system, prompt, schema, validator):
                fid = json.loads(prompt)["frames"][0]["frame_id"]
                return {**validator(json.dumps({"frames": [{"frame_id": fid, "objects": [{"object_type": "person", "color": None, "activity": "remaining"}]}]})),
                        "provider": "Gemini", "model": "test", "fallback_used": False, "attempts": []}
            client.generate_structured.side_effect = generate
            extractor = AIFrameExtractor(client, db)
            first = extractor(frame)
            changed_identity = {**frame, "simulation_actor_id": "different_simulation_actor"}
            second = extractor(changed_identity)
            self.assertEqual(client.generate_structured.call_count, 1)
            self.assertEqual(first[0]["actor_id"], "person_01")
            self.assertEqual(second[0]["actor_id"], "different_simulation_actor")
            extractor({**frame, "description": "A pedestrian waits at the gate."})
            self.assertEqual(client.generate_structured.call_count, 2)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "test.db"
        initialize(self.db)
        self.patrol = load_sample()

    def test_prefix_only_and_alert_arrival(self):
        for received in range(6):
            result = replay_step(self.patrol, received, db_path=self.db)
            self.assertEqual(len(search_frames(self.patrol["patrol_id"], db_path=self.db)), received + 1)
            context = evidence_context(self.patrol["patrol_id"], self.db)
            self.assertEqual([f["frame_id"] for f in context["frames"]], [f"F{i:03}" for i in range(1, received + 2)])
            self.assertEqual(len(result["alerts"]), 0 if received < 4 else received - 3)
            self.assertEqual(len(result["new_alerts"]), 1 if received in (4, 5) else 0)
        with self.assertRaises(ValueError):
            replay_step(self.patrol, 6, db_path=self.db)

    def test_failed_extraction_keeps_last_received_snapshot(self):
        replay_step(self.patrol, 0, db_path=self.db)
        before = read_results(self.patrol["patrol_id"], self.db)
        extractor = Mock(side_effect=AIUnavailable("Providers unavailable"))
        with self.assertRaises(AIUnavailable):
            replay_step(self.patrol, 1, extractor=extractor, db_path=self.db)
        self.assertEqual(read_results(self.patrol["patrol_id"], self.db), before)
        self.assertEqual(len(search_frames(self.patrol["patrol_id"], db_path=self.db)), 1)

    def test_replay_ids_are_isolated(self):
        first = {**self.patrol, "patrol_id": "replay-first"}
        second = {**self.patrol, "patrol_id": "replay-second"}
        replay_step(first, 2, db_path=self.db)
        replay_step(second, 0, db_path=self.db)
        self.assertEqual(len(search_frames("replay-first", db_path=self.db)), 3)
        self.assertEqual(len(search_frames("replay-second", db_path=self.db)), 1)


class EvaluationTests(unittest.TestCase):
    def test_metrics_count_errors_and_attributes_separately(self):
        cases = [{"frame_id": "one", "expected": [{"object_type": "car", "color": "red", "activity": "parked"}]},
                 {"frame_id": "two", "expected": [{"object_type": "person", "color": None, "activity": "remaining"}]}]
        predictions = {"one": [{"object_type": "car", "color": "blue", "activity": "parked"},
                                {"object_type": "truck", "color": None, "activity": "observed"}], "two": []}
        result = score(cases, predictions)
        self.assertEqual((result["true_positives"], result["false_positives"], result["false_negatives"]), (1, 1, 1))
        self.assertEqual(result["object_f1"], .5)
        self.assertEqual(result["exact_frames"], 0)

    def test_gold_labels_are_not_sent_to_provider(self):
        client = Mock()
        def generate(system, prompt, schema, validator):
            payload = json.loads(prompt)
            self.assertTrue(all(set(f) == {"frame_id", "description"} for f in payload["frames"]))
            return {**validator(json.dumps({"frames": [{"frame_id": f["frame_id"], "objects": []} for f in payload["frames"]]})),
                    "provider": "Gemini", "model": "test", "fallback_used": False}
        client.generate_structured.side_effect = generate
        result = run_evaluation(client)
        self.assertEqual(result["case_count"], 20)
        self.assertEqual(client.generate_structured.call_count, 1)
        self.assertEqual(result["ai"]["object_recall"], 0)


if __name__ == "__main__":
    unittest.main()
