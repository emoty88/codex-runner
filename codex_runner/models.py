from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Prompt = Annotated[str, StringConstraints(min_length=1, max_length=100_000)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")]


McpEnv = Annotated[str, StringConstraints(pattern=r"^MCP_[A-Z0-9_]{1,80}$")]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RUNNER_", env_ignore_empty=True)

    data_dir: Path = Path("data")
    token_sha256: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    concurrency: int = Field(default=2, ge=1, le=32)
    poll_seconds: float = Field(default=1, gt=0, le=60)
    enable_codex: bool = False
    codex_bin: str = "codex"
    codex_home: Path | None = None
    allowed_mcp_servers: set[Slug] = Field(default_factory=set)
    mcp_env_vars: dict[Slug, set[McpEnv]] = Field(default_factory=dict)

    public_url: AnyHttpUrl | None = None
    owner_email: str | None = None
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None

    @model_validator(mode="after")
    def oauth_configuration(self):
        values = (
            self.public_url,
            self.owner_email,
            self.google_client_id,
            self.google_client_secret,
        )
        if not any(values):
            return self
        if not all(values) or not self.google_client_secret.get_secret_value():
            raise ValueError(
                "OAuth requires public_url, owner_email, google_client_id and google_client_secret"
            )
        url = self.public_url
        if (
            url.scheme != "https"
            or url.path not in (None, "/")
            or url.username
            or url.password
            or url.query is not None
            or url.fragment is not None
        ):
            raise ValueError("public_url must be an HTTPS origin without a path or credentials")
        self.owner_email = self.owner_email.strip().casefold()
        if (
            not self.owner_email
            or "@" not in self.owner_email
            or any(c.isspace() for c in self.owner_email)
        ):
            raise ValueError("owner_email must be a Gmail or Google Workspace address")
        return self


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Project(Input):
    name: Name
    instructions: str = Field(default="", max_length=100_000)
    provider: Literal["simulated", "codex"] = "simulated"
    paused: bool = False
    mcp_servers: list[Slug] = Field(default_factory=list, max_length=32)


class Schedule(Input):
    kind: Literal["manual", "cron", "interval", "once"] = "manual"
    cron: Annotated[str, StringConstraints(max_length=100)] | None = None
    timezone: Annotated[str, StringConstraints(max_length=100)] = "UTC"
    interval_seconds: int | None = Field(default=None, ge=1, le=31_536_000)
    run_at: datetime | None = None

    @model_validator(mode="after")
    def validate_schedule(self):
        expected = {"cron": self.cron, "interval": self.interval_seconds, "once": self.run_at}
        if any((value is not None) != (self.kind == kind) for kind, value in expected.items()):
            raise ValueError("Supply only the schedule field required by kind")
        try:
            zone = ZoneInfo(self.timezone)
        except (KeyError, ValueError) as error:
            raise ValueError("Unknown IANA timezone") from error
        if self.cron is not None:
            CronTrigger.from_crontab(self.cron, timezone=zone)
        if self.run_at is not None and self.run_at.utcoffset() is None:
            raise ValueError("run_at must include a UTC offset")
        return self

    def next_after(self, now: float, *, initial: bool = False) -> float | None:
        if self.kind == "once":
            return self.run_at.timestamp() if initial else None
        if self.kind == "interval":
            return now + self.interval_seconds
        if self.kind == "cron":
            current = datetime.fromtimestamp(now, UTC)
            trigger = CronTrigger.from_crontab(self.cron, timezone=ZoneInfo(self.timezone))
            following = trigger.get_next_fire_time(current, current)
            return following.timestamp() if following is not None else None
        return None


class ExecutionOptions(Input):
    prompt: Prompt
    skills: list[Slug] = Field(default_factory=list, max_length=8)
    timeout_seconds: int = Field(default=300, ge=1, le=86400)
    retries: int = Field(default=0, ge=0, le=5)


class Task(ExecutionOptions):
    project_id: UUID
    name: Name
    enabled: bool = True
    schedule: Schedule = Field(default_factory=Schedule)


class Skill(Input):
    markdown: Annotated[str, StringConstraints(min_length=1, max_length=100_000)]

    @model_validator(mode="after")
    def frontmatter(self):
        lines = self.markdown.splitlines()
        if not lines or lines[0] != "---" or "---" not in lines[1:]:
            raise ValueError("SKILL.md requires YAML frontmatter")
        metadata = lines[1 : lines.index("---", 1)]
        if not all(
            any(line.startswith(key) for line in metadata) for key in ("name:", "description:")
        ):
            raise ValueError("SKILL.md frontmatter requires name and description")
        return self


class Configuration(Input):
    version: Literal[1] = 1
    projects: dict[UUID, Project] = Field(max_length=500)
    tasks: list[Task] = Field(max_length=5000)

    @model_validator(mode="after")
    def validate_project_references(self):
        if any(task.project_id not in self.projects for task in self.tasks):
            raise ValueError("Every task must reference a project in the configuration")
        return self
