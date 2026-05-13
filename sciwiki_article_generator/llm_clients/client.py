"""
Unified LLM client. Selects between API and local Hugging Face model
based on USE_LLM flag, or returns a no-op stub if USE_LLM == 'none'.
"""
from __future__ import annotations

import logging
import os
from typing import Protocol

from config import flags

log = logging.getLogger(__name__)


class LLMClient(Protocol):
    def complete(self, prompt: str, **kwargs) -> str: ...


class NoOpLLM:
    """Used when USE_LLM == 'none'. Returns prompt input unchanged."""

    def complete(self, prompt: str, **kwargs) -> str:
        log.debug("NoOpLLM.complete called; LLM disabled.")

        return prompt


class AnthropicAPIClient:
    def __init__(self, model: str):
        self.model = model
        self._client = None

    def _ensure(self):
        if self._client is not None:
            return
        try:
            import anthropic
            self._client = anthropic.Anthropic(
                api_key=os.environ.get("ANTHROPIC_API_KEY")
            )
        except Exception as e:
            log.error("anthropic SDK not available: %s", e)
            raise

    def complete(self, prompt: str, **kwargs) -> str:
        self._ensure()
        msg = self._client.messages.create(
            model=self.model,
            max_tokens=kwargs.get("max_tokens", 1024),
            messages=[{"role": "user", "content": prompt}],
        )
        return msg.content[0].text


class OpenAIAPIClient:
    def __init__(self, model: str):
        self.model = model
        self._client = None

    def _ensure(self):
        if self._client is not None:
            return
        from openai import OpenAI
        self._client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))

    def complete(self, prompt: str, **kwargs) -> str:
        self._ensure()
        r = self._client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=kwargs.get("max_tokens", 1024),
        )
        return r.choices[0].message.content


class GeminiAPIClient:
    def __init__(self, model: str):
        self.model = model
        self._client = None

    def _ensure(self):
        if self._client is not None:
            return
        import google.generativeai as genai
        genai.configure(api_key=os.environ.get("GOOGLE_API_KEY"))
        self._client = genai.GenerativeModel(self.model)

    def complete(self, prompt: str, **kwargs) -> str:
        self._ensure()
        r = self._client.generate_content(prompt)
        return r.text


class SarvamAPIClient:
    """Sarvam AI hosted LLM (chat completion API)."""

    def __init__(self, model: str):
        self.model = model
        self.api_key = os.environ.get("SARVAM_API_KEY", flags.SARVAM_API_KEY)
        self.url     = os.environ.get(
            "SARVAM_CHAT_URL",
            "https://api.sarvam.ai/v1/chat/completions",
        )

    def complete(self, prompt: str, **kwargs) -> str:
        import requests
        r = requests.post(
            self.url,
            headers={"api-subscription-key": self.api_key,
                     "Content-Type": "application/json"},
            json={
                "model": self.model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": kwargs.get("max_tokens", 1024),
            },
            timeout=flags.HTTP_TIMEOUT,
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


class OllamaAPIClient:
    """Locally-served LLM via Ollama HTTP API. Free, runs on your box."""

    def __init__(self, model: str = None):
        self.model = model or flags.LLM_OLLAMA_MODEL
        self.host  = flags.LLM_OLLAMA_HOST

    def complete(self, prompt: str, **kwargs) -> str:
        import requests
        r = requests.post(
            f"{self.host}/api/generate",
            json={
                "model":  self.model,
                "prompt": prompt,
                "stream": False,
                "options": {"num_predict": kwargs.get("max_tokens", 1024)},
            },
            timeout=kwargs.get("timeout", 120),
        )
        r.raise_for_status()
        return r.json().get("response", "")


class HuggingFaceLLM:
    """Local HF model. Uses transformers pipeline."""

    def __init__(self, model_name: str, device: str = "cuda"):
        self.model_name = model_name
        self.device = device
        self.pipe = None

    def _ensure(self):
        if self.pipe is not None:
            return
        from transformers import pipeline
        self.pipe = pipeline(
            "text-generation",
            model=self.model_name,
            device_map=self.device if self.device != "cpu" else None,
        )
        log.info("Loaded HF model %s on %s", self.model_name, self.device)

    def complete(self, prompt: str, **kwargs) -> str:
        self._ensure()
        out = self.pipe(
            prompt,
            max_new_tokens=kwargs.get("max_tokens", 512),
            do_sample=False,
            return_full_text=False,
        )
        return out[0]["generated_text"]


_API_CLIENTS = {
    "anthropic": AnthropicAPIClient,
    "openai":    OpenAIAPIClient,
    "gemini":    GeminiAPIClient,
    "sarvam":    SarvamAPIClient,
    "ollama":    OllamaAPIClient,
}


_singleton: LLMClient | None = None


def get_llm_client() -> LLMClient:
    global _singleton
    if _singleton is not None:
        return _singleton

    if flags.USE_LLM == "none":
        _singleton = NoOpLLM()
    elif flags.USE_LLM == "api":
        cls = _API_CLIENTS.get(flags.LLM_API_PROVIDER, AnthropicAPIClient)

        model = (flags.LLM_OLLAMA_MODEL
                 if flags.LLM_API_PROVIDER == "ollama"
                 else flags.LLM_API_MODEL)
        _singleton = cls(model)
    elif flags.USE_LLM == "model":
        _singleton = HuggingFaceLLM(flags.LLM_HF_MODEL, flags.LLM_HF_DEVICE)
    else:
        raise ValueError(f"Bad USE_LLM value: {flags.USE_LLM}")

    return _singleton


def llm_enabled() -> bool:
    return flags.USE_LLM in ("api", "model")
