import logging
import os
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from math import ceil

from tutor.storage import digest, transaction

logger = logging.getLogger(__name__)


class DailyLimitReached(Exception):
    pass


class GeminiBackoff(Exception):
    def __init__(self, retry_at, *, quota_dimensions=(), source="cooldown"):
        self.retry_at = retry_at
        self.quota_dimensions = quota_dimensions
        self.source = source
        super().__init__("Gemini is temporarily rate limited.")


def automatic_retry_time(earliest, turn, retry_failed_at=None):
    if retry_failed_at is not None:
        earliest = max(earliest, retry_failed_at + timedelta(seconds=8))
    # Spread automatic retries from the same quota window. Manual retries keep the provider deadline.
    return earliest + timedelta(milliseconds=150 + turn.int % 5000)


def quota_key(model):
    scope = os.getenv("GEMINI_QUOTA_SCOPE") or os.getenv("GEMINI_API_KEY", "")
    return digest(f"{model}\0{scope}".encode())


def _require_available(db, model, *, reserve=False):
    key = quota_key(model)
    limit = int(os.getenv("GEMINI_REQUESTS_PER_MINUTE", "0"))
    if limit < 0:
        raise ValueError("GEMINI_REQUESTS_PER_MINUTE must be nonnegative.")
    track = limit > 0 and reserve
    if track:
        db.execute("""
            INSERT INTO gemini_cooldowns(quota_key,retry_at) VALUES (%s,clock_timestamp())
            ON CONFLICT (quota_key) DO NOTHING
        """, (key,))
    query = "SELECT retry_at,request_times FROM gemini_cooldowns WHERE quota_key=%s"
    state = db.execute(query + " FOR UPDATE" if track else query, (key,)).fetchone()
    if not state:
        return
    now = db.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
    if state["retry_at"] > now:
        raise GeminiBackoff(state["retry_at"])
    if limit:
        minute = timedelta(minutes=1)
        recent = sorted(stamp for stamp in state["request_times"] if stamp > now - minute)
        if len(recent) >= limit:
            raise GeminiBackoff(recent[-limit] + minute, quota_dimensions=("requests_per_minute",), source="local")
        if track:
            db.execute("UPDATE gemini_cooldowns SET request_times=%s WHERE quota_key=%s", ([*recent, now], key))


def check_cooldown(model):
    with transaction() as db:
        _require_available(db, model)


def record_rate_limit(model, error):
    now = datetime.now(timezone.utc)
    headers = getattr(error.response, "headers", None) or {}
    retry_after = headers.get("Retry-After", "")
    try:
        delay = float(retry_after)
    except (TypeError, ValueError):
        try:
            delay = (parsedate_to_datetime(retry_after) - now).total_seconds()
        except (ValueError, TypeError):
            delay = 0
    payload = error.details if isinstance(error.details, dict) else {}
    payload = payload.get("error", payload)
    candidates = [delay]
    quota_dimensions = set()
    for detail in (payload.get("details") or []) if isinstance(payload, dict) else []:
        if not isinstance(detail, dict):
            continue
        detail_type = str(detail.get("@type", "")).rsplit("/", 1)[-1]
        if detail_type == "google.rpc.RetryInfo":
            try:
                candidates.append(float(str(detail.get("retryDelay", "")).removesuffix("s")))
            except ValueError:
                pass
        if detail_type == "google.rpc.QuotaFailure":
            for violation in detail.get("violations") or []:
                if not isinstance(violation, dict):
                    continue
                metric = f'{violation.get("quotaMetric", "")} {violation.get("quotaId", "")}'.lower()
                if "token" in metric:
                    unit = "tokens"
                elif "request" in metric:
                    unit = "requests"
                else:
                    continue
                for window in ("minute", "day"):
                    if f"per{window}" in metric:
                        quota_dimensions.add(f"{unit}_per_{window}")
    daily = "requests_per_day" in quota_dimensions
    max_delay = (25 if daily else 24) * 3600
    delay = max((value for value in candidates if 0 < value <= max_delay), default=None)
    use_daily_reset = daily and delay is None
    seconds = ceil(delay) if delay is not None else 5
    dimensions = tuple(sorted(quota_dimensions)) or ("unspecified",)
    with transaction() as db:
        saved = db.execute("""
            INSERT INTO gemini_cooldowns(quota_key,retry_at) VALUES (%s,
                CASE WHEN %s THEN
                    (date_trunc('day', %s::timestamptz AT TIME ZONE 'America/Los_Angeles') + interval '1 day')
                        AT TIME ZONE 'America/Los_Angeles'
                ELSE clock_timestamp()+make_interval(secs => %s) END)
            ON CONFLICT (quota_key) DO UPDATE SET retry_at=GREATEST(gemini_cooldowns.retry_at,EXCLUDED.retry_at)
            RETURNING retry_at
        """, (quota_key(model), use_daily_reset, now, seconds)).fetchone()
    retry_at = saved["retry_at"]
    logger.warning("Gemini rate limit response (429, %s). Retry after %s.", ", ".join(dimensions), retry_at.isoformat())
    return GeminiBackoff(retry_at, quota_dimensions=dimensions, source="provider")


def reserve_call(model=None):
    limit = int(os.getenv("GEMINI_DAILY_CALL_LIMIT", "0"))
    if limit < 0:
        raise ValueError("GEMINI_DAILY_CALL_LIMIT must be nonnegative.")
    with transaction() as db:
        if model:
            _require_available(db, model, reserve=True)
        row = db.execute("""
            INSERT INTO gemini_daily_usage(day,calls) VALUES ((now() AT TIME ZONE 'UTC')::date,1)
            ON CONFLICT (day) DO UPDATE SET calls=gemini_daily_usage.calls+1
            WHERE %s=0 OR gemini_daily_usage.calls<%s
            RETURNING day
        """, (limit, limit)).fetchone()
        if row is None:
            raise DailyLimitReached
    return row["day"]


def record_usage(day, response):
    try:
        with transaction() as db:
            db.execute("""
                UPDATE gemini_daily_usage SET input_tokens=input_tokens+%s,output_tokens=output_tokens+%s,
                                              thinking_tokens=thinking_tokens+%s WHERE day=%s
            """, (response.prompt_token_count or 0, response.candidates_token_count or 0,
                  response.thoughts_token_count or 0, day))
    except Exception as exc:
        logger.warning("Gemini token usage could not be recorded: %s", type(exc).__name__)
