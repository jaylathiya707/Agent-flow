"""Restricted deterministic tool registry with strict path and permission checks."""

import ast
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ai_engine.execution.schemas import ToolDefinitionMetadata, ToolInvocationResult, ToolPermissionLiteral


class ToolExecutionError(RuntimeError):
    """Base exception for safe tool failures."""


class ToolNotFoundError(ToolExecutionError):
    """Raised when an unknown or disallowed tool name is requested."""


class ToolArgumentError(ToolExecutionError):
    """Raised when tool arguments fail strict schema or value validation."""


class ToolSecurityError(ToolExecutionError):
    """Raised when path traversal, workspace escape, or secret access is attempted."""


class ToolPermissionError(ToolExecutionError):
    """Raised when the execution lacks required permission for a tool."""


class ToolApprovalRequiredError(ToolExecutionError):
    """Raised when a tool requires explicit human approval before running."""


_SENSITIVE_NAME_TOKENS: tuple[str, ...] = (
    ".env",
    ".git",
    "id_rsa",
    "id_ed25519",
    ".pem",
    ".key",
    ".pfx",
    "credentials",
    "secret",
)

_DEFAULT_ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {".txt", ".md", ".json", ".csv", ".log", ".yaml", ".yml"}
)


# ---------------------------------------------------------------------------
# Strict Argument Schemas
# ---------------------------------------------------------------------------


class CalculateArgs(BaseModel):
    """Arguments for safe deterministic arithmetic evaluation."""

    model_config = ConfigDict(extra="forbid")

    expression: str = Field(..., min_length=1, max_length=256)
    precision: int = Field(default=6, ge=0, le=12)


class JsonProcessArgs(BaseModel):
    """Arguments for safe deterministic JSON/data processing."""

    model_config = ConfigDict(extra="forbid")

    operation: Literal["keys", "count", "pick", "filter_eq", "sort_by", "sum_field", "summarize"]
    data: dict[str, Any] | list[Any]
    fields: list[str] = Field(default_factory=list)
    field: str | None = None
    value: Any = None
    descending: bool = False


class WorkspaceReadFileArgs(BaseModel):
    """Arguments for reading a UTF-8 file inside the configured workspace."""

    model_config = ConfigDict(extra="forbid")

    relative_path: str = Field(..., min_length=1, max_length=260)


class WorkspaceWriteFileArgs(BaseModel):
    """Arguments for writing a UTF-8 file inside the configured workspace."""

    model_config = ConfigDict(extra="forbid")

    relative_path: str = Field(..., min_length=1, max_length=260)
    content: str = Field(..., max_length=200000)
    overwrite: bool = False


# ---------------------------------------------------------------------------
# Safe AST Arithmetic Evaluator (NO eval(), NO exec(), NO attribute access)
# ---------------------------------------------------------------------------

_SAFE_BIN_OPS: dict[type[ast.operator], Callable[[float | int, float | int], float | int]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a**b,
}

_SAFE_UNARY_OPS: dict[type[ast.unaryop], Callable[[float | int], float | int]] = {
    ast.UAdd: lambda a: +a,
    ast.USub: lambda a: -a,
}

_SAFE_FUNCTIONS: dict[str, Callable[..., float | int]] = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "sum": sum,
}


def _eval_ast_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ToolArgumentError("Only numeric literals are allowed in python_calculate.")
        return node.value
    if isinstance(node, ast.List):
        return [_eval_ast_node(elt) for elt in node.elts]
    if isinstance(node, ast.Tuple):
        return [_eval_ast_node(elt) for elt in node.elts]
    if isinstance(node, ast.UnaryOp):
        op_fn = _SAFE_UNARY_OPS.get(type(node.op))
        if op_fn is None:
            raise ToolArgumentError("Unsupported unary operator in python_calculate.")
        operand = _eval_ast_node(node.operand)
        if not isinstance(operand, (int, float)) or isinstance(operand, bool):
            raise ToolArgumentError("Unary operator requires numeric operand.")
        return op_fn(operand)
    if isinstance(node, ast.BinOp):
        op_fn = _SAFE_BIN_OPS.get(type(node.op))
        if op_fn is None:
            raise ToolArgumentError("Unsupported binary operator in python_calculate.")
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if (
            not isinstance(left, (int, float))
            or isinstance(left, bool)
            or not isinstance(right, (int, float))
            or isinstance(right, bool)
        ):
            raise ToolArgumentError("Binary operators require numeric operands.")
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ToolArgumentError("Exponent magnitude exceeds safe limit (100).")
        try:
            return op_fn(left, right)
        except ZeroDivisionError as exc:
            raise ToolArgumentError("Division by zero in calculation.") from exc
    if isinstance(node, ast.Call):
        if (
            not isinstance(node.func, ast.Name)
            or node.keywords
            or node.func.id not in _SAFE_FUNCTIONS
        ):
            raise ToolArgumentError(
                "Only pure numeric functions (abs, min, max, round, sum) are allowed."
            )
        args = [_eval_ast_node(arg) for arg in node.args]
        try:
            return _SAFE_FUNCTIONS[node.func.id](*args)
        except (TypeError, ValueError) as exc:
            raise ToolArgumentError(f"Invalid call to {node.func.id}: {exc}") from exc

    raise ToolArgumentError(
        f"Disallowed Python syntax '{type(node).__name__}' in python_calculate."
    )


@dataclass(frozen=True)
class _RegisteredTool:
    metadata: ToolDefinitionMetadata
    args_model: type[BaseModel]
    handler: Callable[[BaseModel], dict[str, Any]]


class SafeToolRegistry:
    """Allowlisted deterministic tool registry scoped to an explicit workspace directory."""

    def __init__(
        self,
        *,
        workspace_root: Path | str,
        max_file_bytes: int = 65536,
        allowed_extensions: frozenset[str] | None = None,
    ) -> None:
        self._workspace_root = Path(workspace_root).resolve()
        self._workspace_root.mkdir(parents=True, exist_ok=True)
        self._max_file_bytes = max(1, min(int(max_file_bytes), 262144))
        self._allowed_extensions = allowed_extensions or _DEFAULT_ALLOWED_EXTENSIONS
        self._tools: dict[str, _RegisteredTool] = {
            "python_calculate": _RegisteredTool(
                metadata=ToolDefinitionMetadata(
                    name="python_calculate",
                    description="Evaluate bounded numeric arithmetic safely via AST.",
                    permission="COMPUTE",
                    requires_approval=False,
                ),
                args_model=CalculateArgs,
                handler=self._run_python_calculate,
            ),
            "json_process": _RegisteredTool(
                metadata=ToolDefinitionMetadata(
                    name="json_process",
                    description="Perform deterministic structured transforms on JSON objects/arrays.",
                    permission="TRANSFORM",
                    requires_approval=False,
                ),
                args_model=JsonProcessArgs,
                handler=self._run_json_process,
            ),
            "workspace_read_file": _RegisteredTool(
                metadata=ToolDefinitionMetadata(
                    name="workspace_read_file",
                    description="Read a UTF-8 text/data file inside the allowlisted workspace.",
                    permission="READ",
                    requires_approval=False,
                ),
                args_model=WorkspaceReadFileArgs,
                handler=self._run_workspace_read,
            ),
            "workspace_write_file": _RegisteredTool(
                metadata=ToolDefinitionMetadata(
                    name="workspace_write_file",
                    description="Write a UTF-8 text/data file inside the allowlisted workspace (requires approval).",
                    permission="WRITE",
                    requires_approval=True,
                ),
                args_model=WorkspaceWriteFileArgs,
                handler=self._run_workspace_write,
            ),
        }

    @property
    def workspace_root(self) -> Path:
        return self._workspace_root

    def list_tools(self) -> list[ToolDefinitionMetadata]:
        """Return metadata for all safe registered tools."""
        return [tool.metadata for tool in self._tools.values()]

    def get_tool_metadata(self, tool_name: str) -> ToolDefinitionMetadata:
        """Fetch metadata for one registered tool or raise ToolNotFoundError."""
        tool = self._tools.get(tool_name)
        if tool is None:
            raise ToolNotFoundError(f"Tool '{tool_name}' is not registered.")
        return tool.metadata

    def _resolve_workspace_path(self, relative_path: str) -> Path:
        """Strictly resolve `relative_path` inside `workspace_root`, blocking traversal/secrets."""
        if "\x00" in relative_path:
            raise ToolSecurityError("Invalid null byte in workspace path.")

        cleaned = relative_path.strip().replace("\\", "/")
        if not cleaned or cleaned.startswith("/") or ":" in cleaned:
            raise ToolSecurityError(
                "Only relative paths inside the configured workspace are permitted."
            )

        rel_obj = Path(cleaned)
        if rel_obj.is_absolute() or ".." in rel_obj.parts:
            raise ToolSecurityError("Path traversal ('..') or absolute paths are forbidden.")

        lower_parts = [part.lower() for part in rel_obj.parts]
        if any(
            token in part
            for part in lower_parts
            for token in _SENSITIVE_NAME_TOKENS
        ):
            raise ToolSecurityError(
                "Access to sensitive or hidden configuration filenames is forbidden."
            )

        suffix = rel_obj.suffix.lower()
        if suffix not in self._allowed_extensions:
            raise ToolSecurityError(
                f"File extension '{suffix or '<none>'}' is not in the workspace allowlist."
            )

        candidate = (self._workspace_root / rel_obj).resolve(strict=False)
        try:
            candidate.relative_to(self._workspace_root)
        except ValueError as exc:
            raise ToolSecurityError(
                "Resolved path escapes the configured execution workspace."
            ) from exc

        # Reject symlink components inside existing parent hierarchy pointing outside workspace
        check_path = self._workspace_root
        for part in rel_obj.parts:
            check_path = check_path / part
            if check_path.exists() and check_path.is_symlink():
                raise ToolSecurityError("Symbolic links inside the workspace are forbidden.")

        return candidate

    def validate_invocation(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        granted_permissions: set[str],
        human_approved: bool,
    ) -> tuple[ToolDefinitionMetadata, BaseModel]:
        """Validate existence, permission, human-approval gate, and arguments."""
        tool = self._tools.get(tool_name)
        if tool is None:
            raise ToolNotFoundError(f"Tool '{tool_name}' is not registered.")

        meta = tool.metadata
        if meta.permission not in granted_permissions:
            raise ToolPermissionError(
                f"Permission '{meta.permission}' is required to invoke '{tool_name}'."
            )

        if meta.requires_approval and not human_approved:
            raise ToolApprovalRequiredError(
                f"Tool '{tool_name}' requires explicit human approval before execution."
            )

        try:
            parsed = tool.args_model.model_validate(arguments)
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(p) for p in err.get('loc', ()))}: {err.get('msg')}"
                for err in exc.errors()
            )
            raise ToolArgumentError(f"Invalid arguments for '{tool_name}': {details}") from exc

        if isinstance(parsed, (WorkspaceReadFileArgs, WorkspaceWriteFileArgs)):
            self._resolve_workspace_path(parsed.relative_path)

        return meta, parsed

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        granted_permissions: set[str],
        human_approved: bool,
    ) -> ToolInvocationResult:
        """Validate and run a registered deterministic tool cleanly."""
        started = time.perf_counter()
        meta = self.get_tool_metadata(tool_name)
        try:
            _, parsed_args = self.validate_invocation(
                tool_name,
                arguments,
                granted_permissions=granted_permissions,
                human_approved=human_approved,
            )
            output = self._tools[tool_name].handler(parsed_args)
            duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return ToolInvocationResult(
                tool_name=meta.name,
                permission=meta.permission,
                requires_approval=meta.requires_approval,
                human_approved=human_approved,
                success=True,
                arguments=arguments,
                output=output,
                error_message=None,
                duration_ms=duration_ms,
            )
        except ToolExecutionError:
            raise

    # -----------------------------------------------------------------------
    # Individual Tool Implementations
    # -----------------------------------------------------------------------

    def _run_python_calculate(self, parsed: BaseModel) -> dict[str, Any]:
        assert isinstance(parsed, CalculateArgs)
        try:
            tree = ast.parse(parsed.expression.strip(), mode="eval")
        except SyntaxError as exc:
            raise ToolArgumentError(f"Invalid mathematical expression: {exc.msg}") from exc
        raw_val = _eval_ast_node(tree)
        if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool):
            raise ToolArgumentError("Expression did not produce a numeric result.")
        value = round(float(raw_val), parsed.precision) if isinstance(raw_val, float) else raw_val
        return {
            "expression": parsed.expression.strip(),
            "result": value,
        }

    def _run_json_process(self, parsed: BaseModel) -> dict[str, Any]:
        assert isinstance(parsed, JsonProcessArgs)
        op = parsed.operation
        data = parsed.data

        if op == "keys":
            if not isinstance(data, dict):
                raise ToolArgumentError("Operation 'keys' requires a JSON object.")
            return {"keys": list(data.keys()), "count": len(data)}

        if op == "count":
            return {"count": len(data)}

        if op == "summarize":
            if isinstance(data, dict):
                return {"type": "object", "key_count": len(data), "keys": list(data.keys())[:25]}
            return {"type": "array", "item_count": len(data)}

        if op == "pick":
            if not parsed.fields:
                raise ToolArgumentError("Operation 'pick' requires non-empty 'fields'.")
            if isinstance(data, dict):
                return {"result": {k: data[k] for k in parsed.fields if k in data}}
            picked = [
                {k: row[k] for k in parsed.fields if k in row}
                for row in data
                if isinstance(row, dict)
            ]
            return {"result": picked, "count": len(picked)}

        if not isinstance(data, list) or not parsed.field:
            raise ToolArgumentError(
                f"Operation '{op}' requires a JSON list of objects and a 'field' name."
            )

        rows = [row for row in data if isinstance(row, dict)]
        if op == "filter_eq":
            matched = [row for row in rows if row.get(parsed.field) == parsed.value]
            return {"result": matched, "count": len(matched)}

        if op == "sort_by":
            try:
                sorted_rows = sorted(
                    rows,
                    key=lambda row: row.get(parsed.field, ""),
                    reverse=parsed.descending,
                )
            except TypeError as exc:
                raise ToolArgumentError(
                    f"Cannot sort field '{parsed.field}' due to incomparable values."
                ) from exc
            return {"result": sorted_rows, "count": len(sorted_rows)}

        if op == "sum_field":
            total = 0.0
            counted = 0
            for row in rows:
                val = row.get(parsed.field)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    total += float(val)
                    counted += 1
            return {"field": parsed.field, "sum": total, "matched_items": counted}

        raise ToolArgumentError(f"Unsupported json_process operation '{op}'.")

    def _run_workspace_read(self, parsed: BaseModel) -> dict[str, Any]:
        assert isinstance(parsed, WorkspaceReadFileArgs)
        target = self._resolve_workspace_path(parsed.relative_path)
        if not target.exists() or not target.is_file():
            raise ToolArgumentError(
                f"Workspace file '{parsed.relative_path}' does not exist."
            )
        size = target.stat().st_size
        if size > self._max_file_bytes:
            raise ToolSecurityError(
                f"File exceeds maximum allowed read size ({self._max_file_bytes} bytes)."
            )
        content = target.read_text(encoding="utf-8")
        return {
            "relative_path": parsed.relative_path.replace("\\", "/"),
            "bytes": len(content.encode("utf-8")),
            "content": content,
        }

    def _run_workspace_write(self, parsed: BaseModel) -> dict[str, Any]:
        assert isinstance(parsed, WorkspaceWriteFileArgs)
        encoded = parsed.content.encode("utf-8")
        if len(encoded) > self._max_file_bytes:
            raise ToolSecurityError(
                f"Content exceeds maximum allowed write size ({self._max_file_bytes} bytes)."
            )
        target = self._resolve_workspace_path(parsed.relative_path)
        if target.exists() and not parsed.overwrite:
            raise ToolArgumentError(
                f"File '{parsed.relative_path}' already exists and overwrite=False."
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(parsed.content, encoding="utf-8")
        return {
            "relative_path": parsed.relative_path.replace("\\", "/"),
            "bytes_written": len(encoded),
            "overwritten": parsed.overwrite,
        }
