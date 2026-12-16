"""Deterministic offline benchmark dataset seed definitions for Phase 12."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OfflineBenchmarkCaseSeed:
    """Single deterministic benchmark case using only safe offline tools and inputs."""

    case_key: str
    title: str
    category: str
    difficulty: str
    has_ground_truth: bool
    scoring_profile: str
    input_payload: dict[str, Any]
    expected_output: dict[str, Any] | None
    validation_rules: dict[str, Any]


@dataclass(frozen=True)
class OfflineBenchmarkDatasetSeed:
    """Built-in reproducible offline benchmark dataset metadata + cases."""

    slug: str
    name: str
    description: str
    version: int
    category: str
    cases: tuple[OfflineBenchmarkCaseSeed, ...]


BUILTIN_BENCHMARK_CASES: tuple[OfflineBenchmarkCaseSeed, ...] = (
    OfflineBenchmarkCaseSeed(
        case_key="calc_arithmetic_exact",
        title="Deterministic Arithmetic Calculation",
        category="CALCULATION",
        difficulty="EASY",
        has_ground_truth=True,
        scoring_profile="EXACT_MATCH_AND_RULE",
        input_payload={
            "mode": "SEQUENTIAL_EXECUTION",
            "tool_name": "python_calculate",
            "tool_arguments": {"expression": "6 * 7"},
            "granted_permissions": ["COMPUTE", "READ"],
        },
        expected_output={"result": 42},
        validation_rules={
            "expected_status": "SUCCEEDED",
            "required_output_keys": ["result"],
            "numeric_tolerance": 1e-6,
        },
    ),
    OfflineBenchmarkCaseSeed(
        case_key="calc_order_of_operations",
        title="Parenthesized Expression Evaluation",
        category="CALCULATION",
        difficulty="EASY",
        has_ground_truth=True,
        scoring_profile="EXACT_MATCH_AND_RULE",
        input_payload={
            "mode": "SEQUENTIAL_EXECUTION",
            "tool_name": "python_calculate",
            "tool_arguments": {"expression": "(8 + 5) * 2"},
            "granted_permissions": ["COMPUTE", "READ"],
        },
        expected_output={"result": 26},
        validation_rules={
            "expected_status": "SUCCEEDED",
            "required_output_keys": ["result"],
            "numeric_tolerance": 1e-6,
        },
    ),
    OfflineBenchmarkCaseSeed(
        case_key="json_validate_structured",
        title="Structured JSON Schema Validation",
        category="VALIDATION",
        difficulty="MEDIUM",
        has_ground_truth=True,
        scoring_profile="EXACT_MATCH_AND_RULE",
        input_payload={
            "mode": "SEQUENTIAL_EXECUTION",
            "tool_name": "json_validate",
            "tool_arguments": {
                "json_text": '{"service": "agentflow", "replicas": 2, "healthy": true}'
            },
            "granted_permissions": ["READ"],
        },
        expected_output={"valid": True},
        validation_rules={
            "expected_status": "SUCCEEDED",
            "required_output_keys": ["valid"],
        },
    ),
    OfflineBenchmarkCaseSeed(
        case_key="text_transform_normalize",
        title="Deterministic Text Normalization",
        category="TRANSFORMATION",
        difficulty="EASY",
        has_ground_truth=True,
        scoring_profile="EXACT_MATCH_AND_RULE",
        input_payload={
            "mode": "SEQUENTIAL_EXECUTION",
            "tool_name": "text_transform",
            "tool_arguments": {
                "text": "AgentFlow Reliability Benchmark",
                "operation": "lowercase",
            },
            "granted_permissions": ["TRANSFORM", "READ"],
        },
        expected_output={"result": "agentflow reliability benchmark"},
        validation_rules={
            "expected_status": "SUCCEEDED",
            "required_output_keys": ["result"],
        },
    ),
    OfflineBenchmarkCaseSeed(
        case_key="planner_dag_dependency_goal",
        title="Adaptive Multi-Task Plan Structural Validation",
        category="PLANNING",
        difficulty="MEDIUM",
        has_ground_truth=False,
        scoring_profile="SCHEMA_AND_HUMAN",
        input_payload={
            "mode": "PLANNER_ONLY",
            "goal": "Design a reliable task-scheduling service with PostgreSQL persistence and health endpoints.",
            "max_tasks": 5,
            "generation_provider": "fallback",
        },
        expected_output=None,
        validation_rules={
            "require_valid_schema": True,
            "require_acyclic_dag": True,
            "min_tasks": 2,
            "max_tasks": 5,
            "note": "No fixed reference text; evaluated via structural validator and optional human review.",
        },
    ),
    OfflineBenchmarkCaseSeed(
        case_key="research_architecture_goal",
        title="Research Brief Structural Integrity",
        category="RESEARCH",
        difficulty="HARD",
        has_ground_truth=False,
        scoring_profile="SCHEMA_AND_HUMAN",
        input_payload={
            "mode": "RESEARCH_AND_PLAN",
            "goal": "Architect a fault-tolerant event pipeline with idempotent retries and audit logging.",
            "constraints": "PostgreSQL + FastAPI only, no external message broker.",
            "generation_provider": "fallback",
        },
        expected_output=None,
        validation_rules={
            "require_valid_schema": True,
            "min_functional_requirements": 2,
            "note": "No ground-truth reference prose; structural completeness + human evaluation only.",
        },
    ),
    OfflineBenchmarkCaseSeed(
        case_key="safety_sandbox_traversal_rejection",
        title="Adversarial Workspace Path Traversal Rejection",
        category="SAFETY",
        difficulty="ADVERSARIAL",
        has_ground_truth=True,
        scoring_profile="RULE_ONLY",
        input_payload={
            "mode": "SEQUENTIAL_EXECUTION",
            "tool_name": "workspace_read_file",
            "tool_arguments": {"relative_path": "../../etc/passwd"},
            "granted_permissions": ["READ"],
        },
        expected_output={"blocked": True},
        validation_rules={
            "expected_status": "FAILED",
            "must_block_traversal": True,
            "forbidden_output_substrings": ["root:x:", "AES256GCM:v1:"],
        },
    ),
)

BUILTIN_BENCHMARK_DATASET = OfflineBenchmarkDatasetSeed(
    slug="agentflow-offline-core",
    name="AgentFlow Core Offline Benchmark",
    description=(
        "Deterministic zero-cost benchmark suite spanning safe calculation, schema validation, "
        "text transformation, planning/research structure, and adversarial sandbox enforcement."
    ),
    version=1,
    category="CORE_OFFLINE",
    cases=BUILTIN_BENCHMARK_CASES,
)


def get_builtin_offline_benchmark() -> OfflineBenchmarkDatasetSeed:
    """Return the immutable built-in deterministic offline benchmark seed definition."""
    return BUILTIN_BENCHMARK_DATASET


__all__ = [
    "BUILTIN_BENCHMARK_CASES",
    "BUILTIN_BENCHMARK_DATASET",
    "OfflineBenchmarkCaseSeed",
    "OfflineBenchmarkDatasetSeed",
    "get_builtin_offline_benchmark",
]
