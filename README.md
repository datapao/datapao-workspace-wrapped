# Workspace Wrapped

A year-in-review story for a Databricks workspace: about 19 full-screen, swipeable cards built from
[system tables](https://docs.databricks.com/en/admin/system-tables/index.html). It covers the whole workspace rather
than one user: busiest hour, top query "genre", most-read tables, the day everything broke, and more. It runs as a
**Databricks App**, and every query runs as the app's own service principal, so viewers need no access to system
tables.

## Quick start

**You need:**
- a recent [Databricks CLI](https://docs.databricks.com/en/dev-tools/cli/install.html) (tested with v1.28), authenticated to your
  workspace (`databricks auth login --host https://<your-workspace-url>`)
- to be a **metastore admin** (to grant the app read access to `system.*`) who can create apps and SQL warehouses
- **serverless jobs** and **serverless SQL warehouses** enabled in the workspace
- system schemas `access`, `lakeflow` and `query` enabled on the metastore
  ([how](https://docs.databricks.com/en/admin/system-tables/index.html#enable)). `billing`, `mlflow` and `serving`
  are optional; their cards are skipped if those schemas are missing.

```bash
git clone <repo-url> workspace-wrapped && cd workspace-wrapped
./scripts/deploy.sh prod --var org_name="Acme" --var timezone="Europe/Berlin"
```

That's it. The script prints the app URL when it finishes, after about 5 minutes. The first page load takes 30–60 s
while the warehouse starts and the stats are computed; after that they're cached for 12 hours.

> **Heads-up:** with the defaults, the `prod` app is open to **all workspace users** (`viewer_group=users`) and shows
> people's names on the leaderboard cards (`allow_names=true`). Add `--var allow_names=false` for anonymous-only, or
> `--var viewer_group=<group>` to limit who can open it.

To try it privately first, use `./scripts/deploy.sh dev`. That creates `workspace-wrapped-dev`, which only you can
open.

## Configuration

Set these with `--var name=value` on each deploy. To keep them for future deploys without committing them, put them
in `.databricks/bundle/<target>/variable-overrides.json`, which is git-ignored:

```json
{ "org_name": "Acme", "timezone": "Europe/Berlin" }
```

| Variable | Default | Meaning |
|---|---|---|
| `org_name` | `Our` | Name shown on the cards ("Acme workspace", "Acme Wrapped 2026") |
| `timezone` | `UTC` | IANA timezone for the peak-time stats |
| `year` | current year | Calendar year covered (year to date while it's still running) |
| `allow_names` | `true` | `true` shows people's names (viewers can hide them); `false` forces anonymous mode |
| `viewer_group` | `users` (empty in `dev`) | Group that may open the app |
| `app_name` | `workspace-wrapped` (`-dev` in `dev`) | App name |
| `warehouse_name` | `workspace-wrapped-wh` | Serverless SQL warehouse to create or reuse |

Nothing workspace-specific is in the repo. The workspace comes from your CLI login (or `-p <profile>`, or the
`DATABRICKS_HOST` env var).

## How deployment works

The bundle declares **one job**, `wrapped_setup`, and no app resource. `scripts/deploy.sh` runs
`databricks bundle deploy` and then that job. Each run of the job is idempotent:

1. creates the serverless SQL warehouse (2X-Small, 1 cluster, 10-minute auto-stop) if it doesn't exist,
2. writes `app.yaml` from the variables above, then creates or updates the app with the warehouse attached,
3. grants the app's service principal `USE CATALOG` / `USE SCHEMA` / `SELECT` on exactly the system tables listed in
   `app/wrapped/queries.py` (`SYSTEM_TABLES`), plus `CAN_USE` on the warehouse,
4. redeploys the app from the freshly synced source,
5. gives `viewer_group` `CAN_USE` on the app.

If an app with the same name exists but wasn't created by this job, the job stops instead of taking it over. On
re-runs it only touches the app's description and its `sql-warehouse` resource, so other settings you change in the UI
are kept. App permissions are only ever **added**: if you change `viewer_group`, remove the old group from the app's
Permissions tab yourself.

Re-run `scripts/deploy.sh` after any code or config change. Deploy files stay in the deployer's own workspace
folder, because the job runs them with admin rights.

**Cost:** one 2X-Small serverless warehouse that runs ~20 queries every 12 h while the app is in use and auto-stops
after 10 minutes, plus the app's compute. Stop the app in the UI when the campaign is over.

## The cards

| Card | Source | What it shows |
|---|---|---|
| Year at a glance | `query.history`, `access.audit`, `lakeflow.job_run_timeline` | queries, rows and bytes read, job runs, active people, notebook edits |
| Monthly listening | `query.history`, `access.audit` | queries and active people per month |
| Peak listening time | `query.history` | weekday × hour heatmap of queries people ran themselves |
| Top genre | `query.history` | statement-type mix |
| Most loyal listeners | `access.audit` | top 5 people by days active in the UI |
| Top artists / Top tracks | `access.table_lineage` | catalogs and tables with the most distinct readers (job and pipeline reads excluded) |
| The comeback | `table_lineage` + `audit` | most-read table not created this year |
| On repeat | `query.history` | most frequent normalised SQL shape |
| Breakout artist | `query.history` | client app with the biggest growth, second half of the year vs first |
| Longest track | `query.history` | longest successful query (duration, type, app, date) |
| Main character energy | `lakeflow.*` | job with the most successful runs |
| New releases | `access.audit` | tables, notebooks, jobs, dashboards, Genie spaces… created this year |
| Your sound | `billing.usage` | DBU share by product (percentages only, never money) |
| The AI era | `assistant_events`, `audit`, `serving`, `mlflow` | Assistant, Genie, MLflow and model-serving usage |
| Heartbreak hits / Plot twist | `query.history` | top error classes; the day with the most failed queries |
| Summary | everything | poster of the headline stats |

A card with no data (for example, no MLflow usage) is skipped.

## Privacy

The backend (`app/wrapped/privacy.py`) decides what leaves it; the browser only receives finished aggregates.

- Raw query text, error messages and money amounts never leave the backend. "On repeat" is normalised in SQL
  (literals removed), then scrubbed of emails, tokens and IDs, and truncated.
- People appear as "First L." derived from their email. Emails are never sent. Service principals are never ranked.
- The **Hide names** switch reloads the story with `?anon=1`. People become "Listener #n", the SQL shape is reduced to
  keywords, tables show only their bare name, and any catalog or job whose name contains a person's name is masked.
- `allow_names=false` forces anonymous mode for everyone and locks the switch.
- Fonts load from Google Fonts, so viewers' browsers contact Google. If that matters to you, self-host the fonts or
  delete the `<link>` tags in `app/static/index.html`; the page falls back to system fonts.

## Local development

The app runs against a real workspace and warehouse. Locally, queries run as **you**, not as a service principal.

```bash
uv sync
DATABRICKS_CONFIG_PROFILE=<profile> DATABRICKS_WAREHOUSE_ID=<warehouse id> RELOAD=1 ./scripts/run_local.sh
# open http://127.0.0.1:8000
uv run pytest
```

`run_local.sh` reads the same `WRAPPED_*` settings as the app (`WRAPPED_ORG_NAME`, `WRAPPED_TIMEZONE`,
`WRAPPED_YEAR`, `WRAPPED_ALLOW_NAMES`). Any standard Databricks auth works in place of a profile, for example
`DATABRICKS_HOST` with `DATABRICKS_TOKEN`.

```
app/                 Databricks App source (FastAPI + static story UI, no build step)
  main.py            entry point: settings from env, cache, /api/wrapped
  wrapped/queries.py all SQL (aggregate-only) and the system tables it needs
  wrapped/stats.py   runs the queries in parallel, shapes the story payload
  wrapped/privacy.py names, anonymisation, SQL sanitising
  static/            index.html, app.css, app.js
deploy/setup_app.py  the setup job
resources/           bundle job definition
scripts/             deploy.sh, run_local.sh
tests/               privacy and payload tests
```

## Uninstall

```bash
databricks bundle destroy -t prod          # removes the setup job and the synced files
databricks apps delete workspace-wrapped   # removes the app and its service principal
databricks warehouses delete <warehouse-id>  # the workspace-wrapped-wh warehouse, if nothing else uses it
```

## Troubleshooting

- **"The record skipped" in the app**: open the app's **Logs** tab. `PERMISSION_DENIED` on a `system.*` table means
  the setup job's grants didn't apply. Re-run it as a metastore admin.
- **A card is missing**: its system table has no rows for the period, or that system schema isn't enabled.
- **Old data**: results are cached for 12 h per app instance. Redeploying (or restarting the app) refreshes them.

## License and trademarks

Licensed under the [Apache License 2.0](LICENSE); see also [NOTICE](NOTICE). This project is not affiliated with or endorsed by Databricks or Spotify. "Databricks" and
"Spotify Wrapped" are trademarks of their respective owners; the card names are a playful nod to the year-in-review
format.
