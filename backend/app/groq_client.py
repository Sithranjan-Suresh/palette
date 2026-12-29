import os
import time

from groq import APIError, Groq
from groq import RateLimitError as GroqRateLimitError

# Groq shut down llama-3.3-70b-versatile for free and developer accounts on
# 2026-08-16 and names openai/gpt-oss-120b as a replacement:
# https://console.groq.com/docs/deprecations
# Set GROQ_MODEL to switch models without a code change next time.
MODEL_NAME = os.environ.get("GROQ_MODEL") or "openai/gpt-oss-120b"
# Groq counts limits per model, and one menu refresh can use up a minute's worth.
# When the main model is limited or down, the same prompt goes to this one.
FALLBACK_MODEL = os.environ.get("GROQ_FALLBACK_MODEL") or "openai/gpt-oss-20b"
# If both models are limited, wait at most this long before telling the user.
MAX_WAIT_SECONDS = 10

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
        # The SDK's own retries sleep for as long as Groq asks (up to a minute
        # each), which looks like a frozen page. chat_json handles limits instead.
        _client = Groq(api_key=api_key, timeout=30, max_retries=0)
    return _client


class PaletteRateLimitError(Exception):
    """Raised when every model is over a Groq rate limit (per minute or per day)."""

    def __init__(self, message: str = "", retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class PaletteModelError(Exception):
    """Raised when Groq rejects or fails a request for any other reason."""


def _retry_after(exc: GroqRateLimitError) -> float | None:
    try:
        return float(exc.response.headers.get("retry-after"))
    except (TypeError, ValueError):
        return None


def _complete(model: str, system_prompt: str, user_prompt: str) -> str:
    # gpt-oss models think before answering; keep that short so tweaks stay fast.
    extra = {"reasoning_effort": "low"} if model.startswith("openai/gpt-oss") else None
    completion = get_client().chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
        temperature=0.8,
        extra_body=extra,
    )
    return completion.choices[0].message.content or ""


def chat_json(system_prompt: str, user_prompt: str) -> str:
    """Raw JSON text from the main model, or from the fallback if that one fails.

    If a rate limit stopped every model, waits once when the wait is short.
    """
    models = list(dict.fromkeys([MODEL_NAME, FALLBACK_MODEL]))
    waited = False
    while True:
        limits: list[GroqRateLimitError] = []
        last_error: APIError | None = None
        for model in models:
            try:
                return _complete(model, system_prompt, user_prompt)
            except GroqRateLimitError as exc:
                limits.append(exc)
            except APIError as exc:
                last_error = exc
        if not limits:
            raise PaletteModelError(str(last_error)) from last_error

        waits = [w for w in map(_retry_after, limits) if w is not None]
        wait = min(waits) if waits else None
        if waited or wait is None or wait > MAX_WAIT_SECONDS:
            raise PaletteRateLimitError(str(limits[-1]), wait) from limits[-1]
        time.sleep(wait)
        waited = True
