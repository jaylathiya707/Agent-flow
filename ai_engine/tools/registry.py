"""Unified ExternalToolRegistry wrapping Phase 6B SafeToolRegistry + Phase 9 external tools."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_engine.execution.tool_registry import (
    CalculateArgs,
    JsonProcessArgs,
    SafeToolRegistry,
    ToolExecutionError,
    WorkspaceReadFileArgs,
    WorkspaceWriteFileArgs,
)
from ai_engine.tools.data_tools import (
    CsvAnalyzeArgs,
    CsvAnalyzeOutput,
    DataFilterArgs,
    DataFilterOutput,
    run_csv_analyze,
    run_data_filter,
)
from ai_engine.tools.http_client import (
    ControlledHttpClient,
    HttpApiGetArgs,
    HttpApiOutput,
    HttpApiPostArgs,
)
from ai_engine.tools.schemas import (
    ExternalToolDefinition,
    ExternalToolNotFoundError,
    ExternalToolValidationError,
    RetryPolicy,
    ToolPermissionLevel,
)
from ai_engine.tools.web_search import (
    WebSearchArgs,
    WebSearchOutput,
    WebSearchProvider,
)


class GenericStructuredOutput(BaseModel):
    """Generic structured dictionary output schema for dynamic Phase 6B bridge tools."""

    model_config = ConfigDict(extra="allow")
    result: Any = None


@dataclass
class RegisteredExternalTool:
    """Internal tool entry binding metadata, Pydantic I/O schemas, and safe callable."""

    definition: ExternalToolDefinition
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    handler: Callable[[BaseModel], dict[str, Any]]
    is_live_data: bool = False


def _map_execution_perm_to_level(exec_perm: str) -> ToolPermissionLevel:
    if exec_perm == "WRITE":
        return "WRITE"
    return "READ"


class ExternalToolRegistry:
    """Central discoverable registry for Phase 9 external tools and Phase 6B safe tools."""

    def __init__(
        self,
        *,
        workspace_root: Path | str,
        max_file_bytes: int = 65536,
        web_search_provider: WebSearchProvider,
        http_client: ControlledHttpClient,
        default_timeout_seconds: float = 10.0,
    ) -> None:
        self._safe_registry = SafeToolRegistry(
            workspace_root=workspace_root,
            max_file_bytes=max_file_bytes,
        )
        self._max_file_bytes = max_file_bytes
        self._web_search_provider = web_search_provider
        self._http_client = http_client
        self._default_timeout_seconds = max(0.05, min(float(default_timeout_seconds), 60.0))
        self._tools: dict[str, RegisteredExternalTool] = {}
        self._register_defaults()

    @property
    def safe_registry(self) -> SafeToolRegistry:
        return self._safe_registry

    def register_tool(self, entry: RegisteredExternalTool) -> None:
        """Register or replace a validated tool entry."""
        self._tools[entry.definition.tool_id] = entry

    def _register_defaults(self) -> None:
        # 1. Web Search (READ, idempotent, bounded retry on rate-limit/timeout)
        search_note = (
            None
            if self._web_search_provider.is_configured
            else "Set AGENTFLOW_WEB_SEARCH_PROVIDER and AGENTFLOW_WEB_SEARCH_API_KEY to enable live web search."
        )
        self.register_tool(
            RegisteredExternalTool(
                definition=ExternalToolDefinition(
                    tool_id="web_search",
                    name="Live Web Search",
                    description=(
                        "Query an approved REST web search provider using environment credentials "
                        "and return titled snippets with preserved source URLs."
                    ),
                    category="web_search",
                    permission_level="READ",
                    requires_approval=False,
                    is_idempotent=True,
                    timeout_seconds=self._default_timeout_seconds,
                    retry_policy=RetryPolicy(
                        retryable=True,
                        max_attempts=3,
                        base_delay_seconds=0.3,
                        max_delay_seconds=2.0,
                    ),
                    enabled=True,
                    configured=self._web_search_provider.is_configured,
                    configuration_note=search_note,
                    source="builtin",
                    input_schema=WebSearchArgs.model_json_schema(),
                    output_schema=WebSearchOutput.model_json_schema(),
                ),
                input_model=WebSearchArgs,
                output_model=WebSearchOutput,
                handler=lambda parsed: self._web_search_provider.search(
                    query=parsed.query,  # type: ignore[attr-defined]
                    max_results=parsed.max_results,  # type: ignore[attr-defined]
                    timeout_seconds=self._default_timeout_seconds,
                ).model_dump(),
                is_live_data=True,
            )
        )

        # 2. HTTP GET (READ, idempotent, SSRF + allowlist protected)
        http_note = (
            None
            if self._http_client.is_configured
            else "Set AGENTFLOW_HTTP_TOOL_ALLOWED_HOSTS with approved hostnames before calling."
        )
        self.register_tool(
            RegisteredExternalTool(
                definition=ExternalToolDefinition(
                    tool_id="http_api_get",
                    name="Controlled HTTP GET",
                    description=(
                        "Perform an SSRF-protected, allowlist-restricted HTTP GET call "
                        "with response size capping and credential header redaction."
                    ),
                    category="http_api",
                    permission_level="READ",
                    requires_approval=False,
                    is_idempotent=True,
                    timeout_seconds=self._default_timeout_seconds,
                    retry_policy=RetryPolicy(
                        retryable=True,
                        max_attempts=3,
                        base_delay_seconds=0.3,
                        max_delay_seconds=2.0,
                    ),
                    enabled=True,
                    configured=self._http_client.is_configured,
                    configuration_note=http_note,
                    source="builtin",
                    input_schema=HttpApiGetArgs.model_json_schema(),
                    output_schema=HttpApiOutput.model_json_schema(),
                ),
                input_model=HttpApiGetArgs,
                output_model=HttpApiOutput,
                handler=lambda parsed: self._http_client.execute_request(
                    method="GET",
                    url=parsed.url,  # type: ignore[attr-defined]
                    headers=parsed.headers,  # type: ignore[attr-defined]
                    query_params=parsed.query_params,  # type: ignore[attr-defined]
                    timeout_seconds=self._default_timeout_seconds,
                ).model_dump(),
                is_live_data=True,
            )
        )

        # 3. HTTP POST (WRITE, non-idempotent -> requires human approval, NEVER retried blindly)
        self.register_tool(
            RegisteredExternalTool(
                definition=ExternalToolDefinition(
                    tool_id="http_api_post",
                    name="Controlled HTTP POST",
                    description=(
                        "Perform an SSRF-protected HTTP POST request to an allowlisted external API. "
                        "Requires explicit human approval before execution and is not retried automatically."
                    ),
                    category="http_api",
                    permission_level="WRITE",
                    requires_approval=True,
                    is_idempotent=False,
                    timeout_seconds=self._default_timeout_seconds,
                    retry_policy=RetryPolicy(retryable=False, max_attempts=1),
                    enabled=True,
                    configured=self._http_client.is_configured,
                    configuration_note=http_note,
                    source="builtin",
                    input_schema=HttpApiPostArgs.model_json_schema(),
                    output_schema=HttpApiOutput.model_json_schema(),
                ),
                input_model=HttpApiPostArgs,
                output_model=HttpApiOutput,
                handler=lambda parsed: self._http_client.execute_request(
                    method="POST",
                    url=parsed.url,  # type: ignore[attr-defined]
                    headers=parsed.headers,  # type: ignore[attr-defined]
                    query_params=parsed.query_params,  # type: ignore[attr-defined]
                    json_body=parsed.json_body,  # type: ignore[attr-defined]
                    timeout_seconds=self._default_timeout_seconds,
                ).model_dump(),
                is_live_data=True,
            )
        )

        # 4. Data processing: CSV analyze & Data filter
        self.register_tool(
            RegisteredExternalTool(
                definition=ExternalToolDefinition(
                    tool_id="csv_analyze",
                    name="CSV Reader & Column Analyzer",
                    description="Safely parse bounded CSV text or workspace .csv files and summarize numeric columns.",
                    category="data_processing",
                    permission_level="READ",
                    requires_approval=False,
                    is_idempotent=True,
                    timeout_seconds=5.0,
                    retry_policy=RetryPolicy(retryable=False, max_attempts=1),
                    enabled=True,
                    configured=True,
                    source="builtin",
                    input_schema=CsvAnalyzeArgs.model_json_schema(),
                    output_schema=CsvAnalyzeOutput.model_json_schema(),
                ),
                input_model=CsvAnalyzeArgs,
                output_model=CsvAnalyzeOutput,
                handler=lambda parsed: run_csv_analyze(
                    parsed,  # type: ignore[arg-type]
                    safe_registry=self._safe_registry,
                    max_file_bytes=self._max_file_bytes,
                ),
            )
        )

        self.register_tool(
            RegisteredExternalTool(
                definition=ExternalToolDefinition(
                    tool_id="data_filter",
                    name="Structured Data Filter & Sorter",
                    description="Filter, project, and sort structured JSON object lists deterministically.",
                    category="data_processing",
                    permission_level="READ",
                    requires_approval=False,
                    is_idempotent=True,
                    timeout_seconds=5.0,
                    retry_policy=RetryPolicy(retryable=False, max_attempts=1),
                    enabled=True,
                    configured=True,
                    source="builtin",
                    input_schema=DataFilterArgs.model_json_schema(),
                    output_schema=DataFilterOutput.model_json_schema(),
                ),
                input_model=DataFilterArgs,
                output_model=DataFilterOutput,
                handler=lambda parsed: run_data_filter(parsed),  # type: ignore[arg-type]
            )
        )

        # 5. Reuse Phase 6B SafeToolRegistry deterministic tools via unified descriptors
        phase6b_bindings: tuple[
            tuple[str, str, str, type[BaseModel], str], ...
        ] = (
            (
                "python_calculate",
                "Safe Math Calculator",
                "data_processing",
                CalculateArgs,
                "COMPUTE",
            ),
            (
                "json_process",
                "JSON Transform Utility",
                "data_processing",
                JsonProcessArgs,
                "TRANSFORM",
            ),
            (
                "workspace_read_file",
                "Workspace File Reader",
                "workspace_file",
                WorkspaceReadFileArgs,
                "READ",
            ),
            (
                "workspace_write_file",
                "Workspace File Writer",
                "workspace_file",
                WorkspaceWriteFileArgs,
                "WRITE",
            ),
        )
        for tool_name, display_name, category, arg_model, raw_perm in phase6b_bindings:
            meta = self._safe_registry.get_tool_metadata(tool_name)
            perm_level = _map_execution_perm_to_level(meta.permission)

            def _make_bridge(t_name: str, r_perm: str, req_app: bool) -> Callable[[BaseModel], dict[str, Any]]:
                def _call(parsed: BaseModel) -> dict[str, Any]:
                    try:
                        res = self._safe_registry.execute(
                            t_name,
                            parsed.model_dump(),
                            granted_permissions={r_perm},
                            human_approved=req_app,
                        )
                        return res.output
                    except ToolExecutionError as exc:
                        raise ExternalToolValidationError(str(exc)) from exc

                return _call

            self.register_tool(
                RegisteredExternalTool(
                    definition=ExternalToolDefinition(
                        tool_id=tool_name,
                        name=display_name,
                        description=meta.description,
                        category=category,  # type: ignore[arg-type]
                        permission_level=perm_level,
                        requires_approval=meta.requires_approval,
                        is_idempotent=(perm_level != "WRITE"),
                        timeout_seconds=5.0,
                        retry_policy=RetryPolicy(retryable=False, max_attempts=1),
                        enabled=True,
                        configured=True,
                        source="execution_registry",
                        input_schema=arg_model.model_json_schema(),
                        output_schema=GenericStructuredOutput.model_json_schema(),
                    ),
                    input_model=arg_model,
                    output_model=GenericStructuredOutput,
                    handler=_make_bridge(tool_name, raw_perm, meta.requires_approval),
                )
            )

    def list_tools(
        self,
        *,
        overrides: dict[str, bool] | None = None,
        category: str | None = None,
    ) -> list[ExternalToolDefinition]:
        """List registered tools with optional per-user enabled/disabled overrides applied."""
        items: list[ExternalToolDefinition] = []
        for entry in self._tools.values():
            if category and entry.definition.category != category:
                continue
            defn = entry.definition
            if overrides and defn.tool_id in overrides:
                defn = defn.model_copy(update={"enabled": overrides[defn.tool_id]})
            items.append(defn)
        return items

    def get_entry(
        self,
        tool_id: str,
        *,
        overrides: dict[str, bool] | None = None,
    ) -> RegisteredExternalTool:
        """Fetch registered tool + apply per-user enabled override or raise NotFound."""
        entry = self._tools.get(tool_id)
        if entry is None:
            raise ExternalToolNotFoundError(f"Tool '{tool_id}' is not registered.")
        if overrides and tool_id in overrides:
            updated_def = entry.definition.model_copy(update={"enabled": overrides[tool_id]})
            return RegisteredExternalTool(
                definition=updated_def,
                input_model=entry.input_model,
                output_model=entry.output_model,
                handler=entry.handler,
                is_live_data=entry.is_live_data,
            )
        return entry

    def validate_input(self, entry: RegisteredExternalTool, arguments: dict[str, Any]) -> BaseModel:
        """Validate tool input payload against its strict Pydantic schema."""
        try:
            return entry.input_model.model_validate(arguments)
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(p) for p in err.get('loc', ()))}: {err.get('msg')}"
                for err in exc.errors()
            )
            raise ExternalToolValidationError(
                f"Invalid arguments for tool '{entry.definition.tool_id}': {details}"
            ) from exc


__all__ = [
    "ExternalToolRegistry",
    "GenericStructuredOutput",
    "RegisteredExternalTool",
]
