# AgentFlow — Phase 5 Implementation Report

## Overview

Phase 5 introduces the **Intelligent Planner Agent**, turning natural-language objectives into validated, dependency-ordered execution plans with human-in-the-loop review before materializing real `Project` and `Task` records.

## Modular Planner Architecture (`ai_engine/planner/`)

- `goal_analyzer.py`: Extracts main objective, project domain, functional/technical requirements, constraints, missing information, and assumptions.
- `task_decomposer.py`: Decomposes analyzed goals into milestones (`M1..M4`), tasks (`T1..Tn`), subtasks, and HITL flags bounded by `max_tasks`.
- `priority_engine.py`: Assigns `LOW`, `MEDIUM`, `HIGH`, or `URGENT` based on blocking dependencies and security/payment criticality.
- `effort_estimator.py`: Computes approximate per-task and total effort hours with explicit approximation disclaimers.
- `dependency_analyzer.py`: Validates directed acyclic graph (DAG) integrity, detects missing/self/circular dependencies, and computes topological execution order.
- `plan_validator.py`: Rejects or repairs empty plans, missing titles, invalid priorities, non-positive effort, invalid/circular dependencies, topological violations, and oversized plans.
- `llm_provider.py`: Provider-independent abstraction (`OpenAICompatibleLLMProvider` + `NullLLMProvider`) handling timeouts, HTTP `429` rate limits, and malformed JSON.
- `planner_agent.py`: Coordinates LLM invocation, strict validation, and transparent deterministic fallback (`is_fallback=true`, `generation_provider="deterministic_fallback"`).

## Database Migration & Persistence

- **Migration `0004_phase5_planner_tables`** (`down_revision = "0003_phase4_auth_sessions"`):
  - Adds `planning_sessions`, `planning_milestones`, `planning_tasks`, and `planning_task_dependencies`.
  - Links approved plans to existing `projects` and `tasks` via `approved_project_id` and `approved_task_id`.

## Provider Configuration & Limitations

- Out-of-the-box local runs use `AGENTFLOW_LLM_PROVIDER="fallback"` (zero external/paid API required).
- Optional external/local OpenAI-compatible endpoints can be enabled via `AGENTFLOW_LLM_PROVIDER="openai_compatible"`, `AGENTFLOW_LLM_API_KEY`, `AGENTFLOW_LLM_BASE_URL`, `AGENTFLOW_LLM_MODEL`, and `AGENTFLOW_LLM_TIMEOUT_SECONDS`.
- **Current Limitations**: Task decomposition in deterministic mode uses rule/capability blueprints rather than semantic LLM synthesis; multi-agent execution and tool invocation remain deferred to later phases.
