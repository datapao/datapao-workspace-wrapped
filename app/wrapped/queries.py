"""Aggregate-only SQL for every Wrapped card.

Named parameters: :ws workspace id, :start/:end period bounds (UTC, end exclusive),
:mid period midpoint, :tz IANA timezone for "when" stats.
"""

# The last clause drops the app's own statements: deployed, it runs as a service principal (no "@"), and
# current_user() is that principal. Run locally as a person, nothing extra is excluded.
_QH = (r"workspace_id = :ws AND start_time >= cast(:start AS timestamp) AND start_time < cast(:end AS timestamp)"
       r" AND (executed_by LIKE '%@%' OR coalesce(executed_by, '') <> current_user())")
_DATES = r"workspace_id = :ws AND event_date >= to_date(cast(:start AS timestamp)) AND event_date < to_date(cast(:end AS timestamp))"
_BROWSER_HUMAN = r"user_identity.email LIKE '%@%' AND user_agent LIKE 'Mozilla%'"
_ERROR_CLASS = r"nullif(regexp_extract(error_message, '\\[([A-Z_]+)(\\.[A-Z_]+)?\\]', 1), '')"

# Reads by jobs/pipelines and machine-generated tables (monitoring outputs, event logs) would drown out
# the tables people actually open, so only interactive reads of regular tables count.
_HUMAN_READS = r"""
  AND source_table_full_name IS NOT NULL
  AND source_table_catalog NOT IN ('system', 'samples', '__databricks_internal')
  AND source_table_name NOT RLIKE '(_profile_metrics|_drift_metrics)$'
  AND source_table_name NOT RLIKE '^(event_log_|__)'
  AND coalesce(entity_type, '') NOT IN ('JOB', 'PIPELINE')
"""

QUERIES: dict[str, str] = {
    "glance_queries": rf"""
SELECT count(*) AS queries,
       coalesce(sum(read_rows), 0) AS rows_read,
       coalesce(sum(read_bytes), 0) AS bytes_read,
       coalesce(sum(total_duration_ms), 0) AS total_ms,
       count_if(execution_status = 'FAILED') AS failed
FROM system.query.history WHERE {_QH}
""",
    "glance_audit": rf"""
WITH a AS (
  SELECT service_name AS s, action_name AS act, user_identity.email AS who, user_agent,
         coalesce(response.status_code, 200) = 200 AS ok,
         lower(concat_ws('.', request_params['catalog_name'], request_params['schema_name'],
                         request_params['name'])) AS uc_object
  FROM system.access.audit WHERE {_DATES}
)
SELECT
  count(DISTINCT CASE WHEN who LIKE '%@%' AND user_agent LIKE 'Mozilla%' THEN who END) AS active_people,
  count_if(ok AND s = 'notebook' AND act = 'modifyNotebook') AS notebook_edits,
  count_if(ok AND s = 'notebook' AND act = 'runCommand') AS notebook_commands,
  count_if(ok AND s = 'notebook' AND act = 'createNotebook') AS notebooks_created,
  -- Unity Catalog creates are logged again by every pipeline update or re-run, so count distinct objects.
  count(DISTINCT CASE WHEN ok AND s = 'unityCatalog' AND act = 'createTable' THEN uc_object END) AS tables_created,
  count(DISTINCT CASE WHEN ok AND s = 'unityCatalog' AND act = 'createSchema' THEN uc_object END) AS schemas_created,
  count(DISTINCT CASE WHEN ok AND s = 'unityCatalog' AND act = 'createCatalog' THEN uc_object END) AS catalogs_created,
  count(DISTINCT CASE WHEN ok AND s = 'unityCatalog' AND act = 'createVolume' THEN uc_object END) AS volumes_created,
  count_if(ok AND s = 'jobs' AND act = 'create') AS jobs_created,
  count_if(ok AND s = 'deltaPipelines' AND act = 'create') AS pipelines_created,
  count_if(ok AND s = 'dashboards' AND act = 'createDashboard') AS dashboards_created,
  count_if(ok AND s = 'dashboards' AND act = 'publishDashboard') AS dashboards_published,
  count_if(ok AND s = 'databrickssql' AND act = 'createQuery') AS queries_saved,
  count_if(ok AND s = 'aibiGenie' AND act = 'createSpace') AS genie_spaces,
  count_if(ok AND s = 'aibiGenie' AND act IN ('genieStartConversationMessage', 'createConversationMessage',
                                               'genieCreateConversationMessage')) AS genie_messages,
  count_if(ok AND s = 'apps' AND act = 'createApp') AS apps_created
FROM a
""",
    "monthly_queries": rf"""
SELECT date_format(from_utc_timestamp(start_time, :tz), 'yyyy-MM') AS month, count(*) AS queries
FROM system.query.history WHERE {_QH}
GROUP BY 1 ORDER BY 1
""",
    "monthly_people": rf"""
SELECT date_format(from_utc_timestamp(event_time, :tz), 'yyyy-MM') AS month, count(DISTINCT user_identity.email) AS people
FROM system.access.audit WHERE {_DATES} AND {_BROWSER_HUMAN}
GROUP BY 1 ORDER BY 1
""",
    "genres": rf"""
SELECT coalesce(nullif(statement_type, ''), 'UNTYPED') AS genre, count(*) AS n
FROM system.query.history WHERE {_QH}
GROUP BY 1 ORDER BY 2 DESC
""",
    # Scheduled sources (jobs, dashboard refreshes) are excluded so the heatmap shows when people work.
    "heatmap": rf"""
SELECT dayofweek(t) AS dow, hour(t) AS hour, count(*) AS n
FROM (
  SELECT from_utc_timestamp(start_time, :tz) AS t
  FROM system.query.history
  WHERE {_QH} AND executed_by LIKE '%@%'
    AND coalesce(client_application, '') NOT IN ('Databricks Jobs', 'Databricks SQL Dashboard')
)
GROUP BY 1, 2
""",
    # Every human seen in the period; only used server-side to mask person-named objects in anonymous mode.
    "people": rf"""
SELECT DISTINCT who FROM (
  SELECT executed_by AS who FROM system.query.history WHERE {_QH}
  UNION ALL
  SELECT user_identity.email AS who FROM system.access.audit WHERE {_DATES}
) WHERE who LIKE '%@%'
""",
    "listeners": rf"""
SELECT user_identity.email AS who, count(DISTINCT event_date) AS active_days, count(*) AS events
FROM system.access.audit WHERE {_DATES} AND {_BROWSER_HUMAN}
GROUP BY 1 ORDER BY active_days DESC, events DESC
""",
    "client_apps": rf"""
SELECT coalesce(nullif(trim(client_application), ''), 'unknown') AS app,
       count_if(start_time < cast(:mid AS timestamp)) AS first_half,
       count_if(start_time >= cast(:mid AS timestamp)) AS second_half
FROM system.query.history WHERE {_QH}
GROUP BY 1
""",
    # The only query touching statement text. Pass 1 walks left to right over quoted literals (kept via $1) and
    # comments (dropped), so "--" inside a string or an apostrophe inside a comment can't derail it; pass 2 then
    # blanks every literal. \x27/\x22 are ' and ". privacy.sql_pattern drops anything a stray quote survived in.
    "on_repeat": rf"""
SELECT pattern, count(*) AS n, count(DISTINCT executed_by) AS principals, mode(client_application) AS app
FROM (
  SELECT trim(
           regexp_replace(
             regexp_replace(
               regexp_replace(
                 regexp_replace(lower(statement_text),
                   '(?s)(\\x27(?:[^\\x27\\\\]|\\\\.)*\\x27|\\x22(?:[^\\x22\\\\]|\\\\.)*\\x22)|--[^\\n]*|/\\*.*?\\*/', '$1'),
                 '(?s)\\x27(?:[^\\x27\\\\]|\\\\.)*\\x27|\\x22(?:[^\\x22\\\\]|\\\\.)*\\x22', '?'),
               '\\b\\d+(\\.\\d+)?\\b', '?'),
             '\\s+', ' ')) AS pattern,
         executed_by, client_application
  FROM system.query.history
  WHERE {_QH}
    AND statement_text RLIKE '(?is)^\\s*\\(?\\s*(select|with)\\b'
    AND coalesce(client_application, '') <> 'Databricks Jobs'
)
GROUP BY 1 ORDER BY n DESC LIMIT 10
""",
    "longest": rf"""
SELECT statement_type, client_application, execution_duration_ms, read_rows, executed_by,
       to_date(from_utc_timestamp(start_time, :tz)) AS day
FROM system.query.history
WHERE {_QH} AND execution_status = 'FINISHED'
ORDER BY execution_duration_ms DESC LIMIT 1
""",
    "errors": rf"""
SELECT {_ERROR_CLASS} AS err, count(*) AS n
FROM system.query.history WHERE {_QH} AND execution_status = 'FAILED'
GROUP BY 1 ORDER BY 2 DESC LIMIT 9
""",
    "plot_twist": rf"""
WITH d AS (
  SELECT to_date(from_utc_timestamp(start_time, :tz)) AS day,
         count_if(execution_status = 'FAILED') AS failed,
         count(*) AS total,
         count(DISTINCT CASE WHEN execution_status = 'FAILED' THEN executed_by END) AS principals,
         mode(CASE WHEN execution_status = 'FAILED' THEN {_ERROR_CLASS} END) AS top_err
  FROM system.query.history WHERE {_QH}
  GROUP BY 1
)
SELECT * FROM (
  SELECT *, (sum(failed) OVER () - failed) / nullif(count(*) OVER () - 1, 0) AS avg_failed_other_days FROM d
) ORDER BY failed DESC LIMIT 1
""",
    "top_tables": rf"""
WITH created AS (
  SELECT DISTINCT lower(concat_ws('.', request_params['catalog_name'], request_params['schema_name'],
                                  request_params['name'])) AS t
  FROM system.access.audit
  WHERE {_DATES} AND service_name = 'unityCatalog' AND action_name = 'createTable'
    AND coalesce(response.status_code, 200) = 200
)
SELECT source_table_full_name AS t, any_value(source_table_catalog) AS cat,
       count(*) AS reads,
       count(DISTINCT created_by) AS readers,
       count(DISTINCT created_by, event_date) AS reader_days,
       max(c.t IS NOT NULL) AS new_this_period
FROM system.access.table_lineage l
LEFT JOIN created c ON lower(l.source_table_full_name) = c.t
WHERE {_DATES.replace('workspace_id', 'l.workspace_id')} {_HUMAN_READS}
GROUP BY 1
ORDER BY readers DESC, reader_days DESC, reads DESC
LIMIT 25
""",
    "top_catalogs": rf"""
SELECT source_table_catalog AS cat, count(DISTINCT created_by) AS readers,
       count(DISTINCT created_by, event_date) AS reader_days
FROM system.access.table_lineage WHERE {_DATES} {_HUMAN_READS}
GROUP BY 1 ORDER BY readers DESC, reader_days DESC LIMIT 6
""",
    "jobs": r"""
WITH r AS (
  SELECT job_id, run_id, max_by(result_state, period_end_time) AS rs, any_value(run_type) AS run_type
  FROM system.lakeflow.job_run_timeline
  WHERE workspace_id = :ws AND period_start_time >= cast(:start AS timestamp)
    AND period_start_time < cast(:end AS timestamp)
  GROUP BY ALL
),
j AS (SELECT job_id, max_by(name, change_time) AS name FROM system.lakeflow.jobs WHERE workspace_id = :ws GROUP BY 1)
SELECT r.job_id, j.name, count(*) AS runs, count_if(rs = 'SUCCEEDED') AS ok,
       bool_and(run_type = 'SUBMIT_RUN') AS one_time
FROM r LEFT JOIN j USING (job_id)
GROUP BY r.job_id, j.name
ORDER BY ok DESC, runs DESC
""",
    "products": r"""
SELECT billing_origin_product AS product, sum(usage_quantity) AS dbu,
       sum(CASE WHEN product_features.is_serverless THEN usage_quantity ELSE 0 END) AS serverless_dbu
FROM system.billing.usage
WHERE workspace_id = :ws AND usage_unit = 'DBU'
  AND usage_date >= to_date(cast(:start AS timestamp)) AND usage_date < to_date(cast(:end AS timestamp))
GROUP BY 1 HAVING sum(usage_quantity) > 0 ORDER BY 2 DESC
""",
    "assistant": rf"""
SELECT count(*) AS interactions, count(DISTINCT initiated_by) AS people, count(DISTINCT event_date) AS days
FROM system.access.assistant_events WHERE {_DATES}
""",
    "serving": r"""
SELECT count(*) AS requests, coalesce(sum(input_token_count), 0) + coalesce(sum(output_token_count), 0) AS tokens
FROM system.serving.endpoint_usage
WHERE workspace_id = :ws AND request_time >= cast(:start AS timestamp) AND request_time < cast(:end AS timestamp)
""",
    "mlflow": r"""
SELECT count(*) AS runs, count(DISTINCT experiment_id) AS experiments
FROM system.mlflow.runs_latest
WHERE workspace_id = :ws AND start_time >= cast(:start AS timestamp) AND start_time < cast(:end AS timestamp)
""",
}

# What the app's service principal must be able to read; used by the deploy job for grants.
SYSTEM_TABLES = [
    "system.query.history",
    "system.access.audit",
    "system.access.table_lineage",
    "system.access.assistant_events",
    "system.lakeflow.job_run_timeline",
    "system.lakeflow.jobs",
    "system.billing.usage",
    "system.serving.endpoint_usage",
    "system.mlflow.runs_latest",
]
