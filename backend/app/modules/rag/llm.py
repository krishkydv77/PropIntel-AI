"""LLM providers: Google Gemini and Groq (both over plain HTTPS, no vendor SDK). 'auto' prefers Gemini, falls back to Groq,
and finally to the deterministic extractive answerer when no key is configured or all providers fail."""
import time
from dataclasses import dataclass

import httpx

from app.core.config import settings
from app.core.logger import get_logger
from app.core.telemetry import LLM_CALLS

log = get_logger("ai_workflow")
TRANSPORT: httpx.BaseTransport | None = None  # tests inject httpx.MockTransport
_sleep = time.sleep


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class BaseProvider:
    name = ""
    model = ""

    def _post(self, url, headers, body) -> dict:
        last = None
        for attempt in range(settings.llm_max_retries + 1):
            t0 = time.perf_counter()
            try:
                with httpx.Client(timeout=settings.llm_timeout_seconds, transport=TRANSPORT) as c:
                    r = c.post(url, headers=headers, json=body)
                if r.status_code in (429, 500, 502, 503, 504):
                    last = LLMError(f"{self.name} returned HTTP {r.status_code}")
                    _sleep(0.5 * (3 ** attempt))
                    continue
                if r.status_code >= 400:
                    raise LLMError(f"{self.name} rejected the request (HTTP {r.status_code})")  # never include body/key
                log.info("llm call ok provider=%s model=%s", self.name, self.model, extra={"operation": "llm.call", "outcome": "success", "duration_ms": (time.perf_counter() - t0) * 1000})
                LLM_CALLS.labels(self.name, "success").inc()
                return r.json()
            except httpx.TimeoutException:
                last = LLMError(f"{self.name} timed out")
            except httpx.HTTPError as e:
                last = LLMError(f"{self.name} network error: {type(e).__name__}")
            _sleep(0.5 * (3 ** attempt))
        LLM_CALLS.labels(self.name, "failure").inc()
        log.error("llm call failed provider=%s: %s", self.name, last, extra={"operation": "llm.call", "outcome": "failure"})
        raise last or LLMError("unknown LLM error")

    def generate(self, system: str, prompt: str, json_mode: bool = False, max_tokens: int = 1024) -> LLMResult:
        raise NotImplementedError


class GeminiProvider(BaseProvider):
    name = "gemini"

    def __init__(self, key: str, model: str):
        self.key, self.model = key, model

    def generate(self, system, prompt, json_mode=False, max_tokens=1024):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        cfg = {"temperature": 0.1, "maxOutputTokens": max_tokens}
        if json_mode:
            cfg["responseMimeType"] = "application/json"
        data = self._post(url, {"x-goog-api-key": self.key, "Content-Type": "application/json"},
                          {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": cfg})
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError("gemini returned no usable content (possibly blocked)") from e
        u = data.get("usageMetadata", {})
        return LLMResult(text.strip(), self.name, self.model, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0))


class GroqProvider(BaseProvider):
    name = "groq"

    def __init__(self, key: str, model: str):
        self.key, self.model = key, model

    def generate(self, system, prompt, json_mode=False, max_tokens=1024):
        body = {"model": self.model, "temperature": 0.1, "max_tokens": max_tokens, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = self._post("https://api.groq.com/openai/v1/chat/completions", {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}, body)
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError("groq returned no usable content") from e
        u = data.get("usage", {})
        return LLMResult((text or "").strip(), self.name, self.model, u.get("prompt_tokens", 0), u.get("completion_tokens", 0))


class FallbackLLM:
    def __init__(self, providers):
        self.providers = providers
        self.name = "+".join(p.name for p in providers)

    def generate(self, *a, **kw) -> LLMResult:
        err = None
        for p in self.providers:
            try:
                return p.generate(*a, **kw)
            except LLMError as e:
                err = e
        raise err or LLMError("no provider")


def get_llm():
    """Returns a provider (or None => extractive mode)."""
    mode = settings.llm_provider.lower()
    ps = []
    if mode in ("auto", "gemini") and settings.gemini_api_key:
        ps.append(GeminiProvider(settings.gemini_api_key, settings.gemini_model))
    if mode in ("auto", "groq") and settings.groq_api_key:
        ps.append(GroqProvider(settings.groq_api_key, settings.groq_model))
    if mode == "none" or not ps:
        return None
    return ps[0] if len(ps) == 1 else FallbackLLM(ps)


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)
