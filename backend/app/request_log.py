"""Request logging, kept in two logs so incoming and outgoing traffic are easy to tell apart.

    app.access    incoming: one line per request this API answers
                  INFO:     app.access - POST /api/sessions/42/messages 200 1834ms client=127.0.0.1
    app.outbound  outgoing: one line per HTTP call the backend makes (LLM APIs, Qwen host, NCERT embedder)
                  INFO:     app.outbound - POST https://x.hf.space/gradio_api/call/predict 200 912ms

Lines hold no bodies, headers or query strings, so learner messages and API keys stay out of the logs.
Times run until the response starts; for a streamed reply that is the first chunk, not the whole stream.

    app.qwen_body debugging only, off by default: QWEN_LOG_BODY=on logs the JSON body of each request to our
                  Qwen model (the prompt, textbook passage, chat history and learner message). Never headers, so
                  the API key stays out. Bodies hold learner messages: keep it off in production.
    app.planner_body debugging only, off by default: PLANNER_LOG_BODY=on logs each request to the v2 planner model
                  (Gemini by default): model, system instruction, max output tokens and the JSON prompt (state,
                  recent chat, message, options, allowed moves, answer key). Keep it off in production.
"""
import json
import logging
import os
import time
from functools import wraps
from urllib.parse import urlsplit

from starlette.requests import Request

access_log = logging.getLogger("app.access")
outbound_log = logging.getLogger("app.outbound")
body_log = logging.getLogger("app.qwen_body")
planner_body_log = logging.getLogger("app.planner_body")


def _on(var: str) -> bool:
    return os.getenv(var, "off").strip().lower() in ("on", "1", "true", "yes")


def log_qwen_body(url: str, body: dict) -> None:
    """Log a request body sent to the Qwen model when QWEN_LOG_BODY=on (see the module docstring). The body is
    printed as sent, as indented JSON; a Gradio call's history argument stays a JSON string, as it is sent."""
    if not _on("QWEN_LOG_BODY"):
        return
    body_log.info("POST %s body:\n%s", _clean(url), json.dumps(body, ensure_ascii=False, indent=2))


def log_planner_body(provider: str, body: dict) -> None:
    """Log a request sent to the v2 planner model when PLANNER_LOG_BODY=on (see the module docstring), as
    indented JSON. The prompt is a JSON string when sent; it is shown parsed here so it is readable."""
    if not _on("PLANNER_LOG_BODY"):
        return
    planner_body_log.info("planner request (%s):\n%s", provider, json.dumps(body, ensure_ascii=False, indent=2))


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
def _outbound(method: str, url: str, status, start: float) -> None:
    failed = status >= 400 if isinstance(status, int) else status != "?"  # a string other than "?" is an error name
    level = logging.WARNING if failed else logging.INFO
    outbound_log.log(level, "%s %s %s %dms", method, _clean(url), status, _ms(start))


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
        _outbound(method, url, getattr(response, "status", None) or "?", start)
        return response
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
