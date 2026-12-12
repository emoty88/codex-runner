import asyncio
import fcntl
import os
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from mcp.server.auth.routes import build_resource_metadata_url, create_protected_resource_routes
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.middleware.base import BaseHTTPMiddleware

from .execution import Runner
from .models import Configuration, ExecutionOptions, Project, Settings, Skill, Slug, Task
from .oauth import RunnerOAuth
from .operator_token import operator_token_matches
from .skills import Skills
from .store import Conflict, Missing, Store
from .web_auth import mount_login


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    root = settings.data_dir.resolve()
    settings = settings.model_copy(update={"data_dir": root})
    store = Store(root / "runner.sqlite3")
    skills = Skills(root / "skills")
    runner = Runner(settings, store, skills)

    oauth = RunnerOAuth(settings, store) if settings.public_url else None
    if oauth is None:
        mcp = FastMCP(
            "Codex Runner",
            instructions="Manage the owner's projects, tasks, and executions.",
            streamable_http_path="/mcp",
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
    else:
        mcp = FastMCP(
            "Codex Runner",
            instructions="Manage the owner's projects, tasks, and executions.",
            auth_server_provider=oauth,
            auth=AuthSettings(
                issuer_url=oauth.issuer,
                resource_server_url=oauth.mcp_resource,
                validate_token_resource=True,
                required_scopes=["mcp"],
                client_registration_options=ClientRegistrationOptions(
                    enabled=True,
                    valid_scopes=["mcp", "api"],
                    default_scopes=["mcp"],
                ),
                revocation_options=RevocationOptions(enabled=True),
            ),
            streamable_http_path="/mcp",
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(
                allowed_hosts=[urlsplit(oauth.issuer).netloc],
                allowed_origins=[oauth.issuer],
            ),
        )

    @asynccontextmanager
    async def lifespan(app):
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(root / "runner.lock", os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(descriptor, "r+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError("Another runner is using this data directory") from error
            store.initialize()
            async with AsyncExitStack() as stack:
                if oauth is not None:
                    oauth.initialize()
                await stack.enter_async_context(mcp.session_manager.run())
                worker = asyncio.create_task(runner.loop())
                app.state.worker = worker
                try:
                    yield
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)

    app = FastAPI(
        title="Codex Runner",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    bearer = HTTPBearer(auto_error=False)

    def is_operator(credentials):
        return credentials is not None and operator_token_matches(
            credentials.credentials, settings.token_sha256
        )

    async def authenticate(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ):
        if is_operator(credentials):
            return
        challenge = "Bearer"
        if oauth is not None:
            if credentials is not None:
                token = await oauth.load_access_token(credentials.credentials)
                if token and token.resource == oauth.api_resource and "api" in token.scopes:
                    return
            metadata = build_resource_metadata_url(AnyHttpUrl(oauth.api_resource))
            challenge = f'Bearer resource_metadata="{metadata}", scope="api"'
        raise HTTPException(401, "Valid bearer token required", {"WWW-Authenticate": challenge})

    def operator_only(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if not is_operator(credentials):
            raise HTTPException(401, "Operator token required", {"WWW-Authenticate": "Bearer"})

    api = APIRouter(prefix="/v1", dependencies=[Depends(authenticate)])

    @app.exception_handler(Missing)
    async def missing(request: Request, exception: Missing):
        return JSONResponse({"detail": "Resource not found"}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(request: Request, exception: Conflict):
        return JSONResponse({"detail": str(exception)}, status_code=409)

    @app.get("/healthz", include_in_schema=False)
    async def health():
        if app.state.worker.done():
            raise HTTPException(503, "Execution loop unavailable")
        return {"status": "ok"}

    @api.get("/openapi.json", include_in_schema=False)
    def schema():
        return app.openapi()

    def validate_project(project):
        if project.provider not in runner.providers:
            raise HTTPException(422, "Execution provider unavailable")
        if project.mcp_servers and (
            project.provider != "codex"
            or not set(project.mcp_servers) <= settings.allowed_mcp_servers
        ):
            raise HTTPException(422, "MCP servers must be allowed by the operator")

    @api.get("/configuration")
    def export_configuration():
        return store.export_configuration()

    @api.post("/configuration/import", status_code=201)
    def import_configuration(configuration: Configuration):
        for project in configuration.projects.values():
            validate_project(project)
        return store.import_configuration(configuration)

    @api.get("/integrations")
    def integrations():
        return sorted(settings.allowed_mcp_servers)

    @api.get("/projects")
    def list_projects():
        return store.projects()

    @api.post("/projects", status_code=201)
    def create_project(project: Project):
        validate_project(project)
        return store.save_project(project)

    @api.get("/projects/{project_id}")
    def get_project(project_id: UUID):
        return {"id": str(project_id), **store.project(str(project_id)).model_dump(mode="json")}

    @api.put("/projects/{project_id}")
    async def update_project(project_id: UUID, project: Project):
        validate_project(project)
        result = store.save_project(project, str(project_id))
        runner.wakeup.set()
        return result

    @api.get("/tasks")
    def list_tasks(project_id: UUID | None = None):
        return store.tasks(str(project_id) if project_id else None)

    @api.post("/tasks", status_code=201)
    async def create_task(task: Task):
        result = store.save_task(task)
        runner.wakeup.set()
        return result

    @api.get("/tasks/{task_id}")
    def get_task(task_id: UUID):
        return store.task(str(task_id))

    @api.put("/tasks/{task_id}")
    async def update_task(task_id: UUID, task: Task):
        result = store.save_task(task, str(task_id))
        runner.wakeup.set()
        return result

    def accepted(execution_id):
        runner.wakeup.set()
        return JSONResponse(
            {"id": execution_id},
            status_code=202,
            headers={"Location": f"/v1/executions/{execution_id}"},
        )

    @api.post("/tasks/{task_id}/runs", status_code=202)
    async def run_task(task_id: UUID):
        return accepted(store.enqueue(task_id=str(task_id)))

    @api.post("/projects/{project_id}/runs", status_code=202)
    async def run_prompt(project_id: UUID, options: ExecutionOptions):
        return accepted(store.enqueue(project_id=str(project_id), options=options))

    @api.get("/executions")
    def list_executions(
        project_id: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        return store.executions(str(project_id) if project_id else None, limit, offset)

    @api.get("/executions/{execution_id}")
    def get_execution(execution_id: UUID):
        return store.execution(str(execution_id))

    @api.post("/executions/{execution_id}/cancel", status_code=202)
    async def cancel_execution(execution_id: UUID):
        runner.cancel(str(execution_id))
        return store.execution(str(execution_id))

    @api.get("/skills")
    def list_shared_skills():
        return skills.list(None)

    @api.get("/skills/{name}")
    def get_shared_skill(name: Slug):
        return {"markdown": skills.read(None, name)}

    @api.put("/skills/{name}", status_code=204)
    def put_shared_skill(name: Slug, skill: Skill):
        skills.put(None, name, skill.markdown)
        return Response(status_code=204)

    @api.delete("/skills/{name}", status_code=204)
    def delete_shared_skill(name: Slug):
        skills.delete(None, name)
        return Response(status_code=204)

    @api.get("/projects/{project_id}/skills")
    def list_project_skills(project_id: UUID):
        store.project(str(project_id))
        return skills.list(str(project_id))

    @api.get("/projects/{project_id}/skills/{name}")
    def get_project_skill(project_id: UUID, name: Slug):
        store.project(str(project_id))
        return {"markdown": skills.read(str(project_id), name)}

    @api.put("/projects/{project_id}/skills/{name}", status_code=204)
    def put_project_skill(project_id: UUID, name: Slug, skill: Skill):
        store.project(str(project_id))
        skills.put(str(project_id), name, skill.markdown)
        return Response(status_code=204)

    @api.delete("/projects/{project_id}/skills/{name}", status_code=204)
    def delete_project_skill(project_id: UUID, name: Slug):
        store.project(str(project_id))
        skills.delete(str(project_id), name)
        return Response(status_code=204)

    if oauth is not None:

        @api.get("/oauth/grants", dependencies=[Depends(operator_only)])
        def list_grants():
            return oauth.grants()

        @api.delete(
            "/oauth/grants/{grant_id}", status_code=204, dependencies=[Depends(operator_only)]
        )
        def revoke_grant(grant_id: str):
            oauth.revoke_grant(grant_id)
            return Response(status_code=204)

    app.include_router(api)
    if oauth is not None:
        mount_login(app, oauth)
        app.router.routes.extend(
            create_protected_resource_routes(
                resource_url=AnyHttpUrl(oauth.api_resource),
                authorization_servers=[AnyHttpUrl(oauth.issuer)],
                scopes_supported=["api"],
            )
        )

    async def authenticate_mcp(request: Request, call_next):
        # The shared-token client authenticates with an explicit header.
        if request.headers.get("origin") is not None:
            return JSONResponse({"detail": "Browser origins are unsupported"}, status_code=403)
        if not is_operator(await bearer(request)):
            return JSONResponse(
                {"detail": "Valid bearer token required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        return await call_next(request)

    mcp.tool(description="List all projects.")(list_projects)
    mcp.tool(description="Create a project.")(create_project)
    mcp.tool(description="Replace a project definition to update or pause it.")(update_project)
    mcp.tool(description="List saved tasks, optionally for one project.")(list_tasks)
    mcp.tool(description="Create a task with an optional schedule.")(create_task)
    mcp.tool(description="Replace a saved task definition.")(update_task)
    mcp.tool(description="Get the state and output of an execution.")(get_execution)
    mcp.tool(description="Request cancellation of an execution.")(cancel_execution)

    @mcp.tool()
    async def run_saved_task(task_id: UUID) -> dict[str, str]:
        """Queue a saved task and return its execution ID."""
        execution_id = store.enqueue(task_id=str(task_id))
        runner.wakeup.set()
        return {"id": execution_id}

    @mcp.tool()
    async def execute_prompt(project_id: UUID, options: ExecutionOptions) -> dict[str, str]:
        """Queue an ad-hoc prompt and return its execution ID."""
        execution_id = store.enqueue(project_id=str(project_id), options=options)
        runner.wakeup.set()
        return {"id": execution_id}

    @mcp.tool()
    def execution_history(project_id: UUID | None = None, limit: int = 20, offset: int = 0):
        """List recent executions and their results."""
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("limit must be 1–200 and offset must be nonnegative")
        return store.executions(str(project_id) if project_id else None, limit, offset)

    mcp_app = mcp.streamable_http_app()
    if oauth is None:
        mcp_app.add_middleware(BaseHTTPMiddleware, dispatch=authenticate_mcp)
    app.mount("/", mcp_app)
    return app
