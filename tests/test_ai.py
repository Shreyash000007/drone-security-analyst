import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import requests

from ai_client import AIClient, AIUnavailable, InvalidAnswer, ProviderConfig, settings, validate_answer
from assistant import ask_patrol
from storage import initialize, process_patrol


def answer(text="A blue truck was observed.", refs=None, insufficient=False):
    return {"answer": text, "evidence_frame_ids": ["F001"] if refs is None else refs, "insufficient_evidence": insufficient}


def http_response(status=200, provider="Gemini", data=None):
    response = Mock(status_code=status, headers={})
    if data is None:
        content = json.dumps(answer())
        data = ({"candidates": [{"content": {"parts": [{"text": content}]}, "finishReason": "STOP"}]} if provider == "Gemini"
                else {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]})
    response.json.return_value = data
    return response


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.config = (ProviderConfig("Gemini", "gemini-test", ("gemini-test-secret", "gemini-spare-secret")),
                       ProviderConfig("Groq", "groq-test", ("groq-test-secret",)))

    def test_primary_request_and_no_secret_in_prompt(self):
        transport = Mock(return_value=http_response())
        result = AIClient(self.config, transport).generate("system", "evidence", {"F001"})
        self.assertEqual(result["provider"], "Gemini")
        self.assertFalse(result["fallback_used"])
        request = transport.call_args.kwargs
        self.assertEqual(request["headers"]["x-goog-api-key"], "gemini-test-secret")
        self.assertNotIn("gemini-test-secret", json.dumps(request["json"]))
        self.assertNotIn("gemini-test-secret", repr(self.config))
        self.assertFalse(request["allow_redirects"])

    def test_quota_falls_back_without_cycling_keys(self):
        transport = Mock(side_effect=[http_response(429), http_response(provider="Groq"), http_response(provider="Groq")])
        client = AIClient(self.config, transport, clock=lambda: 100)
        result = client.generate("system", "prompt", {"F001"})
        self.assertEqual(result["provider"], "Groq")
        self.assertTrue(result["fallback_used"])
        self.assertEqual(transport.call_count, 2)
        self.assertIn("api.groq.com", transport.call_args.args[0])
        client.generate("system", "second prompt", {"F001"})
        self.assertEqual(transport.call_count, 3)
        self.assertIn("api.groq.com", transport.call_args.args[0])

    def test_invalid_key_uses_spare_and_caches_rejection(self):
        invalid = http_response(400, data={"error": {"message": "API key not valid"}})
        transport = Mock(side_effect=[invalid, http_response(), http_response()])
        client = AIClient(self.config, transport)
        self.assertEqual(client.generate("s", "p", {"F001"})["provider"], "Gemini")
        client.generate("s", "p2", {"F001"})
        self.assertEqual(transport.call_args.kwargs["headers"]["x-goog-api-key"], "gemini-spare-secret")

    def test_invalid_citations_and_timeout_fall_back(self):
        wrong = http_response(data={"candidates": [{"content": {"parts": [{"text": json.dumps(answer(refs=["F999"]))}]}}]})
        for failed in (wrong, requests.Timeout("private diagnostic"), http_response(503)):
            transport = Mock(side_effect=[failed, http_response(provider="Groq")])
            result = AIClient(self.config, transport).generate("s", "p", {"F001"})
            self.assertEqual(result["provider"], "Groq")
            self.assertNotIn("private diagnostic", str(result))

    def test_missing_keys_and_all_fail_are_sanitised(self):
        transport = Mock(side_effect=[http_response(401), http_response(403), http_response(401)])
        client = AIClient(self.config, transport)
        with self.assertRaises(AIUnavailable) as error:
            client.generate("s", "p", {"F001"})
        self.assertIn("HTTP 401", str(error.exception))
        self.assertNotIn("test-secret", str(error.exception))
        with self.assertRaises(AIUnavailable):
            client.generate("s", "p", {"F001"})
        self.assertEqual(transport.call_count, 3)
        empty = AIClient((ProviderConfig("Gemini", "m"),), transport)
        with self.assertRaises(AIUnavailable):
            empty.generate("s", "p", {"F001"})

    def test_schema_validation_and_unknown_fact(self):
        unsupported = answer("The truck brand cannot be determined.", [], True)
        self.assertTrue(validate_answer(json.dumps(unsupported), {"F001"})["insufficient_evidence"])
        for value in (answer(refs=[]), answer(refs=["F999"]), {"answer": "missing fields"}, "text", answer(insufficient="false")):
            with self.assertRaises(InvalidAnswer):
                validate_answer(json.dumps(value), {"F001"})

    def test_settings_precedence_and_invalid_toml(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "secrets.toml"
            path.write_text('GEMINI_API_KEYS = "one,two,one"\nGROQ_API_KEYS = ["three"]', encoding="utf-8")
            config = settings(path, {"GEMINI_API_KEYS": "env-key", "GROQ_MODEL": "test-model"})
            self.assertEqual(config[0].keys, ("env-key",))
            self.assertEqual(config[1].model, "test-model")
            self.assertEqual(settings(path, {})[0].keys, ("one", "two"))
            path.write_text('GEMINI_API_KEYS = "unclosed', encoding="utf-8")
            with self.assertRaises(AIUnavailable) as error:
                settings(path, {})
            self.assertNotIn("unclosed", str(error.exception))


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "test.db"
        self.patrol = json.loads((Path(__file__).resolve().parents[1] / "data" / "sample_patrol.json").read_text(encoding="utf-8"))
        self.pid = self.patrol["patrol_id"]
        initialize(self.db)
        self.client = Mock()
        self.client.generate.return_value = {**answer(), "provider": "Gemini", "model": "test", "fallback_used": False, "attempts": []}

    def ask(self, task="summary", question="", history=None):
        return ask_patrol(self.pid, task, question, self.client, history, self.db)

    def test_unprocessed_patrol_does_not_call_ai(self):
        with self.assertRaises(AIUnavailable):
            self.ask()
        self.client.generate.assert_not_called()

    def test_saved_evidence_caching_and_changed_context(self):
        process_patrol(self.patrol, self.db)
        first = self.ask()
        second = self.ask()
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(self.client.generate.call_count, 1)
        payload = json.loads(self.client.generate.call_args.args[1])
        self.assertEqual(len(payload["evidence"]["frames"]), 6)
        self.assertEqual(len(payload["evidence"]["rule_alerts"]), 2)
        self.patrol["frames"][0]["description"] = "A red truck enters through the main gate."
        process_patrol(self.patrol, self.db)
        third = self.ask()
        self.assertFalse(third["cached"])
        self.assertNotEqual(third["context_hash"], first["context_hash"])

    def test_follow_up_context_and_blank_question(self):
        process_patrol(self.patrol, self.db)
        history = [{"question": "What vehicle?", "answer": "A blue truck."}]
        self.ask("question", "What brand was it?", history)
        prompt = json.loads(self.client.generate.call_args.args[1])
        self.assertEqual(prompt["conversation"], history)
        self.assertEqual(prompt["question"], "What brand was it?")
        with self.assertRaises(AIUnavailable):
            self.ask("question", "  ")


if __name__ == "__main__":
    unittest.main()
