import asyncio
import logging
import os
import re
import signal
import tomllib
from pathlib import Path
from typing import Protocol

from .models import ExecutionOptions, Project, Settings
from .skills import Skills
from .store import Store

log = logging.getLogger(__name__)
OUTPUT_LIMIT = 131_072


class Executor(Protocol):
    async def run(
        self, prompt: str, workspace: Path, project: Project
    ) -> tuple[str, str | None]: ...


class SimulatedExecutor:
    async def run(self, prompt: str, workspace: Path, project: Project) -> tuple[str, str | None]:
        await asyncio.sleep(0.05)
        return f"Simulated execution\n{prompt[:OUTPUT_LIMIT]}", None


class CodexExecutor:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.codex_home = (settings.codex_home or settings.data_dir / "codex").resolve()

    def arguments(self, project: Project):
        argv = [
            self.settings.codex_bin,
            "--ask-for-approval",
            "never",
            "exec",
            "--sandbox",
            "workspace-write",
            "--skip-git-repo-check",
            "--ephemeral",
            "-c",
            'shell_environment_policy.inherit="none"',
            "-c",
            "sandbox_workspace_write.network_access=false",
        ]
        config_path = self.codex_home / "config.toml"
        config = tomllib.loads(config_path.read_text()) if config_path.exists() else {}
        configured = set(config.get("mcp_servers", {}))
        requested = set(project.mcp_servers)
        if not requested <= configured & self.settings.allowed_mcp_servers:
            raise ValueError("Project requests an unavailable MCP server")
        for name in sorted(configured):
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name):
                raise ValueError(
                    "Use alphanumeric MCP server names with optional hyphens and underscores"
                )
            active = "true" if name in requested else "false"
            argv.extend(["-c", f"mcp_servers.{name}.enabled={active}"])
        return [*argv, "-"]

    async def run(self, prompt, workspace, project):
        allowed = (
            "PATH",
            "LANG",
            "LC_ALL",
            "HOME",
            "OPENAI_API_KEY",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
        )
        environment = {key: os.environ[key] for key in allowed if key in os.environ}
        for server in project.mcp_servers:
            for key in self.settings.mcp_env_vars.get(server, ()):
                if key in os.environ:
                    environment[key] = os.environ[key]
        self.codex_home.mkdir(mode=0o700, parents=True, exist_ok=True)
        environment["CODEX_HOME"] = str(self.codex_home)
        # Resolve configuration before starting the subprocess.
        argv = self.arguments(project)
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=workspace,
            env=environment,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )

        async def send():
            try:
                process.stdin.write(prompt.encode())
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                process.stdin.close()

        async def collect(stream):
            output = bytearray()
            truncated = False
            while chunk := await stream.read(8192):
                output.extend(chunk)
                if len(output) > OUTPUT_LIMIT:
                    del output[:-OUTPUT_LIMIT]
                    truncated = True
            prefix = "[Earlier output truncated]\n" if truncated else ""
            return prefix + output.decode(errors="replace")

        try:
            _, stdout, stderr = await asyncio.gather(
                send(), collect(process.stdout), collect(process.stderr)
            )
            status = await process.wait()
        finally:
            # Stop any children in the process group, including after timeout or cancellation.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()
        if status:
            log.warning("Codex exited with status %s", status)
            return stdout, f"Codex exited with status {status}\n{stderr}"
        return stdout, None


class Runner:
    def __init__(self, settings: Settings, store: Store, skills: Skills):
        self.settings = settings
        self.store = store
        self.skills = skills
        self.providers: dict[str, Executor] = {"simulated": SimulatedExecutor()}
        if settings.enable_codex:
            self.providers["codex"] = CodexExecutor(settings)
        self.running: dict[str, asyncio.Task] = {}
        self.wakeup = asyncio.Event()
        self.started: set[str] = set()

    async def run_one(self, row):
        execution_id = row["id"]
        self.started.add(execution_id)
        output = None
        error = None
        retry_delay = None
        status = "failed"
        options = ExecutionOptions.model_validate_json(row["config"])
        try:
            if self.store.execution(execution_id)["status"] == "cancelling":
                return
            project = Project.model_validate_json(row["project_config"])
            provider = self.providers.get(project.provider)
            if provider is None:
                raise ValueError(f"Execution provider unavailable: {project.provider}")
            workspace = self.settings.data_dir / "workspaces" / row["project_id"]
            workspace.mkdir(parents=True, exist_ok=True, mode=0o700)
            if workspace.resolve() != workspace:
                raise ValueError("Workspace path must stay within the data directory")
            documents = self.skills.resolve(row["project_id"], options.skills)
            prompt = "\n\n".join(filter(None, [project.instructions, *documents, options.prompt]))
            async with asyncio.timeout(options.timeout_seconds):
                output, error = await provider.run(prompt, workspace, project)
            status = "failed" if error else "succeeded"
        except TimeoutError:
            status, error = "timed_out", "Execution exceeded its timeout"
        except asyncio.CancelledError:
            status, error = "interrupted", "Execution interrupted"
            raise
        except (OSError, ValueError) as exc:
            error = str(exc)
        except Exception:
            log.exception("Execution %s failed", execution_id)
            error = "Internal execution error"
        finally:
            if status in {"failed", "timed_out"} and row["attempt"] <= options.retries:
                retry_delay = min(60, 2 ** row["attempt"])
            self.started.discard(execution_id)
            self.store.finish(execution_id, status, output, error, retry_delay)
            self.wakeup.set()

    async def loop(self):
        try:
            while True:
                self.wakeup.clear()
                self.running = {key: task for key, task in self.running.items() if not task.done()}
                for row in self.store.schedule_and_claim(
                    self.settings.concurrency - len(self.running)
                ):
                    task = asyncio.create_task(self.run_one(row))
                    self.running[row["id"]] = task
                try:
                    await asyncio.wait_for(self.wakeup.wait(), timeout=self.settings.poll_seconds)
                except TimeoutError:
                    pass
        finally:
            for task in self.running.values():
                task.cancel()
            await asyncio.gather(*self.running.values(), return_exceptions=True)

    def cancel(self, execution_id):
        if not self.store.cancel(execution_id):
            return
        task = self.running.get(execution_id)
        if task is not None and not task.done() and execution_id in self.started:
            task.cancel()
