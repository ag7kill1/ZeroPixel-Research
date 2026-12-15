"""Pure-text chat adapter and network-free transport for protocol tests."""

import http.client
import json
import queue
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass
from typing import Protocol

DEEPSEEK_BASE = "https://api.deepseek.com"
DEEPSEEK_ENDPOINT = DEEPSEEK_BASE + "/chat/completions"
RESPONSE_LIMIT = 1024 * 1024
LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}\Z")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def canonical_messages(messages):
    if not isinstance(messages, (list, tuple)) or not messages:
        raise ValueError("Expected explicit, nonempty messages")
    result = []
    for entry in messages:
        if (not isinstance(entry, dict) or entry.keys() != {"role", "content"}
                or entry["role"] not in ("system", "user", "assistant")
                or not isinstance(entry["content"], str)):
            raise ValueError("Only system, user and assistant text messages are supported")
        result.append({"role": entry["role"], "content": entry["content"]})
    return result


def endpoint_for(base_url):
    if not isinstance(base_url, str) or any(ord(char) <= 32 or ord(char) >= 127 for char in base_url):
        raise ValueError("Expected an HTTPS base URL")
    try:
        parts = urllib.parse.urlsplit(base_url)
        port = parts.port
    except ValueError as exc:
        raise ValueError("Invalid HTTPS base URL") from exc
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or "?" in base_url or "#" in base_url
            or "\\" in base_url or port == 0):
        raise ValueError("Expected an HTTPS base URL without credentials, queries or fragments")
    return base_url.rstrip("/") + "/chat/completions"


@dataclass(frozen=True)
class Options:
    model: str = "deepseek-flash"
    max_tokens: int = 32
    thinking: bool | None = False
    temperature: float | None = None
    seed: int | None = None

    def __post_init__(self):
        if not isinstance(self.model, str) or not LABEL.fullmatch(self.model):
            raise ValueError("Invalid model identifier")
        if type(self.max_tokens) is not int or self.max_tokens < 1:
            raise ValueError("max_tokens must be positive")
        if self.thinking is not None and type(self.thinking) is not bool:
            raise ValueError("thinking must be boolean or null")
        if self.temperature is not None and (
            type(self.temperature) not in (float, int) or not 0 <= self.temperature <= 2
        ):
            raise ValueError("temperature must be in [0, 2]")
        if self.seed is not None and type(self.seed) is not int:
            raise ValueError("seed must be an integer")


@dataclass(frozen=True)
class Prepared:
    endpoint: str
    body: bytes
    params: dict


@dataclass(frozen=True)
class HTTPReply:
    status: int
    body: bytes
    request_id: str | None = None
    complete: bool = True
    known_unbilled: bool = False


class TransportError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class Transport(Protocol):
    def send(self, endpoint: str, body: bytes, timeout: float) -> HTTPReply: ...


class MockTransport:
    live = False

    def __init__(self, replies):
        self._replies = deque(replies)
        self.requests = []

    def send(self, endpoint, body, timeout):
        self.requests.append((endpoint, body, timeout))
        if not self._replies:
            raise TransportError("mock_script_exhausted")
        reply = self._replies.popleft()
        if isinstance(reply, TransportError):
            raise reply
        return reply


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HTTPSTransport:
    """A single approved HTTPS destination. No redirects, proxy discovery or retries."""

    live = True

    def __init__(self, endpoint, *, approved_endpoint, confirmed, api_key):
        if not confirmed or endpoint != approved_endpoint:
            raise ValueError("Live transport requires explicit endpoint approval")
        if endpoint_for(endpoint.removesuffix("/chat/completions")) != endpoint:
            raise ValueError("Invalid approved endpoint")
        if not isinstance(api_key, str) or not api_key or not api_key.isascii() or any(
            ord(char) <= 32 or ord(char) == 127 for char in api_key
        ):
            raise ValueError("An API credential is required in the live process environment")
        self._endpoint = endpoint
        self._key = api_key
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        )

    def send(self, endpoint, body, timeout):
        if endpoint != self._endpoint:
            raise TransportError("endpoint_not_approved")
        result = queue.Queue(maxsize=1)

        def perform():
            try:
                result.put(self._exchange(endpoint, body, timeout))
            except (TimeoutError, urllib.error.URLError, OSError, http.client.HTTPException) as exc:
                reason = getattr(exc, "reason", exc)
                result.put(TransportError("timeout" if isinstance(reason, TimeoutError) else "connection_failed"))
            except Exception:
                result.put(TransportError("transport_failure"))

        # Bound the caller's wait even when DNS or a slow HTTP read outlasts a
        # socket timeout. A remote completion could still be billed.
        threading.Thread(target=perform, daemon=True).start()
        try:
            reply = result.get(timeout=timeout)
        except queue.Empty as exc:
            raise TransportError("timeout") from exc
        if isinstance(reply, TransportError):
            raise reply
        return reply

    def _exchange(self, endpoint, body, timeout):
        request = urllib.request.Request(endpoint, data=body, method="POST", headers={
            "Authorization": "Bearer " + self._key, "Content-Type": "application/json",
            "Accept": "application/json", "Accept-Encoding": "identity",
        })
        try:
            response = self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            data = response.read(RESPONSE_LIMIT + 1)
            return HTTPReply(response.getcode(), data, response.headers.get("x-request-id"),
                             complete=len(data) <= RESPONSE_LIMIT)


@dataclass(frozen=True)
class Result:
    status: int | None = None
    error: str | None = None
    text: str | None = None
    finish_reason: str | None = None
    model: str | None = None
    model_version: str | None = None
    system_fingerprint: str | None = None
    response_id: str | None = None
    request_id: str | None = None
    usage: dict | None = None
    response_bytes: int | None = None
    response_complete: bool = False
    elapsed_ms: float = 0.0
    known_unbilled: bool = False

    @property
    def may_retry(self):
        return self.status == 429 or self.status in (500, 502, 503, 504) or self.error in (
            "timeout", "connection_failed",
        )


class ModelAdapter(Protocol):
    provider: str
    endpoint: str
    supports_tools: bool
    live: bool

    def prepare(self, messages, options: Options) -> Prepared: ...
    def send(self, request: Prepared, timeout: float) -> Result: ...


def _reject_constant(_):
    raise ValueError("Invalid JSON constant")


class ChatCompletionsAdapter:
    provider = "openai-compatible"
    supports_tools = False
    supports_seed = False
    supports_thinking = False

    def __init__(self, base_url, transport: Transport):
        self.endpoint = endpoint_for(base_url)
        self._transport = transport
        self.live = getattr(transport, "live", False)

    def prepare(self, messages, options):
        params = {"model": options.model, "max_tokens": options.max_tokens, "stream": False}
        if options.thinking is not None:
            if not self.supports_thinking:
                raise ValueError("This adapter does not accept a thinking option")
            params["thinking"] = {"type": "enabled" if options.thinking else "disabled"}
        if options.temperature is not None:
            if self.supports_thinking and options.thinking is not False:
                raise ValueError("DeepSeek temperature requires thinking to be explicitly disabled")
            params["temperature"] = options.temperature
        if options.seed is not None and self.supports_seed:
            params["seed"] = options.seed
        return Prepared(self.endpoint, json_bytes({**params, "messages": canonical_messages(messages)}), params)

    def send(self, request, timeout):
        start = time.monotonic()
        try:
            reply = self._transport.send(request.endpoint, request.body, timeout)
        except TransportError as exc:
            return Result(error=exc.code, elapsed_ms=1000 * (time.monotonic() - start))
        elapsed_ms = 1000 * (time.monotonic() - start)
        common = dict(status=reply.status, request_id=reply.request_id, response_bytes=len(reply.body),
                      response_complete=reply.complete, elapsed_ms=elapsed_ms,
                      known_unbilled=reply.known_unbilled)
        data = {}
        parsed = False
        if reply.complete:
            try:
                decoded = json.loads(reply.body.decode("utf-8"), parse_constant=_reject_constant)
                parsed = True
                if isinstance(decoded, dict):
                    data = decoded
            except (ValueError, RecursionError):
                pass
        usage = data.get("usage")
        common.update(usage=usage if isinstance(usage, dict) else None, model=data.get("model"),
                      model_version=data.get("model_version"), system_fingerprint=data.get("system_fingerprint"),
                      response_id=data.get("id"))
        if not 200 <= reply.status < 300:
            return Result(error=f"http_{reply.status}", **common)
        if not reply.complete:
            return Result(error="response_limit", **common)
        if not parsed:
            return Result(error="invalid_json", **common)
        choices = data.get("choices")
        choice = choices[0] if isinstance(choices, list) and len(choices) == 1 else None
        message = choice.get("message") if isinstance(choice, dict) else None
        finish = choice.get("finish_reason") if isinstance(choice, dict) else None
        if isinstance(finish, str):
            common["finish_reason"] = finish
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            return Result(error="invalid_completion", **common)
        if message.get("tool_calls") or message.get("function_call"):
            return Result(error="unexpected_tool_call", **common)
        if not isinstance(finish, str):
            return Result(error="invalid_finish_reason", **common)
        return Result(text=message["content"], **common)


class DeepSeekAdapter(ChatCompletionsAdapter):
    provider = "deepseek"
    supports_thinking = True
