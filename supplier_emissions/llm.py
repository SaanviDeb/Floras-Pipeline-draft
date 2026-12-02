import json
import re


class LLM:
    """Thin optional wrapper. Every caller must work when `available` is False."""

    def __init__(self, api_key: str | None, model: str):
        self.model, self.client = model, None
        if api_key:
            try:
                import anthropic
                self.client = anthropic.Anthropic(api_key=api_key)
            except ImportError:
                pass

    @property
    def available(self) -> bool:
        return self.client is not None

    def complete_json(self, prompt: str, max_tokens: int = 600) -> dict | None:
        if not self.client:
            return None
        msg = self.client.messages.create(
            model=self.model, max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}])
        text = "".join(getattr(b, "text", "") for b in msg.content)
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            return None