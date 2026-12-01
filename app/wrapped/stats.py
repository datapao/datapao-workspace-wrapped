"""Runs the Wrapped queries and turns their rows into the public story payload."""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import DatabricksError
from databricks.sdk.service.sql import (
    Disposition,
    ExecuteStatementRequestOnWaitTimeout,
    Format,
    StatementParameterListItem,
    StatementState,
)

from wrapped import privacy
from wrapped.queries import QUERIES

log = logging.getLogger(__name__)

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_NUMERIC = {"BYTE", "SHORT", "INT", "LONG", "FLOAT", "DOUBLE", "DECIMAL"}
_PRODUCT_LABELS = {
    "SQL": "Databricks SQL",
    "ALL_PURPOSE": "All-purpose compute",
    "INTERACTIVE": "Serverless notebooks",
    "JOBS": "Lakeflow Jobs",
    "DLT": "Lakeflow Pipelines",
    "MODEL_SERVING": "Model Serving",
    "VECTOR_SEARCH": "Vector Search",
    "GENIE": "Genie",
    "LAKEBASE": "Lakebase",
    "APPS": "Databricks Apps",
    "DATA_QUALITY_MONITORING": "Data Quality Monitoring",
    "LAKEHOUSE_MONITORING": "Lakehouse Monitoring",
    "PREDICTIVE_OPTIMIZATION": "Predictive Optimization",
    "AI_FUNCTIONS": "AI Functions",
    "AGENT_BRICKS": "Agent Bricks",
}
_GENRE_LABELS = {"UNTYPED": "Spark & Python"}
# The story can't be told without these; any other query may fail (e.g. a system schema that isn't enabled)
# and its card is simply skipped.
_REQUIRED = {"glance_queries", "glance_audit", "people"}


@dataclass(frozen=True)
class Period:
    year: int
    start: datetime
    end: datetime
    tz: str

    @classmethod
    def for_year(cls, year: int, tz: str, now: datetime | None = None) -> "Period":
        now = now or datetime.now(timezone.utc)
        start = datetime(year, 1, 1, tzinfo=timezone.utc)
        end = min(datetime(year + 1, 1, 1, tzinfo=timezone.utc), now)
        if end <= start:
            raise ValueError(f"Wrapped year {year} has not started yet")
        return cls(year, start, end, tz)

    @property
    def mid(self) -> datetime:
        return self.start + (self.end - self.start) / 2


def run_query(w: WorkspaceClient, warehouse_id: str, sql: str, params: dict[str, str]) -> list[dict]:
    resp = w.statement_execution.execute_statement(
        statement=sql,
        warehouse_id=warehouse_id,
        parameters=[StatementParameterListItem(name=k, value=v) for k, v in params.items() if f":{k}" in sql],
        disposition=Disposition.INLINE,
        format=Format.JSON_ARRAY,
        wait_timeout="50s",
        on_wait_timeout=ExecuteStatementRequestOnWaitTimeout.CONTINUE,
    )
    while resp.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(2)
        resp = w.statement_execution.get_statement(resp.statement_id)
    if resp.status.state != StatementState.SUCCEEDED:
        error = resp.status.error.message if resp.status.error else resp.status.state
        raise RuntimeError(f"Wrapped query failed: {error}")

    columns = [(c.name, c.type_name.value if c.type_name else "STRING") for c in resp.manifest.schema.columns]
    rows = list(resp.result.data_array or []) if resp.result else []
    chunk = resp.result.next_chunk_index if resp.result else None
    while chunk is not None:
        part = w.statement_execution.get_statement_result_chunk_n(resp.statement_id, chunk)
        rows.extend(part.data_array or [])
        chunk = part.next_chunk_index
    return [{name: _convert(value, kind) for (name, kind), value in zip(columns, row)} for row in rows]


def _convert(value: str | None, kind: str):
    if value is None:
        return None
    if kind in _NUMERIC:
        number = float(value)
        return int(number) if number.is_integer() else number
    if kind == "BOOLEAN":
        return value == "true"
    return value


def collect(w: WorkspaceClient, warehouse_id: str, workspace_id: str, period: Period) -> dict[str, list[dict]]:
    params = {
        "ws": workspace_id,
        "start": period.start.strftime("%Y-%m-%d %H:%M:%S"),
        "end": period.end.strftime("%Y-%m-%d %H:%M:%S"),
        "mid": period.mid.strftime("%Y-%m-%d %H:%M:%S"),
        "tz": period.tz,
    }
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {name: pool.submit(run_query, w, warehouse_id, sql, params) for name, sql in QUERIES.items()}
        raw = {}
        for name, future in futures.items():
            try:
                raw[name] = future.result()
            except (RuntimeError, DatabricksError) as exc:
                if name in _REQUIRED:
                    raise
                log.warning("Skipping %s: %s", name, exc)
                raw[name] = []
        return raw


def _share(part: float, total: float) -> float:
    return round(part / total, 4) if total else 0.0


def _label(code: str) -> str:
    return code.replace("_", " ").title()


def build_story(raw: dict[str, list[dict]], period: Period, org: str, anonymous: bool) -> dict:
    """Public payload. Emails and raw statement text never make it in."""
    listeners = raw["listeners"]
    tokens = privacy.person_tokens([row["who"] for row in raw["people"]])

    def person(email: str | None, rank: int | None = None) -> str | None:
        if not email or "@" not in email:
            return None
        if anonymous:
            return f"Listener #{rank}" if rank else None
        return privacy.display_name(email)

    glance_q, glance_a = raw["glance_queries"][0], raw["glance_audit"][0]
    assistant = (raw["assistant"] or [{"interactions": 0, "people": 0, "days": 0}])[0]
    serving = (raw["serving"] or [{"requests": 0, "tokens": 0}])[0]
    mlflow = (raw["mlflow"] or [{"runs": 0, "experiments": 0}])[0]
    jobs = raw["jobs"]
    job_runs = sum(j["runs"] for j in jobs)
    job_ok = sum(j["ok"] for j in jobs)

    people_by_month = {r["month"]: r["people"] for r in raw["monthly_people"]}
    monthly = [
        {
            "month": r["month"],
            "label": date.fromisoformat(r["month"] + "-01").strftime("%b"),
            "queries": r["queries"],
            "people": people_by_month.get(r["month"], 0),
        }
        for r in raw["monthly_queries"]
    ]

    total_queries = glance_q["queries"]
    genres = [
        {"name": r["genre"], "label": _GENRE_LABELS.get(r["genre"], r["genre"]), "n": r["n"],
         "share": _share(r["n"], total_queries)}
        for r in raw["genres"][:6]
    ]

    grid = [[0] * 24 for _ in WEEKDAYS]
    for r in raw["heatmap"]:
        grid[(r["dow"] + 5) % 7][r["hour"]] += r["n"]  # Spark dayofweek: 1 = Sunday
    day_totals = [sum(row) for row in grid]
    hour_totals = [sum(grid[d][h] for d in range(7)) for h in range(24)]
    busiest_day = max(range(7), key=day_totals.__getitem__)
    busiest_hour = max(range(24), key=hour_totals.__getitem__)

    # Biggest absolute gain among apps that at least grew 1.5x, so a 0 -> 5 newcomer can't win.
    breakout = None
    for r in raw["client_apps"]:
        growth = r["second_half"] / max(r["first_half"], 1)
        gain = r["second_half"] - r["first_half"]
        if r["app"] == "unknown" or growth < 1.5 or (breakout and gain <= breakout["gain"]):
            continue
        breakout = {"app": r["app"], "first_half": r["first_half"], "second_half": r["second_half"],
                    "growth": round(growth, 1), "gain": gain}

    on_repeat = None
    for top in raw["on_repeat"]:
        pattern = privacy.sql_pattern(top["pattern"], anonymous)
        if pattern:
            on_repeat = {"pattern": pattern, "runs": top["n"], "app": top["app"] or "a notebook",
                         "principals": top["principals"]}
            break

    longest = None
    if raw["longest"]:
        r = raw["longest"][0]
        longest = {"minutes": round(r["execution_duration_ms"] / 60000, 1), "statement_type": r["statement_type"],
                   "app": r["client_application"] or "unknown", "day": r["day"], "rows": r["read_rows"],
                   "who": None if anonymous else person(r["executed_by"])}

    errors = [r for r in raw["errors"] if r["err"]][:5]
    twist = raw["plot_twist"][0] if raw["plot_twist"] else None

    tables = []
    for r in raw["top_tables"]:
        # Anonymous mode shows only the bare table name: catalogs and schemas are often named after people.
        name = privacy.object_name(r["t"].split(".")[-1] if anonymous else r["t"], tokens, anonymous, fallback="")
        if name:
            tables.append({"name": name, "readers": r["readers"], "reader_days": r["reader_days"],
                           "new": bool(r["new_this_period"])})
    classics = [t for t in tables if not t["new"]]

    catalogs = [
        {"name": privacy.object_name(r["cat"], tokens, anonymous, fallback=f"Catalog {chr(65 + i)}"),
         "reader_days": r["reader_days"], "readers": r["readers"]}
        for i, r in enumerate(raw["top_catalogs"])
    ]

    main_character = None
    if jobs and jobs[0]["ok"] > 0:
        j = jobs[0]
        main_character = {"name": privacy.object_name(j["name"], tokens, anonymous, fallback="A very reliable job"),
                          "runs": j["runs"], "ok": j["ok"], "rate": _share(j["ok"], j["runs"])}

    products = raw["products"]
    total_dbu = sum(p["dbu"] for p in products)
    sound = [{"product": p["product"], "label": _PRODUCT_LABELS.get(p["product"], _label(p["product"] or "Other")),
              "share": _share(p["dbu"], total_dbu)} for p in products[:6]]

    releases = [
        ("tables_created", "tables"), ("notebooks_created", "notebooks"), ("schemas_created", "schemas"),
        ("volumes_created", "volumes"), ("jobs_created", "jobs"), ("pipelines_created", "pipelines"),
        ("dashboards_created", "dashboards"), ("catalogs_created", "catalogs"), ("queries_saved", "saved queries"),
        ("genie_spaces", "Genie spaces"), ("apps_created", "apps"),
    ]

    return {
        "meta": {
            "org": org,
            "year": period.year,
            "from": period.start.date().isoformat(),
            "to": (period.end - timedelta(seconds=1)).date().isoformat(),
            "timezone": period.tz,
            "anonymous": anonymous,
        },
        "glance": {
            "queries": total_queries,
            "rows_read": glance_q["rows_read"],
            "bytes_read": glance_q["bytes_read"],
            "query_hours": round(glance_q["total_ms"] / 3_600_000),
            "job_runs": job_runs,
            "active_people": glance_a["active_people"],
            "notebook_edits": glance_a["notebook_edits"],
            "notebook_commands": glance_a["notebook_commands"],
            "tables_created": glance_a["tables_created"],
        },
        "monthly": monthly,
        "genres": genres,
        "peak": {"day": WEEKDAYS[busiest_day], "hour": busiest_hour, "grid": grid,
                 "weekend_share": _share(day_totals[5] + day_totals[6], sum(day_totals))},
        "listeners": {
            "people": len(listeners),
            "top": [{"name": person(r["who"], i + 1), "active_days": r["active_days"]}
                    for i, r in enumerate(listeners[:5])],
        },
        "breakout": breakout,
        "on_repeat": on_repeat,
        "longest": longest,
        "heartbreak": {"failed": glance_q["failed"], "rate": _share(glance_q["failed"], total_queries),
                       "items": [{"code": r["err"], "label": _label(r["err"]), "n": r["n"]} for r in errors]},
        "plot_twist": twist and {"day": twist["day"], "failed": twist["failed"], "total": twist["total"],
                                 "times_average": round(twist["failed"] / max(twist["avg_failed_other_days"] or 0, 1), 1),
                                 "top_error": _label(twist["top_err"]) if twist["top_err"] else None},
        "top_tables": tables[:5],
        "comeback": classics[0] if classics else None,
        "top_catalogs": catalogs[:5],
        "main_character": main_character,
        "jobs": {"runs": job_runs, "ok": job_ok, "rate": _share(job_ok, job_runs),
                 "jobs": sum(1 for j in jobs if not j["one_time"])},
        "new_releases": [{"label": label, "n": glance_a[key]} for key, label in releases if glance_a[key]],
        "sound": {"items": sound,
                  "serverless_share": _share(sum(p["serverless_dbu"] for p in products), total_dbu)},
        "ai": {
            "assistant_interactions": assistant["interactions"],
            "assistant_people": assistant["people"],
            "assistant_days": assistant["days"],
            "genie_messages": glance_a["genie_messages"],
            "genie_spaces": glance_a["genie_spaces"],
            "serving_requests": serving["requests"],
            "tokens": serving["tokens"],
            "mlflow_runs": mlflow["runs"],
            "experiments": mlflow["experiments"],
        },
    }


class StoryCache:
    """Holds the latest loader result; refreshes in the background so visitors never wait on a stale reload."""

    def __init__(self, loader, ttl_seconds: float):
        self._loader = loader
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._value = None
        self._loaded_at = 0.0
        self._refreshing = False
        self.error: str | None = None

    def get(self):
        """Latest loaded value, or None; kicks off a refresh when missing or stale."""
        with self._lock:
            stale = time.monotonic() - self._loaded_at > self._ttl
            if (self._value is None or stale) and not self._refreshing:
                self._refreshing = True
                threading.Thread(target=self._refresh, daemon=True).start()
            return self._value

    def _refresh(self) -> None:
        started = time.monotonic()
        try:
            value = self._loader()
        except Exception as exc:  # surfaced to the UI via self.error; the next request retries
            log.exception("Refreshing Wrapped stats failed")
            with self._lock:
                self.error = str(exc)
                self._refreshing = False
            return
        log.info("Wrapped stats refreshed in %.1fs", time.monotonic() - started)
        with self._lock:
            self._value, self._loaded_at, self.error, self._refreshing = value, time.monotonic(), None, False
