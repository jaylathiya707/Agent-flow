"""Safe data processing tools (CSV analysis, structured filtering) reusing SafeToolRegistry."""

import csv
from io import StringIO
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ai_engine.execution.tool_registry import SafeToolRegistry, ToolExecutionError
from ai_engine.tools.schemas import ExternalToolSecurityError, ExternalToolValidationError


class CsvAnalyzeArgs(BaseModel):
    """Input schema for csv_analyze (reads workspace .csv file or inline CSV string)."""

    model_config = ConfigDict(extra="forbid")

    csv_text: str | None = Field(default=None, max_length=200000)
    relative_path: str | None = Field(default=None, min_length=1, max_length=260)
    max_preview_rows: int = Field(default=5, ge=1, le=25)

    @model_validator(mode="after")
    def require_source(self) -> "CsvAnalyzeArgs":
        if not self.csv_text and not self.relative_path:
            raise ValueError("Provide either 'csv_text' or 'relative_path'.")
        return self


class CsvColumnSummary(BaseModel):
    """Per-column summary computed safely from CSV rows."""

    column: str
    non_empty_count: int
    numeric_count: int
    min_value: float | None = None
    max_value: float | None = None
    sum_value: float | None = None
    avg_value: float | None = None


class CsvAnalyzeOutput(BaseModel):
    """Structured output returned by csv_analyze."""

    source: str
    row_count: int
    column_count: int
    columns: list[str] = Field(default_factory=list)
    column_stats: list[CsvColumnSummary] = Field(default_factory=list)
    preview_rows: list[dict[str, Any]] = Field(default_factory=list)


class DataFilterPredicate(BaseModel):
    """Single safe filter condition without arbitrary code execution."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(..., min_length=1, max_length=120)
    operator: Literal["eq", "neq", "contains", "gt", "lt", "in"]
    value: Any = None


class DataFilterArgs(BaseModel):
    """Input schema for structured multi-predicate filtering & sorting."""

    model_config = ConfigDict(extra="forbid")

    rows: list[dict[str, Any]] = Field(..., max_length=5000)
    predicates: list[DataFilterPredicate] = Field(default_factory=list, max_length=15)
    select_fields: list[str] = Field(default_factory=list, max_length=40)
    sort_by: str | None = Field(default=None, max_length=120)
    descending: bool = False
    limit: int = Field(default=100, ge=1, le=500)


class DataFilterOutput(BaseModel):
    """Structured output returned by data_filter."""

    input_count: int
    matched_count: int
    returned_count: int
    rows: list[dict[str, Any]] = Field(default_factory=list)


def _matches_predicate(row: dict[str, Any], pred: DataFilterPredicate) -> bool:
    actual = row.get(pred.field)
    op = pred.operator
    target = pred.value

    if op == "eq":
        return bool(actual == target)
    if op == "neq":
        return bool(actual != target)
    if op == "contains":
        if actual is None or target is None:
            return False
        return str(target).lower() in str(actual).lower()
    if op == "in":
        if not isinstance(target, (list, tuple, set)):
            raise ExternalToolValidationError("Operator 'in' requires a list value.")
        return actual in target
    if op in {"gt", "lt"}:
        if not isinstance(actual, (int, float)) or isinstance(actual, bool):
            return False
        if not isinstance(target, (int, float)) or isinstance(target, bool):
            raise ExternalToolValidationError(f"Operator '{op}' requires a numeric comparison value.")
        return actual > target if op == "gt" else actual < target
    return False


def run_csv_analyze(
    args: CsvAnalyzeArgs,
    *,
    safe_registry: SafeToolRegistry,
    max_file_bytes: int = 65536,
) -> dict[str, Any]:
    """Read bounded CSV text or workspace-validated .csv file and compute column statistics."""
    source_label = "inline_csv"
    raw_text = args.csv_text or ""

    if args.relative_path:
        if not args.relative_path.strip().lower().endswith(".csv"):
            raise ExternalToolSecurityError("Only .csv files are permitted in csv_analyze.")
        try:
            res = safe_registry.execute(
                "workspace_read_file",
                {"relative_path": args.relative_path},
                granted_permissions={"READ"},
                human_approved=False,
            )
        except ToolExecutionError as exc:
            raise ExternalToolValidationError(str(exc)) from exc
        raw_text = str(res.output.get("content") or "")
        source_label = f"workspace:{res.output.get('relative_path')}"

    if not raw_text.strip():
        raise ExternalToolValidationError("CSV content is empty.")
    if len(raw_text.encode("utf-8")) > max_file_bytes:
        raise ExternalToolSecurityError(
            f"CSV payload exceeds maximum allowed size ({max_file_bytes} bytes)."
        )

    reader = csv.DictReader(StringIO(raw_text))
    columns = [str(c) for c in (reader.fieldnames or []) if c is not None]
    if not columns:
        raise ExternalToolValidationError("CSV header row is missing or invalid.")

    rows = [dict(r) for r in reader]
    col_stats: list[CsvColumnSummary] = []
    for col in columns[:40]:
        non_empty = 0
        nums: list[float] = []
        for row in rows:
            val = row.get(col)
            if val is not None and str(val).strip() != "":
                non_empty += 1
                try:
                    nums.append(float(str(val).strip()))
                except ValueError:
                    pass
        if nums:
            total = sum(nums)
            col_stats.append(
                CsvColumnSummary(
                    column=col,
                    non_empty_count=non_empty,
                    numeric_count=len(nums),
                    min_value=round(min(nums), 4),
                    max_value=round(max(nums), 4),
                    sum_value=round(total, 4),
                    avg_value=round(total / len(nums), 4),
                )
            )
        else:
            col_stats.append(
                CsvColumnSummary(
                    column=col,
                    non_empty_count=non_empty,
                    numeric_count=0,
                )
            )

    return CsvAnalyzeOutput(
        source=source_label,
        row_count=len(rows),
        column_count=len(columns),
        columns=columns,
        column_stats=col_stats,
        preview_rows=rows[: args.max_preview_rows],
    ).model_dump()


def run_data_filter(args: DataFilterArgs) -> dict[str, Any]:
    """Filter, project, and sort structured JSON rows without code execution."""
    matched = [
        row
        for row in args.rows
        if all(_matches_predicate(row, pred) for pred in args.predicates)
    ]

    if args.sort_by:
        try:
            matched.sort(
                key=lambda row: (row.get(args.sort_by) is None, str(row.get(args.sort_by, ""))),
                reverse=args.descending,
            )
        except TypeError as exc:
            raise ExternalToolValidationError(
                f"Cannot sort by field '{args.sort_by}': {exc}"
            ) from exc

    sliced = matched[: args.limit]
    if args.select_fields:
        sliced = [{k: row[k] for k in args.select_fields if k in row} for row in sliced]

    return DataFilterOutput(
        input_count=len(args.rows),
        matched_count=len(matched),
        returned_count=len(sliced),
        rows=sliced,
    ).model_dump()


__all__ = [
    "CsvAnalyzeArgs",
    "CsvAnalyzeOutput",
    "CsvColumnSummary",
    "DataFilterArgs",
    "DataFilterOutput",
    "DataFilterPredicate",
    "run_csv_analyze",
    "run_data_filter",
]
