"""Server-side Gemini/Groq JSON client. Credentials never enter prompts/logs."""
import json
import os
import re
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"},
                   "evidence_frame_ids": {"type": "array", "items": {"type": "string"}},
                   "insufficient_evidence": {"type": "boolean"}},
    "required": ["answer", "evidence_frame_ids", "insufficient_evidence"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    model: str
    keys: tuple = field(default_factory=tuple, repr=False)


class AIUnavailable(Exception):
    """Only sanitised messages are allowed in this exception."""


class InvalidAnswer(Exception):
    pass


def settings(secrets_path=None, environ=None):
    env = os.environ if environ is None else environ
    path = Path(secrets_path) if secrets_path else ROOT / ".streamlit" / "secrets.toml"
    values = {}
    if path.exists():
        try:
            values = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            raise AIUnavailable("Could not read AI secrets. Check the local secrets.toml format.") from None

    def value(key, default=""):
        return env.get(key, values.get(key, default))

    def keys(name):
        raw = value(name)
        parts = raw if isinstance(raw, list) else re.split(r"[,\n]", str(raw))
        return tuple(dict.fromkeys(str(k).strip().rstrip("\\").strip() for k in parts if str(k).strip().rstrip("\\").strip()))

    return (
        ProviderConfig("Gemini", str(value("GEMINI_MODEL", "gemini-3.5-flash-lite")), keys("GEMINI_API_KEYS")),
        ProviderConfig("Groq", str(value("GROQ_MODEL", "openai/gpt-oss-20b")), keys("GROQ_API_KEYS")),
    )


def validate_answer(text, frame_ids):
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        raise InvalidAnswer("invalid JSON") from None
    if not isinstance(data, dict) or set(data) != set(RESPONSE_SCHEMA["required"]):
        raise InvalidAnswer("unexpected answer format")
    if not isinstance(data["answer"], str) or not data["answer"].strip() or len(data["answer"]) > 6000:
        raise InvalidAnswer("invalid answer text")
    refs = data["evidence_frame_ids"]
    if not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in frame_ids for ref in refs):
        raise InvalidAnswer("unknown evidence frame")
    if not isinstance(data["insufficient_evidence"], bool):
        raise InvalidAnswer("invalid evidence flag")
    if not data["insufficient_evidence"] and not refs:
        raise InvalidAnswer("answer has no evidence")
    data["answer"] = data["answer"].strip()
    data["evidence_frame_ids"] = list(dict.fromkeys(refs))
    return data


class AIClient:
    def __init__(self, providers, transport=None, clock=None):
        self.providers = providers
        self.transport = transport or requests.post
        self.clock = clock or time.monotonic
        self.bad_keys = set()
        self.cooldowns = {}

    def _redact(self, value):
        for provider in self.providers:
            for key in provider.keys:
                value = value.replace(key, "[redacted]")
        return value

    def _request(self, provider, key, system, prompt, schema=RESPONSE_SCHEMA):
        if provider.name == "Gemini":
            # Model names are configuration, never arbitrary URLs.
            if not re.fullmatch(r"[A-Za-z0-9._-]+", provider.model):
                raise AIUnavailable("Invalid Gemini model configuration.")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{provider.model}:generateContent"
            headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
            body = {"systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema, "maxOutputTokens": 4096}}
        else:
            url = "https://api.groq.com/openai/v1/chat/completions"
            headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
            body = {"model": provider.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"}, "max_completion_tokens": 4096}
        return self.transport(url, headers=headers, json=body, timeout=(5, 25), allow_redirects=False)

    def generate(self, system, prompt, frame_ids):
        return self.generate_structured(system, prompt, RESPONSE_SCHEMA, lambda text: validate_answer(text, frame_ids))

    def generate_structured(self, system, prompt, schema, validator):
        attempts = []
        for provider in self.providers:
            if not provider.keys:
                attempts.append(f"{provider.name}: no keys configured")
                continue
            if self.cooldowns.get(provider.name, 0) > self.clock():
                attempts.append(f"{provider.name}: temporarily cooling down")
                continue
            if all((provider.name, key) in self.bad_keys for key in provider.keys):
                attempts.append(f"{provider.name}: configured credentials were rejected")
                continue
            for index, key in enumerate(provider.keys):
                if (provider.name, key) in self.bad_keys:
                    continue
                try:
                    response = self._request(provider, key, system, prompt, schema)
                except AIUnavailable:
                    attempts.append(f"{provider.name}: invalid model configuration")
                    break
                except requests.RequestException:
                    attempts.append(f"{provider.name}: connection failed or timed out")
                    self.cooldowns[provider.name] = self.clock() + 30
                    break
                status = response.status_code
                if status != 200:
                    # Read errors only to classify authentication; never return their body.
                    auth_error = status in (401, 403)
                    if status == 400:
                        try:
                            error = json.dumps(response.json()).lower()
                            auth_error = "api_key_invalid" in error or "api key not valid" in error
                        except (ValueError, TypeError):
                            pass
                    attempts.append(f"{provider.name}: HTTP {status} (credential {index + 1})")
                    if auth_error:
                        self.bad_keys.add((provider.name, key))
                        continue
                    # A 429 ends this provider's attempts; do not cycle keys to bypass quotas.
                    if status == 429:
                        try:
                            wait = max(60, min(float(response.headers.get("Retry-After", 60)), 3600))
                        except (ValueError, TypeError):
                            wait = 60
                        self.cooldowns[provider.name] = self.clock() + wait
                    elif status >= 500:
                        self.cooldowns[provider.name] = self.clock() + 30
                    break
                try:
                    payload = response.json()
                    if provider.name == "Gemini":
                        candidate = payload["candidates"][0]
                        if candidate.get("finishReason") not in (None, "STOP"):
                            raise InvalidAnswer("incomplete model output")
                        content = "".join(p.get("text", "") for p in candidate["content"]["parts"] if not p.get("thought"))
                    else:
                        choice = payload["choices"][0]
                        if choice.get("finish_reason") not in (None, "stop"):
                            raise InvalidAnswer("incomplete model output")
                        content = choice["message"]["content"]
                    result = validator(self._redact(content))
                except (ValueError, KeyError, IndexError, TypeError, AttributeError, InvalidAnswer):
                    attempts.append(f"{provider.name}: unusable answer or evidence references")
                    break
                return {**result, "provider": provider.name, "model": provider.model,
                        "fallback_used": bool(attempts), "attempts": attempts}
        if not attempts:
            attempts.append("Configured credentials were previously rejected; update the local secrets and restart the app")
        raise AIUnavailable("AI request unavailable. " + "; ".join(attempts))
