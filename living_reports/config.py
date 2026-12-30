"""Settings. Every value can come from an ``LR_`` environment variable."""
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SourceConfig(BaseModel):
    """One configured source. ``LR_SOURCES`` holds a JSON object of id -> config."""

    kind: Literal["duckdb", "postgres"]
    path: str | None = None
    dsn: str | None = None
    files: dict[str, str] = {}

    @model_validator(mode="after")
    def _location(self) -> "SourceConfig":
        if self.kind == "duckdb" and not (self.path or self.files):
            raise ValueError("A duckdb source needs a path or files.")
        if self.kind == "postgres" and not self.dsn:
            raise ValueError("A postgres source needs a dsn.")
        return self

    def __repr__(self) -> str:  # a DSN can hold a password
        return f"SourceConfig(kind={self.kind!r})"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LR_", extra="ignore")

    # The demo: "retail", "fraud", or "hr" (generated data), or "orders" (the unit tests'
    # model, with its data in source_path).
    demo: Literal["retail", "fraud", "hr", "orders"] = "retail"
    # Default: .folio-data/<demo>, so the demos never share reports, caches, or graphs.
    data_dir: Path = Path(".folio-data")
    # The Parquet file of the orders demo.
    source_path: Path | None = None
    sources: dict[str, SourceConfig] = {}
    # The Postgres DSN for the demo loader script and the live Postgres tests.
    pg_dsn: str | None = None
    port: int = 8100
    small_model: str | None = None
    frontier_model: str | None = None
    checker_model: str | None = None
    # The model that checks each sentence of a narrative against its findings. Default: the writer's.
    verify_model: str | None = None
    # A second check of a section asks only about the sentences that have no verdict yet.
    verify_changed_only: bool = True
    # The prompt cache of a hosted model whose price has ``cache_write`` (pricing.yaml).
    # "auto": the part of a prompt that Folio sends again is marked, and nothing else is written.
    # "off": nothing is written. "provider": Folio sends no cache setting.
    prompt_cache: Literal["auto", "off", "provider"] = "auto"
    # A decision model (``/v1/systemone``) for choices, and the judge of the narrative.
    # Each step is off when its model is not set. The judge defaults to the decision model.
    decide_model: str | None = None
    judge_model: str | None = None
    # The server with ``/v1/systemone``. Default: the Ollama server.
    decide_base_url: str | None = None
    # Probabilities from a decision model are not calibrated; tune these with the eval.
    # "decision": the decision model routes a plain question, and the language model routes
    # the rest. "model": the language model routes every question.
    route_mode: Literal["decision", "model"] = "decision"
    decide_confident: float = 0.8
    decide_unsure: float = 0.75
    decide_answerable_floor: float = 0.3
    judge_floor: float = 0.5
    # The decision model's pick of a filter value from a shortlist of near values: a lower
    # probability counts as "none of these", and the question gets a clarify.
    value_pick_min: float = 0.5
    # Writer attempts before the code-only text: each attempt runs the code checks and the rubric.
    narrate_attempts: int = 3
    # Order the follow-up chips with the decision model. Off: the insight eval found the 4B
    # ranking below the vocabulary order.
    rank_follow_ups: bool = False
    # The decision model that ranks the chips. Default: LR_DECIDE_MODEL.
    rank_model: str | None = None
    # The agent loop for "why" and multi-step questions (harness/agent.py), and its cost cap
    # per question in US dollars.
    agent_loop: bool = False
    agent_max_cost: float = 0.02
    # Tables that one discovery run reads; each table past the limit is listed by name.
    discovery_max_tables: int = Field(default=100, ge=1)
    # The model suggests a join for a column that code could not place. Off: in the discovery
    # eval, 7 of 17 suggestions were right.
    discovery_suggest_joins: bool = False
    # Check each modeled source for changed tables and columns every this many minutes. 0: off.
    sync_minutes: int = Field(default=0, ge=0)
    demo_mode: bool = True
    public_url: str = "http://localhost:3100"
    export_template: Path = Path("living_reports/web/dist-export/export.html")

    @model_validator(mode="after")
    def _demo_data_dir(self) -> "Settings":
        if "data_dir" not in self.model_fields_set and self.demo != "orders":
            self.data_dir = Path(".folio-data") / self.demo
        return self


def get_settings() -> Settings:
    # Read on each call: tests and the demo change the environment between runs.
    return Settings()
