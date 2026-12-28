"""The discovery draft: what code, a person or a document proposes for a source.

A draft is not checked against the catalog. ``propose.to_changes`` does that.
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from living_reports.semantic.kinds import IDENTIFIER, Agg, FilterSpec, Format
from living_reports.sources.base import Catalog, ColumnInfo, TableInfo

TIME_TYPES = ("datetime", "date")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DraftSynonyms(_Strict):
    field: str
    synonyms: list[str] = []


class DraftDataset(_Strict):
    name: str
    time_field: str | None = None
    dimensions: list[str] = []
    description: str = ""
    field_synonyms: list[DraftSynonyms] = []


class DraftRelationship(_Strict):
    name: str
    from_dataset: str
    to_dataset: str
    from_columns: list[str]
    to_columns: list[str]
    confidence: float = Field(ge=0, le=1)


class DraftMetric(_Strict):
    """The flat form of a typed measure (plan ruling 2)."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    label: str
    format: Format
    definition: str = ""
    synonyms: list[str] = []
    agg: Agg
    field: str | None = None
    dataset: str | None = None
    filter: FilterSpec | None = None
    better: Literal["higher", "lower"] | None = None

    @model_validator(mode="after")
    def _needs_input(self) -> "DraftMetric":
        if self.agg == "count":
            if self.field is None and self.dataset is None:
                raise ValueError("count needs a dataset or a field")
        elif self.field is None:
            raise ValueError(f"{self.agg} needs a field")
        return self


class DraftRatio(_Strict):
    """One metric of this draft over another one, by metric name."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    label: str
    format: Format
    definition: str = ""
    synonyms: list[str] = []
    numerator: str
    denominator: str
    better: Literal["higher", "lower"] | None = None


class DiscoveryDraft(_Strict):
    datasets: list[DraftDataset] = Field(min_length=1)
    relationships: list[DraftRelationship] = []
    metrics: list[DraftMetric] = []
    ratios: list[DraftRatio] = []


# The tables and columns that a draft can use --------------------------------------------


def mappable(column: ColumnInfo) -> bool:
    return column.type is not None and IDENTIFIER.match(column.name) is not None


def unmappable_reason(column: ColumnInfo) -> str:
    if column.type is None:
        return f"unsupported type {column.source_type}"
    return f"the name {column.name!r} is not an identifier"


def dataset_tables(catalog: Catalog) -> dict[str, TableInfo]:
    """Dataset name -> table, for tables with an identifier name and a mappable column.

    The first table of a name wins (two schemas can hold the same table name).
    """
    out: dict[str, TableInfo] = {}
    for table in catalog.tables:
        if IDENTIFIER.match(table.name) and table.name not in out:
            if any(mappable(c) for c in table.columns):
                out[table.name] = table
    return out
