"""Idempotent setup for Workspace Wrapped: warehouse -> app -> grants -> source deploy -> viewer access.

Runs as the job's identity, which must be able to grant on the `system` catalog (metastore admin).
"""

import argparse
import json
import logging
import sys

from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import NotFound
from databricks.sdk.service.apps import (
    App,
    AppAccessControlRequest,
    AppDeployment,
    AppDeploymentMode,
    AppPermissionLevel,
    AppResource,
    AppResourceSqlWarehouse,
    AppResourceSqlWarehouseSqlWarehousePermission,
    ComputeState,
)
from databricks.sdk.service.catalog import PermissionsChange, Privilege
from databricks.sdk.service.sql import (
    CreateWarehouseRequestWarehouseType,
    EndpointTagPair,
    EndpointTags,
    WarehouseAccessControlRequest,
    WarehousePermissionLevel,
)
from databricks.sdk.service.workspace import ImportFormat

log = logging.getLogger("wrapped.setup")
WAREHOUSE_RESOURCE = "sql-warehouse"
# Marks apps this job created, so it never takes over an unrelated app that happens to share the name.
APP_DESCRIPTION = "Workspace Wrapped: this workspace's year in data"


def ensure_warehouse(w: WorkspaceClient, name: str) -> str:
    for wh in w.warehouses.list():
        if wh.name == name:
            log.info("Warehouse %s exists (%s)", name, wh.id)
            if not wh.enable_serverless_compute or wh.cluster_size != "2X-Small":
                log.warning("Reusing %s as is (serverless=%s, size=%s); it differs from the 2X-Small serverless "
                            "warehouse this job would create", name, wh.enable_serverless_compute, wh.cluster_size)
            return wh.id
    log.info("Creating serverless warehouse %s", name)
    wh = w.warehouses.create_and_wait(
        name=name,
        cluster_size="2X-Small",
        min_num_clusters=1,
        max_num_clusters=1,
        auto_stop_mins=10,
        enable_serverless_compute=True,
        warehouse_type=CreateWarehouseRequestWarehouseType.PRO,
        tags=EndpointTags(custom_tags=[EndpointTagPair(key="project", value="workspace-wrapped")]),
    )
    return wh.id


def render_app_yaml(w: WorkspaceClient, source_path: str, year: str, timezone: str, org: str, allow_names: bool) -> None:
    """Writes the app's runtime settings from the job parameters, so bundle variables drive the app."""
    q = json.dumps  # a JSON string is a valid YAML double-quoted scalar, so any value is quoted safely
    content = f"""command: ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
env:
  - name: DATABRICKS_WAREHOUSE_ID
    valueFrom: {WAREHOUSE_RESOURCE}
  - name: WRAPPED_YEAR
    value: {q(year)}
  - name: WRAPPED_TIMEZONE
    value: {q(timezone)}
  - name: WRAPPED_ORG_NAME
    value: {q(org)}
  - name: WRAPPED_ALLOW_NAMES
    value: {q(str(allow_names).lower())}
"""
    w.workspace.upload(f"{source_path}/app.yaml", content.encode(), format=ImportFormat.AUTO, overwrite=True)


def ensure_app(w: WorkspaceClient, name: str, warehouse_id: str) -> App:
    warehouse = AppResource(
        name=WAREHOUSE_RESOURCE,
        description="SQL warehouse the Wrapped queries run on",
        sql_warehouse=AppResourceSqlWarehouse(
            id=warehouse_id, permission=AppResourceSqlWarehouseSqlWarehousePermission.CAN_USE
        ),
    )
    try:
        app = w.apps.get(name)
    except NotFound:
        log.info("Creating app %s", name)
        return w.apps.create_and_wait(App(name=name, description=APP_DESCRIPTION, resources=[warehouse]))

    if app.description != APP_DESCRIPTION:
        raise ValueError(f"An app named {name!r} already exists and was not created by this setup job; "
                         "pick another name with --var app_name=...")
    current = next((r for r in app.resources or [] if r.name == WAREHOUSE_RESOURCE), None)
    if not (current and current.sql_warehouse and current.sql_warehouse.id == warehouse_id):
        log.info("Pointing app %s at warehouse %s", name, warehouse_id)
        # Masked update of `resources` only, keeping any other resources an admin added in the UI.
        others = [r for r in app.resources or [] if r.name != WAREHOUSE_RESOURCE]
        w.apps.create_update_and_wait(name, "resources", app=App(name=name, resources=others + [warehouse]))
        app = w.apps.get(name)
    if app.compute_status and app.compute_status.state in (ComputeState.STOPPED, ComputeState.STOPPING):
        log.info("Starting app compute")
        app = w.apps.start_and_wait(name)
    return app


def grant_system_tables(w: WorkspaceClient, principal: str, tables: list[str]) -> None:
    def grant(securable_type: str, full_name: str, privilege: Privilege) -> bool:
        try:
            w.grants.update(securable_type, full_name, changes=[PermissionsChange(principal=principal, add=[privilege])])
        except NotFound:  # system schema not enabled on this metastore; the app skips cards that need it
            log.warning("Skipping grant on %s %s: not found", securable_type, full_name)
            return False
        return True

    grant("catalog", "system", Privilege.USE_CATALOG)
    schemas = {s for s in sorted({t.rsplit(".", 1)[0] for t in tables}) if grant("schema", s, Privilege.USE_SCHEMA)}
    granted = [t for t in tables if t.rsplit(".", 1)[0] in schemas and grant("table", t, Privilege.SELECT)]
    log.info("Granted SELECT on %d of %d system tables to %s", len(granted), len(tables), principal)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-name", required=True)
    parser.add_argument("--warehouse-name", required=True)
    parser.add_argument("--source-path", required=True, help="Workspace folder holding the app source")
    parser.add_argument("--year", required=True)
    parser.add_argument("--timezone", required=True)
    parser.add_argument("--org-name", required=True)
    parser.add_argument("--allow-names", choices=["true", "false"], required=True)
    parser.add_argument("--viewer-group", default="", help="Group that may open the app; empty to skip")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    source_path = args.source_path.removeprefix("/Workspace")  # workspace API form, e.g. /Users/x/app
    deploy_path = f"/Workspace{source_path}"  # filesystem form, used by Apps and for imports
    # The list of system tables lives next to the queries that use them, in the deployed app source.
    sys.path.insert(0, deploy_path)
    from wrapped.queries import SYSTEM_TABLES

    w = WorkspaceClient()
    warehouse_id = ensure_warehouse(w, args.warehouse_name)
    render_app_yaml(w, source_path, args.year, args.timezone, args.org_name, args.allow_names == "true")
    app = ensure_app(w, args.app_name, warehouse_id)
    principal = app.service_principal_client_id

    # Grants go first so the freshly deployed app can read system tables on its first load.
    grant_system_tables(w, principal, SYSTEM_TABLES)
    w.warehouses.update_permissions(
        warehouse_id,
        access_control_list=[
            WarehouseAccessControlRequest(service_principal_name=principal, permission_level=WarehousePermissionLevel.CAN_USE)
        ],
    )

    log.info("Deploying %s from %s", args.app_name, deploy_path)
    deployment = w.apps.deploy_and_wait(
        args.app_name, AppDeployment(source_code_path=deploy_path, mode=AppDeploymentMode.SNAPSHOT)
    )
    log.info("Deployment %s: %s", deployment.deployment_id, deployment.status.message if deployment.status else "")

    if args.viewer_group:
        w.apps.update_permissions(
            args.app_name,
            access_control_list=[
                AppAccessControlRequest(group_name=args.viewer_group, permission_level=AppPermissionLevel.CAN_USE)
            ],
        )
        log.info("Group %s can use the app", args.viewer_group)

    log.info("Done: %s", w.apps.get(args.app_name).url)


if __name__ == "__main__":
    main()
