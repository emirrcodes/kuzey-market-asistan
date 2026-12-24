"""OpenAI uyumlu API istemcisi. Ayarların tamamı ortam değişkenlerinden okunur."""

import json
import os

from openai import APIConnectionError, OpenAI, OpenAIError

DEFAULT_BASE_URL = "https://teb-arf.ahmetemirarslan.com/v1"
DEFAULT_MODEL = "gpt-6.1-terra"
DEFAULT_EFFORT = "low"
MAX_OUTPUT_TOKENS = 8_000  # akıl yürütme tokenları dahil


class LLMError(Exception):
    """Modele ulaşılamadı ya da kullanılabilir bir yanıt gelmedi."""


class LLM:
    def __init__(self):
        api_key = os.environ.get("LLM_API_KEY")
        if not api_key:
            raise LLMError("LLM_API_KEY ortam değişkeni tanımlı değil. Kurulum adımları README'de.")
        self.model = os.environ.get("LLM_MODEL") or DEFAULT_MODEL
        self.effort = os.environ.get("LLM_REASONING_EFFORT") or DEFAULT_EFFORT
        base_url = os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL
        self.client = OpenAI(api_key=api_key, base_url=base_url, timeout=90, max_retries=4)
        self.usage = {"input": 0, "cached": 0, "output": 0}

    def complete(self, messages: list[dict], schema: dict) -> dict:
        """Verilen JSON şemasına uyan yanıtı sözlük olarak döndürür."""
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                reasoning_effort=self.effort,
                max_completion_tokens=MAX_OUTPUT_TOKENS,
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "yanit", "strict": True, "schema": schema},
                },
            )
        except APIConnectionError as error:
            raise LLMError("Modele bağlanılamadı. İnternet bağlantınızı ve LLM_BASE_URL değerini kontrol edin.") from error
        except OpenAIError as error:
            raise LLMError(str(error)) from error
        self._count(response.usage)
        try:
            return json.loads(response.choices[0].message.content)
        except (TypeError, IndexError, json.JSONDecodeError) as error:
            raise LLMError("Model geçerli bir yanıt döndürmedi.") from error

    def _count(self, usage):
        if usage is None:
            return
        details = usage.prompt_tokens_details
        self.usage["input"] += usage.prompt_tokens
        self.usage["cached"] += (details.cached_tokens or 0) if details else 0
        self.usage["output"] += usage.completion_tokens
