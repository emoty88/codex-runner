import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from .models import Configuration, ExecutionOptions, Project, Schedule, Task

SCHEMA = """
CREATE TABLE projects (
    id TEXT PRIMARY KEY, config TEXT NOT NULL, paused INTEGER NOT NULL
);
CREATE TABLE tasks (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    config TEXT NOT NULL, next_run REAL
);
CREATE INDEX tasks_due ON tasks(next_run) WHERE next_run IS NOT NULL;
CREATE TABLE executions (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
    task_id TEXT REFERENCES tasks(id), config TEXT NOT NULL,
    scheduled_at REAL, created_at REAL NOT NULL, available_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued', attempt INTEGER NOT NULL DEFAULT 0,
    started_at REAL, finished_at REAL, output TEXT, error TEXT,
    UNIQUE(task_id, scheduled_at)
);
CREATE INDEX executions_ready ON executions(status, available_at);
CREATE INDEX execution_history ON executions(created_at DESC, id DESC);
"""


class Missing(Exception):
    pass


class Conflict(Exception):
    pass


class Store:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    def initialize(self):
        with self.connection() as db:
            db.execute("PRAGMA journal_mode = WAL")
        with self.connection(write=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
            elif version not in (1, 2):
                raise RuntimeError(f"Unsupported database version {version}")
            if version == 1:
                db.execute("PRAGMA secure_delete = ON")
                db.execute("DROP TABLE IF EXISTS oauth_records")
            if version < 2:
                db.execute("PRAGMA user_version = 2")
            db.execute(
                """UPDATE executions SET status = 'interrupted', finished_at = ?,
                   error = 'Runner stopped during execution' WHERE status = 'running'""",
                (time.time(),),
            )
            db.execute(
                "UPDATE executions SET status = 'cancelled', finished_at = ? WHERE status = 'cancelling'",
                (time.time(),),
            )

    @staticmethod
    def required(row):
        if row is None:
            raise Missing
        return row

    def project(self, project_id: str) -> Project:
        with self.connection() as db:
            row = self.required(
                db.execute("SELECT config FROM projects WHERE id = ?", (project_id,)).fetchone()
            )
            return Project.model_validate_json(row["config"])

    def projects(self):
        with self.connection() as db:
            return [
                {"id": row["id"], **json.loads(row["config"])}
                for row in db.execute("SELECT * FROM projects ORDER BY id")
            ]

    def save_project(self, project: Project, project_id: str | None = None):
        with self.connection(write=True) as db:
            if project_id is None:
                project_id = str(uuid4())
                db.execute(
                    "INSERT INTO projects VALUES (?, ?, ?)",
                    (project_id, project.model_dump_json(), project.paused),
                )
            else:
                cursor = db.execute(
                    "UPDATE projects SET config = ?, paused = ? WHERE id = ?",
                    (project.model_dump_json(), project.paused, project_id),
                )
                if cursor.rowcount == 0:
                    raise Missing
        return {"id": project_id, **project.model_dump(mode="json")}

    def export_configuration(self):
        with self.connection() as db:
            db.execute("BEGIN")
            projects = {
                row["id"]: json.loads(row["config"])
                for row in db.execute("SELECT * FROM projects ORDER BY id")
            }
            tasks = [
                json.loads(row["config"])
                for row in db.execute("SELECT config FROM tasks ORDER BY id")
            ]
            return {"version": 1, "projects": projects, "tasks": tasks}

    def import_configuration(self, configuration: Configuration):
        project_ids = {source: str(uuid4()) for source in configuration.projects}
        task_ids = []
        now = time.time()
        with self.connection(write=True) as db:
            for source, project in configuration.projects.items():
                db.execute(
                    "INSERT INTO projects VALUES (?, ?, 1)",
                    (
                        project_ids[source],
                        project.model_copy(update={"paused": True}).model_dump_json(),
                    ),
                )
            for task in configuration.tasks:
                project_id = project_ids[task.project_id]
                task = task.model_copy(update={"project_id": UUID(project_id)})
                task_id = str(uuid4())
                next_run = task.schedule.next_after(now, initial=True) if task.enabled else None
                db.execute(
                    "INSERT INTO tasks VALUES (?, ?, ?, ?)",
                    (task_id, project_id, task.model_dump_json(), next_run),
                )
                task_ids.append(task_id)
        return {
            "project_ids": {str(key): value for key, value in project_ids.items()},
            "task_ids": task_ids,
        }

    @staticmethod
    def task_response(row):
        return {"id": row["id"], **json.loads(row["config"]), "next_run": row["next_run"]}

    def tasks(self, project_id: str | None):
        with self.connection() as db:
            if project_id is None:
                rows = db.execute("SELECT * FROM tasks ORDER BY id")
            else:
                rows = db.execute(
                    "SELECT * FROM tasks WHERE project_id = ? ORDER BY id", (project_id,)
                )
            return [self.task_response(row) for row in rows]

    def task(self, task_id: str):
        with self.connection() as db:
            row = self.required(
                db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            )
            return self.task_response(row)

    def save_task(self, task: Task, task_id: str | None = None):
        project_id = str(task.project_id)
        with self.connection(write=True) as db:
            self.required(
                db.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
            )
            next_run = task.schedule.next_after(time.time(), initial=True) if task.enabled else None
            if task_id is None:
                task_id = str(uuid4())
                db.execute(
                    "INSERT INTO tasks VALUES (?, ?, ?, ?)",
                    (task_id, project_id, task.model_dump_json(), next_run),
                )
            else:
                old = self.required(
                    db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                )
                if old["project_id"] != project_id:
                    raise Conflict("An existing task cannot move between projects")
                previous = Task.model_validate_json(old["config"])
                if task.enabled and previous.enabled and task.schedule == previous.schedule:
                    next_run = old["next_run"]
                db.execute(
                    "UPDATE tasks SET config = ?, next_run = ? WHERE id = ?",
                    (task.model_dump_json(), next_run, task_id),
                )
        return {"id": task_id, **task.model_dump(mode="json"), "next_run": next_run}

    @staticmethod
    def insert_execution(db, project_id, options, now, task_id=None, scheduled_at=None):
        execution_id = str(uuid4())
        db.execute(
            """INSERT INTO executions
               (id, project_id, task_id, config, scheduled_at, created_at, available_at)
               VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(task_id, scheduled_at) DO NOTHING""",
            (execution_id, project_id, task_id, options.model_dump_json(), scheduled_at, now, now),
        )
        return execution_id

    def enqueue(self, project_id=None, options=None, task_id=None):
        with self.connection(write=True) as db:
            if task_id is not None:
                row = self.required(
                    db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                )
                task = Task.model_validate_json(row["config"])
                project_id = str(task.project_id)
                options = ExecutionOptions.model_validate(
                    task.model_dump(include=set(ExecutionOptions.model_fields))
                )
            self.required(
                db.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
            )
            return self.insert_execution(db, project_id, options, time.time(), task_id)

    def schedule_and_claim(self, limit):
        now = time.time()
        with self.connection(write=True) as db:
            for row in db.execute(
                """SELECT tasks.* FROM tasks JOIN projects ON projects.id = tasks.project_id
                   WHERE tasks.next_run <= ? AND projects.paused = 0
                   ORDER BY tasks.next_run LIMIT 100""",
                (now,),
            ).fetchall():
                config = json.loads(row["config"])
                options = ExecutionOptions(
                    **{key: config[key] for key in ExecutionOptions.model_fields}
                )
                pending = db.execute(
                    """SELECT 1 FROM executions
                       WHERE task_id = ? AND scheduled_at IS NOT NULL AND status = 'queued'""",
                    (row["id"],),
                ).fetchone()
                if pending is None:
                    self.insert_execution(
                        db, row["project_id"], options, now, row["id"], row["next_run"]
                    )
                next_run = Schedule.model_validate(config["schedule"]).next_after(now)
                db.execute("UPDATE tasks SET next_run = ? WHERE id = ?", (next_run, row["id"]))
            rows = db.execute(
                """WITH ready AS (
                     SELECT executions.*, projects.config AS project_config,
                            row_number() OVER (
                                PARTITION BY project_id ORDER BY available_at, executions.id
                            ) AS position
                       FROM executions JOIN projects ON projects.id = executions.project_id
                      WHERE executions.status = 'queued' AND executions.available_at <= ?
                        AND projects.paused = 0 AND NOT EXISTS (
                            SELECT 1 FROM executions AS active
                             WHERE active.project_id = executions.project_id
                               AND active.status IN ('running', 'cancelling')
                        )
                   )
                   SELECT * FROM ready WHERE position = 1 ORDER BY available_at, id LIMIT ?""",
                (now, limit),
            ).fetchall()
            for row in rows:
                db.execute(
                    """UPDATE executions SET status = 'running', started_at = ?,
                       attempt = attempt + 1 WHERE id = ?""",
                    (now, row["id"]),
                )
            return [dict(row) | {"attempt": row["attempt"] + 1} for row in rows]

    @staticmethod
    def execution_response(row):
        result = dict(row)
        result.pop("config")
        return result

    def execution(self, execution_id):
        with self.connection() as db:
            row = self.required(
                db.execute("SELECT * FROM executions WHERE id = ?", (execution_id,)).fetchone()
            )
            return self.execution_response(row)

    def executions(self, project_id, limit, offset):
        with self.connection() as db:
            rows = db.execute(
                """SELECT * FROM executions WHERE (? IS NULL OR project_id = ?)
                   ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""",
                (project_id, project_id, limit, offset),
            )
            return [self.execution_response(row) for row in rows]

    def cancel(self, execution_id):
        with self.connection(write=True) as db:
            row = self.required(
                db.execute("SELECT status FROM executions WHERE id = ?", (execution_id,)).fetchone()
            )
            if row["status"] == "queued":
                db.execute(
                    "UPDATE executions SET status = 'cancelled', finished_at = ? WHERE id = ?",
                    (time.time(), execution_id),
                )
            elif row["status"] == "running":
                db.execute(
                    "UPDATE executions SET status = 'cancelling' WHERE id = ?", (execution_id,)
                )
                return True
            return False

    def finish(self, execution_id, status, output, error, retry_delay=None):
        now = time.time()
        with self.connection(write=True) as db:
            row = self.required(
                db.execute("SELECT status FROM executions WHERE id = ?", (execution_id,)).fetchone()
            )
            if row["status"] == "cancelling":
                status, error, retry_delay = "cancelled", None, None
            if retry_delay is not None:
                db.execute(
                    """UPDATE executions SET status = 'queued', available_at = ?,
                       output = ?, error = ? WHERE id = ?""",
                    (now + retry_delay, output, error, execution_id),
                )
            else:
                db.execute(
                    """UPDATE executions SET status = ?, finished_at = ?, output = ?,
                       error = ? WHERE id = ?""",
                    (status, now, output, error, execution_id),
                )
