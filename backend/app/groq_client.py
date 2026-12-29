import os

from groq import APIError, Groq
from groq import RateLimitError as GroqRateLimitError

# Groq shut down llama-3.3-70b-versatile for free and developer accounts on
# 2026-08-16 and names openai/gpt-oss-120b as a replacement:
# https://console.groq.com/docs/deprecations
# Set GROQ_MODEL to switch models without a code change next time.
MODEL_NAME = os.environ.get("GROQ_MODEL") or "openai/gpt-oss-120b"

_client: Groq | None = None


class PaletteConfigError(Exception):
    """Raised when the server has no Groq API key."""


def get_client() -> Groq:
    global _client
    if _client is None:
        api_key = os.environ.get("GROQ_API_KEY")
        if not api_key:
            raise PaletteConfigError(
                "GROQ_API_KEY is not set. Set it in backend/.env (see .env.example)."
            )
        _client = Groq(api_key=api_key, timeout=30)
    return _client


class PaletteRateLimitError(Exception):
    """Raised when a Groq rate limit (per minute or per day) is hit."""


class PaletteModelError(Exception):
    """Raised when Groq rejects or fails a request for any other reason."""


def chat_json(system_prompt: str, user_prompt: str) -> str:
    """Call Groq chat completions with JSON mode, return raw JSON string content."""
    client = get_client()
    # gpt-oss models think before answering; keep that short so tweaks stay fast.
    extra = {"reasoning_effort": "low"} if MODEL_NAME.startswith("openai/gpt-oss") else None
    try:
        completion = client.chat.completions.create(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0.8,
            extra_body=extra,
        )
    except GroqRateLimitError as exc:
        raise PaletteRateLimitError(str(exc)) from exc
    except APIError as exc:
        raise PaletteModelError(str(exc)) from exc
    return completion.choices[0].message.content or ""
