"""Dashboard checks with isolated SQLite and no live API calls."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import storage
from ai_client import AIUnavailable, ProviderConfig

ROOT = Path(__file__).resolve().parents[1]


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "dashboard.db"
        original = storage.connect
        config = (ProviderConfig("Gemini", "test", ("test-key",)), ProviderConfig("Groq", "test", ("spare-test-key",)))
        self.calls = []

        def generate(client, system, prompt, frame_ids):
            request = json.loads(prompt)
            self.calls.append(request)
            unknown = "brand" in request["question"].lower()
            return {"answer": "The brand cannot be determined from saved evidence." if unknown else "A blue truck was observed.",
                    "evidence_frame_ids": [] if unknown else [sorted(frame_ids)[0]],
                    "insufficient_evidence": unknown, "provider": "Groq", "model": "test",
                    "fallback_used": True, "attempts": ["Gemini: HTTP 503 (credential 1)"]}

        self.patches = [patch("storage.connect", side_effect=lambda db_path=None: original(self.db)),
                        patch("ai_client.settings", return_value=config),
                        patch("ai_client.AIClient.generate", new=generate)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        self.check()
        self.select("Object analysis", "Text rules")
        self.select("Playback", "Complete patrol")

    def check(self):
        self.assertEqual(len(self.app.exception), 0, str(self.app.exception))

    def click(self, label):
        next(b for b in self.app.button if b.label == label).click().run()
        self.check()

    def metric(self, label):
        return next(m.value for m in self.app.metric if m.label == label)

    def select(self, label, value):
        next(s for s in self.app.selectbox if s.label == label).select(value).run()
        self.check()

    def ask(self, question):
        next(t for t in self.app.text_input if t.label == "Question about this patrol").set_value(question)
        self.click("Ask AI")

    def test_patrol_scenarios_search_and_navigation(self):
        self.assertEqual(self.calls, [])
        self.click("Run patrol")
        self.assertEqual(self.metric("Processed frames"), "6")
        self.assertEqual(self.metric("Security / safety alerts"), "2")
        self.assertEqual(self.calls, [])
        self.click("Run patrol")
        self.assertEqual(self.metric("Frames saved for this patrol"), "6")
        self.select("Analysed object type", "truck")
        self.click("Search saved frames")
        self.assertEqual(len(self.app.tabs[2].dataframe[0].value), 2)
        self.click("Next frame")
        self.assertEqual(self.metric("Frame"), "2 / 6")
        self.click("Reset preview")
        self.assertEqual(self.metric("Frame"), "1 / 6")
        self.select("Demo scenario", "normal_patrol.json")
        self.click("Run patrol")
        self.assertEqual(self.metric("Security / safety alerts"), "0")
        self.select("Demo scenario", "battery_patrol.json")
        self.click("Run patrol")
        self.assertEqual(self.metric("Security / safety alerts"), "1")

    def test_summary_followups_cache_and_outage(self):
        self.click("Run patrol")
        self.click("Generate AI summary")
        self.assertEqual(len(self.calls), 1)
        self.click("Generate AI summary")
        self.assertEqual(len(self.calls), 1)
        self.ask("What vehicle was seen?")
        self.ask("What brand was it?")
        self.assertEqual(len(self.app.chat_message), 4)
        self.assertEqual(self.calls[-1]["conversation"][0]["question"], "What vehicle was seen?")
        self.assertTrue(any("do not establish" in i.value for i in self.app.info))
        self.ask("")
        self.assertTrue(any("1–1200" in e.value for e in self.app.error))
        self.click("Clear conversation")
        self.assertEqual(len(self.app.chat_message), 0)
        self.select("Demo scenario", "normal_patrol.json")
        self.click("Run patrol")
        with patch("ai_client.AIClient.generate", side_effect=AIUnavailable("Both AI providers are unavailable.")):
            self.click("Generate AI summary")
        self.assertTrue(any("Both AI providers" in e.value for e in self.app.error))

    def test_manual_replay_receives_only_one_frame_and_restarts(self):
        self.select("Playback", "Frame by frame")
        self.click("Process next frame")
        self.assertEqual(self.metric("Processed frames"), "1")
        self.assertEqual(self.metric("Frames saved for this patrol"), "1")
        self.assertEqual(self.metric("Security / safety alerts"), "0")
        for _ in range(4):
            self.click("Process next frame")
        self.assertEqual(self.metric("Frames saved for this patrol"), "5")
        self.assertEqual(self.metric("Security / safety alerts"), "1")
        self.click("Process next frame")
        self.assertEqual(self.metric("Security / safety alerts"), "2")
        self.assertTrue(next(b for b in self.app.button if b.label == "Process next frame").disabled)
        self.click("Restart replay")
        self.assertEqual(self.metric("Frames saved for this patrol"), "0")

    def test_evaluation_reference_is_available_without_api_request(self):
        self.assertEqual(self.calls, [])
        self.assertTrue(any(t.label == "Evaluation" for t in self.app.tabs))
        tables = self.app.tabs[4].dataframe
        self.assertEqual(len(tables), 1)
        self.assertEqual(len(tables[0].value), 2)

    def test_ai_replay_uses_structured_extraction(self):
        captured = []
        def extract(client, system, prompt, schema, validator):
            frames = json.loads(prompt)["frames"]
            captured.extend(f["frame_id"] for f in frames)
            return {**validator(json.dumps({"frames": [{"frame_id": f["frame_id"], "objects": [{"object_type": "truck", "color": "blue", "activity": "entering"}]} for f in frames]})),
                    "provider": "Gemini", "model": "test", "fallback_used": False}
        self.select("Object analysis", "AI extraction")
        self.select("Playback", "Frame by frame")
        with patch("ai_client.AIClient.generate_structured", new=extract):
            self.click("Process next frame")
        self.assertEqual(captured, ["F001"])
        self.assertEqual(self.metric("Frames saved for this patrol"), "1")
        self.assertEqual(self.app.tabs[1].dataframe[0].value.iloc[0]["Extraction"], "ai-extraction-v1/Gemini")

    def test_ai_outage_does_not_advance_replay(self):
        self.select("Object analysis", "AI extraction")
        self.select("Playback", "Frame by frame")
        with patch("ai_client.AIClient.generate_structured", side_effect=AIUnavailable("Providers unavailable")):
            self.click("Process next frame")
        self.assertEqual(self.app.session_state.replay_count, 0)
        self.assertEqual(self.metric("Frames saved for this patrol"), "0")
        self.assertTrue(any("Providers unavailable" in e.value for e in self.app.error))


if __name__ == "__main__":
    unittest.main()
