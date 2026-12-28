"""Native OpenAI backend (provider-neutrality P3).

Sibling of :mod:`xlii.anthropic_native` and :mod:`xlii.gemini_native`:
first-class OpenAI brain speaking OpenAI's API with:
- Automatic ``max_completion_tokens`` translation for o-series and GPT-5 models
- ``reasoning_effort`` knob mapping + ``last_effort`` telemetry
- Streaming usage (``stream_options={"include_usage": True}``) and cached/reasoning
  token reporting
- Native vision capability, context-window reporting, and stock ladder support
- Server tools (``web_search`` and ``code_execute`` via Responses API)
- Full typed error mapping (``GigAuth`` / ``GigQuota`` / ``GigThrottled`` /
  ``GigError``) with API key scrubbing
"""

from __future__ import annotations

from typing import Any, Optional

from xlii.chat_backend import (
    GIG_CAPABILITIES,
    ChatBackend,
    GigAuth,
    GigError,
    GigQuota,
    GigThrottled,
    _strip_reasoning_content,
    gig_status_error,
)
from xlii.openai_caps import model_caps, uses_max_completion_tokens

DEFAULT_BASE = "https://api.openai.com/v1"
_MAX_RETRIES = 2


class OpenAINativeBackend(ChatBackend):
    """Gig or home brain speaking OpenAI's native API."""

    kind = "openai_native"
    capabilities = GIG_CAPABILITIES
    takes_system_rail = True
    supports_prefix_cache = True

    def __init__(
        self,
        *,
        label: str,
        model: str,
        api_key: str,
        base_url: str = DEFAULT_BASE,
        temperature: Optional[float] = None,
        thinking: Optional[str] = None,
        effort: Optional[str] = None,
        thinking_display: Optional[str] = None,
        max_tokens: Optional[int] = None,
        http_client: Any = None,
    ) -> None:
        self.label = label
        self.model = model
        self._api_key = api_key
        self.base_url = (base_url or DEFAULT_BASE).rstrip("/")
        self.temperature = temperature
        self.thinking = thinking
        self.effort = effort
        self.thinking_display = thinking_display
        self.max_tokens = max_tokens
        self.last_effort: Optional[str] = None
        self.http_client = http_client
        self._client: Any = None

    @property
    def client(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            kwargs: dict[str, Any] = {
                "api_key": self._api_key,
                "base_url": self.base_url,
                "max_retries": _MAX_RETRIES,
            }
            if self.http_client is not None:
                kwargs["http_client"] = self.http_client
            self._client = OpenAI(**kwargs)
        return self._client

    def allows_tool(self, name: str) -> bool:
        """``web_search`` and ``code_execute`` run on OpenAI's Responses server
        tools (:mod:`xlii.openai_server_tools`); ``x_search`` stays off."""
        if name in ("web_search", "code_execute"):
            return True
        return super().allows_tool(name)

    def sees_images(self) -> Optional[bool]:
        caps = model_caps(self.model)
        if caps is not None:
            return caps.supports_vision
        from xlii.multimodal import model_supports_vision

        return model_supports_vision(self.model)

    def context_window(self, model: str = "") -> Optional[int]:
        caps = model_caps(model or self.model)
        if caps is not None and caps.input_limit:
            return caps.input_limit
        from xlii.session_meter import context_window as meter_window

        return meter_window(model or self.model)

    def _scrub(self, text: str) -> str:
        from xlii.key_scrub import scrub

        secrets = [self._api_key] if self._api_key else []
        return scrub(text, secrets)

    def _gig_error(self, e: Exception, model: str) -> GigError:
        import openai

        where = f"{self.label}/{model}"
        if isinstance(e, GigError):
            return e
        if isinstance(e, openai.APIStatusError):
            resp = getattr(e, "response", None)
            headers = getattr(resp, "headers", None)
            status = getattr(e, "status_code", None)
            text = self._scrub(str(e))
            body = getattr(e, "body", None)
            if body and str(body) not in text:
                text = self._scrub(f"{text} {str(body)[:300]}")
            code = getattr(e, "code", None) or ""
            if not code and isinstance(body, dict):
                err = body.get("error") if isinstance(body.get("error"), dict) else body
                code = str(err.get("code") or err.get("type") or "")
            typed = gig_status_error(where, status, text, headers, code=str(code))
            if typed is not None:
                return typed
            if isinstance(e, (openai.AuthenticationError, openai.PermissionDeniedError)):
                return GigAuth(f"{where}: {text}"[:500])
            if isinstance(e, openai.RateLimitError):
                from xlii.failure_class import looks_like_quota, retry_after

                after = retry_after(headers)
                if looks_like_quota(text, str(code)):
                    return GigQuota(f"{where}: quota spent (429) — {text}"[:500], retry_after=after)
                return GigThrottled(f"{where}: rate limited (429) — {text}"[:500], retry_after=after)
            return GigError(f"{where}: HTTP {status} — {text}"[:500])
        if isinstance(e, openai.APITimeoutError):
            return GigError(f"{where}: timed out after {_MAX_RETRIES} retries")
        if isinstance(e, openai.APIConnectionError):
            return GigError(self._scrub(f"{where}: network error — {e}")[:500])
        if isinstance(e, openai.APIError):
            return GigError(self._scrub(f"{where}: {e}")[:500])
        return GigError(self._scrub(f"{where}: {type(e).__name__}: {e}")[:500])

    def create(self, **kwargs: Any) -> Any:
        from xlii.power import assert_live

        assert_live(what="openai chat completion")
        target_model = str(kwargs.get("model") or self.model)
        kwargs["model"] = target_model

        kwargs.pop("extra_headers", None)
        kwargs.pop("system_rail", None)
        kwargs.pop("system_tails", None)
        kwargs.pop("thinking_replay", None)
        kwargs.pop("temperature", None)

        caps = model_caps(target_model)
        if self.temperature is not None and (caps is None or caps.sampling):
            kwargs["temperature"] = self.temperature

        if self.effort and "reasoning_effort" not in kwargs:
            eff = self.effort
            if caps is not None and caps.effort and eff not in caps.effort:
                eff = "high" if eff in ("xhigh", "max") and "high" in caps.effort else caps.effort[-1]
            kwargs["reasoning_effort"] = eff
            self.last_effort = eff
        else:
            self.last_effort = kwargs.get("reasoning_effort")

        if self.max_tokens is not None and "max_tokens" not in kwargs and "max_completion_tokens" not in kwargs:
            kwargs["max_tokens"] = self.max_tokens

        if ("max_tokens" in kwargs
                and "max_completion_tokens" not in kwargs
                and uses_max_completion_tokens(target_model)):
            kwargs["max_completion_tokens"] = kwargs.pop("max_tokens")

        if kwargs.get("stream") and "stream_options" not in kwargs:
            kwargs["stream_options"] = {"include_usage": True}

        if "messages" in kwargs:
            kwargs["messages"] = _strip_reasoning_content(kwargs["messages"])

        try:
            return self.client.chat.completions.create(**kwargs)
        except Exception as e:
            raise self._gig_error(e, target_model) from e
