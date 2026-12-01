import json
from datetime import datetime, timezone

import pytest

from wrapped import privacy, stats
from wrapped.stats import Period, build_story


def test_display_name_never_contains_the_address():
    assert privacy.display_name("jane.doe@example.com") == "Jane D."
    assert privacy.display_name("jane@example.com") == "Jane"
    assert "@" not in privacy.display_name("x.y.z@example.com")


def test_sql_pattern_scrubs_secrets_that_survived_literal_stripping():
    pattern = "select * from t where owner = jane.doe@example.com and token = dapi0123456789abcdef0123"
    shown = privacy.sql_pattern(pattern, anonymous=False)
    assert "@" not in shown
    assert "dapi" not in shown
    assert shown.startswith("SELECT * FROM t WHERE")


def test_sql_pattern_anonymous_keeps_only_the_keyword_skeleton():
    shown = privacy.sql_pattern("select amount, customer from sales.orders where region = ?", anonymous=True)
    assert shown == "SELECT … FROM … WHERE … = ?"


def test_sql_pattern_refuses_patterns_with_a_surviving_quote():
    assert privacy.sql_pattern("select * from t where name = ? and note = 'jane roe", anonymous=False) is None


def test_sql_pattern_is_truncated():
    shown = privacy.sql_pattern("select " + ", ".join(f"col_{i}" for i in range(100)) + " from t", anonymous=False)
    assert len(shown) <= privacy.PATTERN_MAX_CHARS
    assert shown.endswith("…")


def test_object_name_masks_person_names_only_when_anonymous():
    tokens = privacy.person_tokens(["jane.doe@example.com"])
    assert privacy.object_name("[dev jane_doe] nightly_job", tokens, anonymous=False, fallback="x") == "nightly_job"
    assert privacy.object_name("jane_sandbox", tokens, anonymous=False, fallback="Catalog A") == "jane_sandbox"
    assert privacy.object_name("jane_sandbox", tokens, anonymous=True, fallback="Catalog A") == "Catalog A"
    assert privacy.object_name("finance", tokens, anonymous=True, fallback="Catalog A") == "finance"


def _raw() -> dict:
    who = "jane.doe@example.com"
    return {
        "glance_queries": [{"queries": 10, "rows_read": 5, "bytes_read": 5, "total_ms": 1000, "failed": 2}],
        "glance_audit": [{"active_people": 1, "notebook_edits": 1, "notebook_commands": 1, "notebooks_created": 1,
                          "tables_created": 1, "schemas_created": 0, "catalogs_created": 0, "volumes_created": 0,
                          "jobs_created": 0, "pipelines_created": 0, "dashboards_created": 0,
                          "dashboards_published": 0, "queries_saved": 0, "genie_spaces": 0, "genie_messages": 0,
                          "apps_created": 0}],
        "monthly_queries": [{"month": "2026-01", "queries": 10}],
        "monthly_people": [{"month": "2026-01", "people": 1}],
        "genres": [{"genre": "SELECT", "n": 10}],
        "heatmap": [{"dow": 5, "hour": 12, "n": 10}],
        "people": [{"who": who}],
        "listeners": [{"who": who, "active_days": 3, "events": 9}],
        "client_apps": [{"app": "Databricks Jobs", "first_half": 1, "second_half": 9}],
        "on_repeat": [{"pattern": "select * from jane_sandbox.t where x = ?", "n": 4, "principals": 1, "app": None}],
        "longest": [{"statement_type": "SELECT", "client_application": None, "execution_duration_ms": 60000,
                     "read_rows": 1, "executed_by": who, "day": "2026-01-02"}],
        "errors": [{"err": "PARSE_SYNTAX_ERROR", "n": 2}],
        "plot_twist": [{"day": "2026-01-02", "failed": 2, "total": 10, "principals": 1, "top_err": None,
                        "avg_failed_other_days": 1.0}],
        "top_tables": [{"t": "jane_sandbox.doe_stuff.orders", "cat": "jane_sandbox", "reads": 3, "readers": 1,
                        "reader_days": 2, "new_this_period": False}],
        "top_catalogs": [{"cat": "jane_sandbox", "readers": 1, "reader_days": 2}],
        "jobs": [{"job_id": "1", "name": "[dev jane_doe] doe_refresh", "runs": 2, "ok": 2, "one_time": False}],
        "products": [{"product": "SQL", "dbu": 1.0, "serverless_dbu": 1.0}],
        "assistant": [{"interactions": 0, "people": 0, "days": 0}],
        "serving": [{"requests": 0, "tokens": 0}],
        "mlflow": [{"runs": 0, "experiments": 0}],
    }


_PERIOD = Period.for_year(2026, "UTC", now=datetime(2026, 6, 1, tzinfo=timezone.utc))


def test_anonymous_story_contains_no_trace_of_the_person():
    payload = json.dumps(build_story(_raw(), _PERIOD, "Org", anonymous=True)).lower()
    for fragment in ("@", "jane", "doe"):
        assert fragment not in payload


def test_named_story_shows_display_names_but_never_emails():
    story = build_story(_raw(), _PERIOD, "Org", anonymous=False)
    assert story["listeners"]["top"][0]["name"] == "Jane D."
    assert "@" not in json.dumps(story)


def test_anonymous_story_masks_people_who_never_used_the_ui():
    raw = _raw()
    raw["people"].append({"who": "bob.smith@example.com"})  # e.g. only runs queries from an IDE
    raw["top_catalogs"] = [{"cat": "bob_sandbox", "readers": 1, "reader_days": 1}]
    payload = json.dumps(build_story(raw, _PERIOD, "Org", anonymous=True)).lower()
    assert "bob" not in payload


def _fake_run_query(failing: str):
    def run(w, warehouse_id, sql, params):
        name = next(n for n, q in stats.QUERIES.items() if q == sql)
        if name == failing:
            raise RuntimeError("TABLE_OR_VIEW_NOT_FOUND")
        return _raw().get(name, [])
    return run


def test_collect_skips_an_optional_query_that_fails(monkeypatch):
    monkeypatch.setattr(stats, "run_query", _fake_run_query("mlflow"))
    raw = stats.collect(None, "wh", "1", _PERIOD)
    assert raw["mlflow"] == []
    assert build_story(raw, _PERIOD, "Org", anonymous=False)["ai"]["mlflow_runs"] == 0


def test_collect_fails_when_a_required_query_fails(monkeypatch):
    monkeypatch.setattr(stats, "run_query", _fake_run_query("glance_queries"))
    with pytest.raises(RuntimeError):
        stats.collect(None, "wh", "1", _PERIOD)
