"""Request logging, kept in two logs so incoming and outgoing traffic are easy to tell apart.

    app.access    incoming: one line per request this API answers
                  INFO:     app.access - POST /api/sessions/42/messages 200 1834ms client=127.0.0.1
    app.outbound  outgoing: one line per HTTP call the backend makes (LLM APIs, Qwen host, NCERT embedder)
                  INFO:     app.outbound - POST https://x.hf.space/gradio_api/call/predict 200 912ms

Lines hold no bodies, headers or query strings, so learner messages and API keys stay out of the logs.
Times run until the response starts; for a streamed reply that is the first chunk, not the whole stream.

Each outbound call is also reported to the current tutoring turn (services/trace.call) so the reply can show
where its time went. For urllib calls that time runs until the response is closed, so it includes reading the
body (a Gradio result stream arrives in the body).

    app.qwen_body debugging only, off by default: QWEN_LOG_BODY=on logs the JSON body of each request to our
                  Qwen model (the prompt, textbook passage, chat history and learner message). Never headers, so
                  the API key stays out. Bodies hold learner messages: keep it off in production.
"""
import json
import logging
import os
import time
from functools import wraps
from urllib.parse import urlsplit

from starlette.requests import Request

from .services import trace

access_log = logging.getLogger("app.access")
outbound_log = logging.getLogger("app.outbound")
body_log = logging.getLogger("app.qwen_body")


def log_qwen_body(url: str, body: dict) -> None:
    """Log a request body sent to the Qwen model when QWEN_LOG_BODY=on (see the module docstring). The body is
    printed as sent, as indented JSON; a Gradio call's history argument stays a JSON string, as it is sent."""
    if os.getenv("QWEN_LOG_BODY", "off").strip().lower() not in ("on", "1", "true", "yes"):
        return
    body_log.info("POST %s body:\n%s", _clean(url), json.dumps(body, ensure_ascii=False, indent=2))


def _ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


def _clean(url: str) -> str:
    """scheme://host/path, without credentials, query or fragment."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return f"{parts.scheme}://{host}{parts.path}"


# ── Incoming ─────────────────────────────────────────────────────────────────
async def access_middleware(request: Request, call_next):
    start = time.perf_counter()
    client = request.client.host if request.client else "-"
    try:
        response = await call_next(request)
    except Exception:
        access_log.error("%s %s 500 %dms client=%s (unhandled error)", request.method, request.url.path, _ms(start), client)
        raise
    access_log.info("%s %s %d %dms client=%s", request.method, request.url.path, response.status_code, _ms(start), client)
    return response


# ── Outgoing ─────────────────────────────────────────────────────────────────
def service_name(method: str, url: str) -> str:
    """A short, student-safe name for an outbound call: which model or service it went to."""
    parts = urlsplit(url)
    host, path = parts.hostname or "", parts.path
    if path.endswith("/embed"):
        return "NCERT embedder"
    if "/gradio_api/call/" in path:                       # Hugging Face Space: send the prompt, then read the reply
        return "Qwen (send)" if method == "POST" else "Qwen (reply)"
    if path.endswith("/predict"):
        return "Qwen"
    for needle, name in (("googleapis.com", "Gemini"), ("openai.com", "OpenAI"), ("anthropic.com", "Anthropic"),
                         (":11434", "Ollama")):
        if needle in host or needle in parts.netloc:
            return name
    return host or "external service"


def _outbound(method: str, url: str, status, start: float, *, report: bool = True) -> None:
    failed = status >= 400 if isinstance(status, int) else status != "?"  # a string other than "?" is an error name
    level = logging.WARNING if failed else logging.INFO
    outbound_log.log(level, "%s %s %s %dms", method, _clean(url), status, _ms(start))
    if report:
        trace.call(service_name(method, url), _ms(start), status)


class _Timed:
    """A urllib response that reports its call to the current turn when it is closed, body read included."""

    def __init__(self, response, method: str, url: str, status, start: float):
        self._response, self._done = response, False
        self._call = (method, url, status, start)

    def _report(self) -> None:
        if not self._done:
            self._done = True
            method, url, status, start = self._call
            trace.call(service_name(method, url), _ms(start), status)

    def close(self):
        try:
            return self._response.close()
        finally:
            self._report()

    def __enter__(self):
        self._response.__enter__()
        return self

    def __exit__(self, *exc):
        try:
            return self._response.__exit__(*exc)
        finally:
            self._report()

    def __iter__(self):
        return iter(self._response)

    def __getattr__(self, name):
        return getattr(self._response, name)


def logged(open_request):
    """Wrap a urllib opener (urlopen or build_opener(...).open) so each call is logged."""
    @wraps(open_request)
    def call(request, *args, **kwargs):
        method = request.get_method() if hasattr(request, "get_method") else "GET"
        url = request.full_url if hasattr(request, "full_url") else str(request)
        start = time.perf_counter()
        try:
            response = open_request(request, *args, **kwargs)
        except Exception as e:  # urllib's HTTPError carries the status in .code
            _outbound(method, url, getattr(e, "code", None) or type(e).__name__, start)
            raise
        status = getattr(response, "status", None) or "?"
        _outbound(method, url, status, start, report=False)  # the turn gets the full time when it is closed
        return _Timed(response, method, url, status, start)
    return call


def install_httpx_logging() -> None:
    """The Gemini, OpenAI and Anthropic SDKs send through httpx; log every request they make, retries included.
    httpx has no global hook, so this wraps Client.send and AsyncClient.send once per process."""
    try:
        import httpx
    except ImportError:  # none of the SDKs is installed
        return
    if getattr(httpx.Client.send, "_outbound_logged", False):
        return
    sync_send, async_send = httpx.Client.send, httpx.AsyncClient.send

    @wraps(sync_send)
    def send(self, request, *args, **kwargs):
        start = time.perf_counter()
        try:
            response = sync_send(self, request, *args, **kwargs)
        except Exception as e:
            _outbound(request.method, str(request.url), type(e).__name__, start)
            raise
        _outbound(request.method, str(request.url), response.status_code, start)
        return response

    @wraps(async_send)
    async def asend(self, request, *args, **kwargs):
        start = time.perf_counter()
        try:
            response = await async_send(self, request, *args, **kwargs)
        except Exception as e:
            _outbound(request.method, str(request.url), type(e).__name__, start)
            raise
        _outbound(request.method, str(request.url), response.status_code, start)
        return response

    send._outbound_logged = asend._outbound_logged = True
    httpx.Client.send, httpx.AsyncClient.send = send, asend
