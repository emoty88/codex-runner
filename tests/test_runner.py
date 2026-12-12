import hashlib
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codex_runner.api import create_app
from codex_runner.models import ExecutionOptions, Project, Settings
from codex_runner.store import Store

TOKEN = "integration-test-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out", "interrupted"}


def settings(path, **options):
    return Settings(
        data_dir=path,
        token_sha256=hashlib.sha256(TOKEN.encode()).hexdigest(),
        poll_seconds=0.02,
        **options,
    )


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(settings(tmp_path)), headers=HEADERS) as session:
        yield session


def create_project(client, **options):
    response = client.post("/v1/projects", json={"name": "Test project", **options})
    assert response.status_code == 201, response.text
    return response.json()


def wait_for(client, execution_id, states=TERMINAL):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        response = client.get(f"/v1/executions/{execution_id}")
        assert response.status_code == 200, response.text
        execution = response.json()
        if execution["status"] in states:
            return execution
        time.sleep(0.02)
    pytest.fail(f"Execution did not reach {states}: {execution}")


def test_authenticated_ad_hoc_execution_with_skill(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/v1/projects", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/v1/openapi.json").status_code == 200
    project_id = create_project(client, instructions="Project instructions")["id"]
    skill = {"markdown": "---\nname: report\ndescription: reporting\n---\nMake a table."}
    assert client.put("/v1/skills/report", json=skill).status_code == 204
    assert client.put("/v1/skills/bad.name", json=skill).status_code == 422
    response = client.post(
        f"/v1/projects/{project_id}/runs", json={"prompt": "Write the report", "skills": ["report"]}
    )
    assert response.status_code == 202
    execution_id = response.json()["id"]
    assert response.headers["location"] == f"/v1/executions/{execution_id}"
    result = wait_for(client, execution_id)
    assert result["status"] == "succeeded"
    assert "Project instructions" in result["output"]
    assert "Make a table." in result["output"]
    assert "Write the report" in result["output"]


def test_once_schedule_and_repeat_safe_update(client):
    project_id = create_project(client)["id"]
    task = {
        "project_id": project_id,
        "name": "Once",
        "prompt": "One scheduled run",
        "schedule": {
            "kind": "once",
            "run_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
        },
    }
    created = client.post("/v1/tasks", json=task)
    assert created.status_code == 201, created.text
    task_id = created.json()["id"]
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        rows = client.get("/v1/executions").json()
        if rows:
            break
        time.sleep(0.02)
    assert len(rows) == 1
    assert wait_for(client, rows[0]["id"])["status"] == "succeeded"
    assert (
        client.put(f"/v1/tasks/{task_id}", json=task | {"name": "Edited"}).json()["next_run"]
        is None
    )
    time.sleep(0.1)
    assert len(client.get("/v1/executions").json()) == 1
    invalid = task | {"schedule": {"kind": "cron", "cron": "* * * * *", "timezone": "Bad/Zone"}}
    assert client.post("/v1/tasks", json=invalid).status_code == 422


def test_paused_queue_can_cancel_or_resume(client):
    project = create_project(client, paused=True)
    project_id = project.pop("id")
    endpoint = f"/v1/projects/{project_id}/runs"
    first = client.post(endpoint, json={"prompt": "Cancel me"}).json()["id"]
    second = client.post(endpoint, json={"prompt": "Run after resume"}).json()["id"]
    time.sleep(0.08)
    assert client.get(f"/v1/executions/{first}").json()["status"] == "queued"
    assert client.post(f"/v1/executions/{first}/cancel").json()["status"] == "cancelled"
    assert client.put(f"/v1/projects/{project_id}", json=project | {"paused": False}).is_success
    assert wait_for(client, second)["status"] == "succeeded"


def fake_codex(tmp_path):
    executable = tmp_path / "fake-codex"
    executable.write_text(
        "#!/bin/sh\n"
        "read -r prompt\n"
        'case "$prompt" in\n'
        "  sleep) sleep 15;;\n"
        "  fail) echo intentional >&2; exit 2;;\n"
        '  *) printf "%s" "$prompt";;\n'
        "esac\n"
    )
    executable.chmod(0o700)
    return executable


def test_codex_process_cancel_timeout_and_retry(tmp_path):
    executable = fake_codex(tmp_path)
    with TestClient(
        create_app(settings(tmp_path, enable_codex=True, codex_bin=str(executable))),
        headers=HEADERS,
    ) as client:
        project_id = create_project(client, provider="codex")["id"]
        endpoint = f"/v1/projects/{project_id}/runs"

        response = client.post(endpoint, json={"prompt": "sleep\n"})
        execution_id = response.json()["id"]
        wait_for(client, execution_id, {"running"})
        client.post(f"/v1/executions/{execution_id}/cancel")
        assert wait_for(client, execution_id)["status"] == "cancelled"

        response = client.post(endpoint, json={"prompt": "sleep\n", "timeout_seconds": 1})
        assert wait_for(client, response.json()["id"])["status"] == "timed_out"

        response = client.post(endpoint, json={"prompt": "fail\n", "retries": 1})
        result = wait_for(client, response.json()["id"])
        assert result["status"] == "failed"
        assert result["attempt"] == 2
        assert "intentional" in result["error"]


def test_restart_recovers_durable_queue_without_replaying_unfinished_run(tmp_path: Path):
    store = Store(tmp_path / "runner.sqlite3")
    store.initialize()
    project_id = store.save_project(Project(name="Restart test"))["id"]
    old_run = store.enqueue(project_id, ExecutionOptions(prompt="Already started"))
    assert store.schedule_and_claim(1)[0]["id"] == old_run
    queued = store.enqueue(project_id, ExecutionOptions(prompt="Still pending"))

    with TestClient(create_app(settings(tmp_path)), headers=HEADERS) as client:
        assert wait_for(client, old_run)["status"] == "interrupted"
        assert wait_for(client, queued)["status"] == "succeeded"


def test_configuration_import_is_paused_and_remaps_tasks(client):
    original = create_project(client)
    task = {"project_id": original["id"], "name": "Saved", "prompt": "A saved prompt"}
    assert client.post("/v1/tasks", json=task).status_code == 201
    exported = client.get("/v1/configuration").json()
    response = client.post("/v1/configuration/import", json=exported)
    assert response.status_code == 201, response.text
    mapping = response.json()
    new_project = mapping["project_ids"][original["id"]]
    assert new_project != original["id"]
    assert client.get(f"/v1/projects/{new_project}").json()["paused"]
    assert client.get(f"/v1/tasks/{mapping['task_ids'][0]}").json()["project_id"] == new_project


def test_scheduler_serializes_workspaces_but_runs_independent_projects(tmp_path):
    store = Store(tmp_path / "runner.sqlite3")
    store.initialize()
    first = store.save_project(Project(name="First"))["id"]
    second = store.save_project(Project(name="Second"))["id"]
    options = ExecutionOptions(prompt="Queued")
    active = store.enqueue(first, options)
    waiting = store.enqueue(first, options)
    independent = store.enqueue(second, options)

    assert {row["id"] for row in store.schedule_and_claim(3)} == {active, independent}
    assert store.schedule_and_claim(3) == []
    store.finish(active, "succeeded", "Done", None)
    assert [row["id"] for row in store.schedule_and_claim(3)] == [waiting]


def test_same_operator_token_controls_api_and_mcp(client):
    mcp_request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"Accept": "application/json, text/event-stream"}
    assert client.get("/v1/projects").status_code == 200
    assert (
        client.get("/v1/projects", headers={"Authorization": "Bearer invalid"}).status_code == 401
    )
    response = client.post("/mcp", headers=headers, json=mcp_request)
    assert response.status_code == 200, response.text
    assert "execute_prompt" in {tool["name"] for tool in response.json()["result"]["tools"]}
    rejected = client.post(
        "/mcp", headers=headers | {"Authorization": "Bearer invalid"}, json=mcp_request
    )
    assert rejected.status_code == 401
    assert rejected.headers["www-authenticate"] == "Bearer"
    assert (
        client.post(
            "/mcp", headers=headers | {"Origin": "https://untrusted.example"}, json=mcp_request
        ).status_code
        == 403
    )
    assert client.get("/.well-known/oauth-protected-resource/mcp").status_code == 404


def test_upgrade_removes_legacy_sign_in_records_and_preserves_projects(tmp_path):
    store = Store(tmp_path / "runner.sqlite3")
    store.initialize()
    project = store.save_project(Project(name="Existing project"))
    with store.connection(write=True) as db:
        db.execute("PRAGMA user_version = 1")
        db.execute("CREATE TABLE oauth_records (payload TEXT NOT NULL)")
        db.execute("INSERT INTO oauth_records VALUES ('old grant')")

    with TestClient(create_app(settings(tmp_path)), headers=HEADERS) as client:
        assert client.get("/v1/projects").json() == [project]
        assert client.get("/oauth/login").status_code == 404
        assert client.get("/v1/oauth/grants").status_code == 404

    with store.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        assert (
            db.execute("SELECT name FROM sqlite_schema WHERE name = 'oauth_records'").fetchone()
            is None
        )
