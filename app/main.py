import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from databricks.sdk import WorkspaceClient
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from wrapped.stats import Period, StoryCache, build_story, collect

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

WAREHOUSE_ID = os.environ["DATABRICKS_WAREHOUSE_ID"]
YEAR = int(os.environ.get("WRAPPED_YEAR") or datetime.now().year)
TIMEZONE = os.environ.get("WRAPPED_TIMEZONE", "UTC")
ORG_NAME = os.environ.get("WRAPPED_ORG_NAME") or "Our"
ALLOW_NAMES = os.environ.get("WRAPPED_ALLOW_NAMES", "true").lower() == "true"
CACHE_TTL_SECONDS = 12 * 3600
# app.yaml runs uvicorn from the app's source root, which is also where static/ lives.
STATIC_DIR = Path("static")

# Locally this uses DATABRICKS_CONFIG_PROFILE; inside Databricks Apps it is the app's service principal.
workspace = WorkspaceClient()
workspace_id = str(workspace.get_workspace_id())


def _load() -> tuple[Period, dict]:
    period = Period.for_year(YEAR, TIMEZONE)
    return period, collect(workspace, WAREHOUSE_ID, workspace_id, period)


cache = StoryCache(_load, CACHE_TTL_SECONDS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    cache.get()  # start loading before the first visitor arrives
    yield


app = FastAPI(title="Workspace Wrapped", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.middleware("http")
async def no_stale_assets(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache"  # every redeploy must reach browsers immediately
    return response


@app.get("/api/wrapped")
def wrapped(anon: bool = False):
    loaded = cache.get()
    if loaded is None:
        if cache.error:
            return JSONResponse({"status": "error", "message": "The stats could not be loaded."}, status_code=503)
        return JSONResponse({"status": "loading"}, status_code=202)
    period, raw = loaded
    story = build_story(raw, period, ORG_NAME, anonymous=anon or not ALLOW_NAMES)
    story["meta"]["names_allowed"] = ALLOW_NAMES
    return story


@app.get("/api/health")
def health():
    return {"ok": True}


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
