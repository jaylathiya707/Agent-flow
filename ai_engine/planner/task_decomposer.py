"""Task decomposition component turning GoalAnalysis into milestones, tasks, and subtasks."""

from dataclasses import dataclass

from ai_engine.planner.schemas import GoalAnalysis, PlannerMilestone, PlannerSubtask, PlannerTask


@dataclass(frozen=True)
class _TaskBlueprint:
    key: str
    title: str
    description: str
    milestone_key: str
    depends_on_keys: tuple[str, ...]
    requires_human_approval: bool
    subtasks: tuple[tuple[str, str, float], ...]


@dataclass(frozen=True)
class _CapabilitySpec:
    key: str
    keywords: tuple[str, ...]
    coarse: _TaskBlueprint
    granular: tuple[_TaskBlueprint, ...]


_CAPABILITY_SPECS: tuple[_CapabilitySpec, ...] = (
    _CapabilitySpec(
        key="auth",
        keywords=("auth", "login", "register", "user", "account", "rbac"),
        coarse=_TaskBlueprint(
            key="auth",
            title="Implement user authentication and role-based access control",
            description=(
                "Build registration, login, Argon2id password hashing, JWT session "
                "management, and role/ownership authorization guards."
            ),
            milestone_key="M2",
            depends_on_keys=("schema",),
            requires_human_approval=True,
            subtasks=(
                ("Create user credentials & session schema", "Add password hash and token session storage.", 3.0),
                ("Implement auth API & guards", "Build register, login, refresh, logout, and RBAC dependencies.", 4.0),
            ),
        ),
        granular=(
            _TaskBlueprint(
                key="auth_api",
                title="Implement authentication API, Argon2 hashing, and JWT sessions",
                description=(
                    "Build register, login, refresh-token rotation, logout, and "
                    "ownership authorization dependencies."
                ),
                milestone_key="M2",
                depends_on_keys=("schema",),
                requires_human_approval=True,
                subtasks=(
                    ("Implement Argon2id & JWT utilities", "Add password hashing and short-lived token signing.", 2.5),
                    ("Build auth routes & refresh rotation", "Implement /register, /login, /refresh, /logout, and /me.", 3.5),
                ),
            ),
            _TaskBlueprint(
                key="auth_ui",
                title="Build registration, login, and protected session UI",
                description=(
                    "Create registration and sign-in forms, validation feedback, "
                    "in-memory token handling, and protected route guards."
                ),
                milestone_key="M2",
                depends_on_keys=("auth_api",),
                requires_human_approval=False,
                subtasks=(
                    ("Build login & registration views", "Add form validation and API error handling.", 2.5),
                    ("Wire session restoration & logout", "Handle silent cookie refresh and session expiration.", 2.0),
                ),
            ),
        ),
    ),
    _CapabilitySpec(
        key="catalog",
        keywords=("product", "catalog", "inventory", "item", "listing"),
        coarse=_TaskBlueprint(
            key="catalog",
            title="Build product catalog and inventory management",
            description=(
                "Implement product CRUD APIs, category/search filtering, pricing, "
                "stock tracking, and catalog browsing views."
            ),
            milestone_key="M2",
            depends_on_keys=("schema",),
            requires_human_approval=False,
            subtasks=(
                ("Create product & category models/APIs", "Add validation, search, and pagination endpoints.", 4.0),
                ("Build catalog browsing UI", "Create responsive listing and product detail views.", 3.0),
            ),
        ),
        granular=(
            _TaskBlueprint(
                key="catalog_api",
                title="Implement product catalog CRUD, search, and inventory APIs",
                description=(
                    "Create product and category endpoints with search, filtering, "
                    "pagination, and stock-level validation."
                ),
                milestone_key="M2",
                depends_on_keys=("schema",),
                requires_human_approval=False,
                subtasks=(
                    ("Build product CRUD endpoints", "Add Pydantic validation and inventory checks.", 3.0),
                    ("Add search, filter & pagination", "Support category, price, and keyword queries.", 2.5),
                ),
            ),
            _TaskBlueprint(
                key="catalog_ui",
                title="Build product catalog storefront and detail views",
                description=(
                    "Implement responsive product grid, search/filter controls, and "
                    "product detail pages connected to backend APIs."
                ),
                milestone_key="M2",
                depends_on_keys=("catalog_api",),
                requires_human_approval=False,
                subtasks=(
                    ("Create product listing grid", "Render cards, stock badges, and pagination.", 2.5),
                    ("Add product detail & filter controls", "Wire search and category filters.", 2.0),
                ),
            ),
        ),
    ),
    _CapabilitySpec(
        key="cart",
        keywords=("cart", "basket", "order", "wishlist"),
        coarse=_TaskBlueprint(
            key="cart",
            title="Implement shopping cart and order workflow",
            description=(
                "Create persistent cart items, quantity updates, order creation, "
                "and stock-safe order state transitions."
            ),
            milestone_key="M3",
            depends_on_keys=("auth", "catalog"),
            requires_human_approval=False,
            subtasks=(
                ("Implement cart state & API endpoints", "Add add/update/remove cart item endpoints.", 3.5),
                ("Build order checkout summary flow", "Calculate totals and persist pending orders.", 3.0),
            ),
        ),
        granular=(
            _TaskBlueprint(
                key="cart_api",
                title="Implement persistent shopping cart and order state APIs",
                description=(
                    "Build cart item endpoints, server-side price/subtotal calculation, "
                    "and atomic stock reservation on order creation."
                ),
                milestone_key="M3",
                depends_on_keys=("auth_api", "catalog_api"),
                requires_human_approval=False,
                subtasks=(
                    ("Build cart item CRUD endpoints", "Support add, quantity update, and removal.", 3.0),
                    ("Implement order creation state machine", "Validate stock and persist order line items.", 3.0),
                ),
            ),
            _TaskBlueprint(
                key="cart_ui",
                title="Build shopping cart drawer and checkout summary UI",
                description=(
                    "Create interactive cart quantity controls, subtotal summary, and "
                    "checkout initiation flow."
                ),
                milestone_key="M3",
                depends_on_keys=("cart_api", "catalog_ui"),
                requires_human_approval=False,
                subtasks=(
                    ("Build cart items & quantity UI", "Display line items, prices, and empty states.", 2.5),
                    ("Connect checkout summary flow", "Submit order draft and handle stock errors.", 2.0),
                ),
            ),
        ),
    ),
    _CapabilitySpec(
        key="payment",
        keywords=("payment", "stripe", "razorpay", "checkout", "billing", "pay"),
        coarse=_TaskBlueprint(
            key="payment",
            title="Integrate payment gateway and webhook verification",
            description=(
                "Connect payment provider checkout sessions, verify signed webhooks, "
                "handle idempotent retries, and record transaction status."
            ),
            milestone_key="M3",
            depends_on_keys=("cart", "auth"),
            requires_human_approval=True,
            subtasks=(
                ("Implement checkout session creation", "Create server-side payment intent/session endpoint.", 3.5),
                ("Handle signed payment webhooks", "Verify webhook signatures and update order status idempotently.", 4.0),
            ),
        ),
        granular=(
            _TaskBlueprint(
                key="payment_api",
                title="Implement server-side payment intent and signed webhook handler",
                description=(
                    "Create checkout session endpoints, verify cryptographic webhook "
                    "signatures, and update order status idempotently."
                ),
                milestone_key="M3",
                depends_on_keys=("cart_api", "auth_api"),
                requires_human_approval=True,
                subtasks=(
                    ("Implement payment session endpoint", "Generate provider checkout session safely.", 3.0),
                    ("Verify webhooks & idempotency", "Prevent duplicate charges or replay updates.", 3.5),
                ),
            ),
            _TaskBlueprint(
                key="payment_ui",
                title="Build payment checkout status and order confirmation UI",
                description=(
                    "Integrate payment redirect/confirmation states, retry handling, "
                    "and order receipt display."
                ),
                milestone_key="M3",
                depends_on_keys=("payment_api", "cart_ui"),
                requires_human_approval=False,
                subtasks=(
                    ("Create checkout confirmation view", "Handle pending, succeeded, and failed states.", 2.0),
                    ("Add order receipt & history view", "Display verified payment status per order.", 2.0),
                ),
            ),
        ),
    ),
    _CapabilitySpec(
        key="admin",
        keywords=("admin", "dashboard", "analytics", "management", "moderation"),
        coarse=_TaskBlueprint(
            key="admin",
            title="Build admin dashboard and operational controls",
            description=(
                "Provide admin-only metrics, resource management views, status "
                "controls, and audit visibility."
            ),
            milestone_key="M3",
            depends_on_keys=("auth", "catalog"),
            requires_human_approval=True,
            subtasks=(
                ("Implement admin analytics endpoints", "Aggregate KPIs and operational summaries from DB.", 3.0),
                ("Build admin management console UI", "Create protected admin tables and status actions.", 4.0),
            ),
        ),
        granular=(
            _TaskBlueprint(
                key="admin_api",
                title="Implement role-protected admin analytics and management APIs",
                description=(
                    "Expose admin-only endpoints for revenue/order metrics, catalog "
                    "moderation, and operational status updates."
                ),
                milestone_key="M3",
                depends_on_keys=("auth_api", "catalog_api"),
                requires_human_approval=True,
                subtasks=(
                    ("Build aggregated KPI endpoints", "Query live order, user, and inventory counts.", 2.5),
                    ("Add admin moderation & role guards", "Enforce admin-only access on mutations.", 2.5),
                ),
            ),
            _TaskBlueprint(
                key="admin_ui",
                title="Build admin dashboard console and management tables",
                description=(
                    "Create admin analytics cards, order/product management tables, "
                    "and confirmation dialogs for sensitive actions."
                ),
                milestone_key="M3",
                depends_on_keys=("admin_api", "auth_ui"),
                requires_human_approval=False,
                subtasks=(
                    ("Create admin KPI overview cards", "Render live metrics and loading/error states.", 2.5),
                    ("Build resource management tables", "Support search, status updates, and confirmations.", 3.0),
                ),
            ),
        ),
    ),
)


class TaskDecomposer:
    """Decomposes analyzed project goals into milestones, tasks, and subtasks."""

    @staticmethod
    def _uncovered_requirements(
        analysis: GoalAnalysis,
        matched_specs: list[_CapabilitySpec],
    ) -> list[str]:
        """Return functional requirements not already covered by matched capabilities."""
        covered_keywords = {kw for spec in matched_specs for kw in spec.keywords}
        uncovered: list[str] = []
        for req in analysis.functional_requirements:
            req_lower = req.lower()
            if any(kw in req_lower for kw in covered_keywords):
                continue
            uncovered.append(req)
        return uncovered

    @staticmethod
    def _select_within_budget(
        blueprints: list[_TaskBlueprint],
        *,
        max_tasks: int,
    ) -> list[_TaskBlueprint]:
        """Select up to `max_tasks` blueprints preserving foundation and verification."""
        if len(blueprints) <= max_tasks:
            return blueprints
        if max_tasks <= 2:
            return blueprints[:max_tasks]

        # Preserve foundation (first 2), closing testing task if present, and core features.
        foundation = [bp for bp in blueprints if bp.key in ("architecture", "schema")]
        verification = [bp for bp in blueprints if bp.key in ("testing", "testing_backend")]
        middle = [
            bp
            for bp in blueprints
            if bp.key not in ("architecture", "schema", "testing", "testing_backend", "docs_release")
        ]

        selected: list[_TaskBlueprint] = []
        for bp in foundation:
            if len(selected) < max_tasks - (1 if verification and max_tasks >= 4 else 0):
                selected.append(bp)

        reserved_tail = 1 if verification and max_tasks >= 4 else 0
        for bp in middle:
            if len(selected) < max_tasks - reserved_tail:
                selected.append(bp)

        if reserved_tail and verification:
            selected.append(verification[0])

        return selected[:max_tasks]

    @staticmethod
    def _build_dependency_remap(
        expanded_specs: dict[str, _CapabilitySpec],
    ) -> dict[str, tuple[str, ...]]:
        """Map coarse capability keys to their expanded granular leaf/API keys."""
        remap: dict[str, tuple[str, ...]] = {}
        for key, spec in expanded_specs.items():
            if len(spec.granular) >= 2:
                remap[key] = (spec.granular[0].key,)
            else:
                remap[key] = tuple(g.key for g in spec.granular)
        return remap

    def decompose(
        self,
        analysis: GoalAnalysis,
        *,
        preferred_tech_stack: str | None = None,
        max_tasks: int = 12,
    ) -> tuple[list[PlannerMilestone], list[PlannerTask]]:
        """Generate structured milestones and tasks scaled to goal complexity and `max_tasks`."""
        stack_note = (
            f" Target stack: {preferred_tech_stack.strip()}."
            if preferred_tech_stack and preferred_tech_stack.strip()
            else ""
        )
        goal_lower = analysis.main_objective.lower()

        architecture_bp = _TaskBlueprint(
            key="architecture",
            title="Define system architecture and project scaffolding",
            description=(
                f"Establish repository layout, environment configuration, and "
                f"core service boundaries for {analysis.domain}.{stack_note}"
            ),
            milestone_key="M1",
            depends_on_keys=(),
            requires_human_approval=False,
            subtasks=(
                ("Configure environment & settings", "Set up typed env config and project skeleton.", 2.0),
                ("Define API contract boundaries", "Document core endpoints and validation schemas.", 2.0),
            ),
        )
        schema_bp = _TaskBlueprint(
            key="schema",
            title="Design relational database schema and initial migrations",
            description=(
                f"Model core domain entities, foreign keys, indexes, and versioned "
                f"migrations for {analysis.domain}."
            ),
            milestone_key="M1",
            depends_on_keys=("architecture",),
            requires_human_approval=True,
            subtasks=(
                ("Author ORM models & constraints", "Define normalized tables and relationships.", 3.0),
                ("Create and verify schema migrations", "Generate forward and rollback migrations.", 2.0),
            ),
        )

        matched_specs = [
            spec
            for spec in _CAPABILITY_SPECS
            if any(kw in goal_lower for kw in spec.keywords)
        ]
        uncovered_reqs = self._uncovered_requirements(analysis, matched_specs)

        # Build baseline coarse task list first based on actual goal complexity.
        coarse_features: list[_TaskBlueprint] = [spec.coarse for spec in matched_specs]
        for idx, req in enumerate(uncovered_reqs[:4], start=1):
            coarse_features.append(
                _TaskBlueprint(
                    key=f"feature_{idx}",
                    title=f"Implement {req[:120]}",
                    description=(
                        f"Design backend APIs, validation rules, and UI integration for: "
                        f"{req}.{stack_note}"
                    ),
                    milestone_key="M2" if idx <= 2 else "M3",
                    depends_on_keys=("schema",),
                    requires_human_approval=False,
                    subtasks=(
                        ("Backend endpoint & validation", f"Implement API route and service logic for {req}.", 3.0),
                        ("Frontend integration", f"Connect UI components and error states for {req}.", 3.0),
                    ),
                )
            )

        if not coarse_features:
            coarse_features.append(
                _TaskBlueprint(
                    key="core_workflow",
                    title=f"Implement core {analysis.domain} workflow",
                    description=(
                        f"Build the primary backend service, persistence layer, and UI "
                        f"workflow for: {analysis.main_objective}.{stack_note}"
                    ),
                    milestone_key="M2",
                    depends_on_keys=("schema",),
                    requires_human_approval=False,
                    subtasks=(
                        ("Implement core service & API", "Build validated backend routes and persistence.", 3.5),
                        ("Build primary frontend view", "Create responsive UI integrated with backend API.", 3.0),
                    ),
                )
            )

        base_count = 2 + len(coarse_features) + 2  # foundation(2) + features + testing + docs

        # Expand matched capabilities into granular tasks only when goal complexity & max_tasks warrant it.
        expanded_specs: dict[str, _CapabilitySpec] = {}
        projected_count = base_count
        if max_tasks > base_count:
            for spec in matched_specs:
                extra = len(spec.granular) - 1
                if extra > 0 and projected_count + extra <= max_tasks:
                    expanded_specs[spec.key] = spec
                    projected_count += extra

        dep_remap = self._build_dependency_remap(expanded_specs)

        blueprints: list[_TaskBlueprint] = [architecture_bp]

        # Add dedicated environment/health setup when budget allows and goal has multiple components.
        if max_tasks >= projected_count + 1 and len(matched_specs) >= 2:
            blueprints.append(
                _TaskBlueprint(
                    key="env_health",
                    title="Configure runtime settings, CORS, and service health telemetry",
                    description=(
                        "Set up environment-based configuration, credentialed CORS, and "
                        "API/database health-check endpoints."
                    ),
                    milestone_key="M1",
                    depends_on_keys=("architecture",),
                    requires_human_approval=False,
                    subtasks=(
                        ("Configure typed environment settings", "Add .env loading without hardcoded secrets.", 1.5),
                        ("Implement health-check endpoints", "Expose service and DB connectivity probes.", 1.5),
                    ),
                )
            )
            projected_count += 1

        blueprints.append(schema_bp)

        feature_keys_for_testing: list[str] = []
        for spec in matched_specs:
            if spec.key in expanded_specs:
                for gran in spec.granular:
                    remapped_deps: list[str] = []
                    for dep_key in gran.depends_on_keys:
                        if dep_key in dep_remap:
                            remapped_deps.extend(dep_remap[dep_key])
                        else:
                            remapped_deps.append(dep_key)
                    blueprints.append(
                        _TaskBlueprint(
                            key=gran.key,
                            title=gran.title,
                            description=gran.description,
                            milestone_key=gran.milestone_key,
                            depends_on_keys=tuple(dict.fromkeys(remapped_deps)),
                            requires_human_approval=gran.requires_human_approval,
                            subtasks=gran.subtasks,
                        )
                    )
                    feature_keys_for_testing.append(gran.key)
            else:
                remapped_deps = []
                for dep_key in spec.coarse.depends_on_keys:
                    if dep_key in dep_remap:
                        remapped_deps.extend(dep_remap[dep_key])
                    else:
                        remapped_deps.append(dep_key)
                blueprints.append(
                    _TaskBlueprint(
                        key=spec.coarse.key,
                        title=spec.coarse.title,
                        description=spec.coarse.description,
                        milestone_key=spec.coarse.milestone_key,
                        depends_on_keys=tuple(dict.fromkeys(remapped_deps)),
                        requires_human_approval=spec.coarse.requires_human_approval,
                        subtasks=spec.coarse.subtasks,
                    )
                )
                feature_keys_for_testing.append(spec.coarse.key)

        for feat_bp in coarse_features:
            if feat_bp.key not in {s.key for s in matched_specs}:
                blueprints.append(feat_bp)
                feature_keys_for_testing.append(feat_bp.key)

        # Add security hardening task for auth/payment/admin goals when budget permits.
        has_security_surface = any(
            k in {s.key for s in matched_specs} for k in ("auth", "payment", "admin")
        )
        if has_security_surface and max_tasks >= projected_count + 1:
            sec_deps = tuple(
                k
                for k in ("auth_api", "auth", "payment_api", "payment", "admin_api", "admin")
                if k in {bp.key for bp in blueprints}
            ) or ("schema",)
            blueprints.append(
                _TaskBlueprint(
                    key="security_hardening",
                    title="Perform security hardening, rate limiting, and ownership audit",
                    description=(
                        "Verify IDOR/BOLA ownership checks, input validation, rate limits, "
                        "and secret-free configuration across all endpoints."
                    ),
                    milestone_key="M4",
                    depends_on_keys=sec_deps,
                    requires_human_approval=True,
                    subtasks=(
                        ("Audit ownership & authorization guards", "Ensure strict per-user isolation.", 2.5),
                        ("Verify rate limits & secret hygiene", "Validate error handling and env safety.", 2.0),
                    ),
                )
            )
            feature_keys_for_testing.append("security_hardening")
            projected_count += 1

        # Split testing into backend + UI/E2E when complex goal has budget remaining.
        testing_deps = tuple(feature_keys_for_testing) or ("schema",)
        if max_tasks >= projected_count + 1 and len(feature_keys_for_testing) >= 4:
            blueprints.append(
                _TaskBlueprint(
                    key="testing_backend",
                    title="Write automated backend unit, API, and security tests",
                    description=(
                        "Verify business logic, database persistence, permission "
                        "boundaries, and edge cases using isolated test databases."
                    ),
                    milestone_key="M4",
                    depends_on_keys=testing_deps,
                    requires_human_approval=False,
                    subtasks=(
                        ("Write API & validation tests", "Cover CRUD, filters, and error responses.", 3.0),
                        ("Write security & isolation tests", "Verify auth tokens and cross-user isolation.", 2.5),
                    ),
                )
            )
            blueprints.append(
                _TaskBlueprint(
                    key="testing_e2e",
                    title="Verify frontend build and end-to-end integration flows",
                    description=(
                        "Run TypeScript type-checks, production Vite build, and "
                        "end-to-end frontend-to-backend integration verification."
                    ),
                    milestone_key="M4",
                    depends_on_keys=("testing_backend",),
                    requires_human_approval=False,
                    subtasks=(
                        ("Run TypeScript & Vite build checks", "Confirm zero type or bundle errors.", 1.5),
                        ("Verify end-to-end UI API flows", "Exercise core user journeys through proxy.", 2.0),
                    ),
                )
            )
            docs_deps: tuple[str, ...] = ("testing_e2e",)
            projected_count += 1
        else:
            blueprints.append(
                _TaskBlueprint(
                    key="testing",
                    title="Write automated unit, integration, and security tests",
                    description=(
                        "Verify business logic, permission boundaries, edge cases, and "
                        "end-to-end API behavior using isolated test databases."
                    ),
                    milestone_key="M4",
                    depends_on_keys=testing_deps,
                    requires_human_approval=False,
                    subtasks=(
                        ("Backend API & security tests", "Cover CRUD, validation, and failure paths.", 4.0),
                        ("UI build & integration checks", "Verify frontend type safety and production build.", 2.0),
                    ),
                )
            )
            docs_deps = ("testing",)

        # Add observability/monitoring task for multi-capability systems when budget permits.
        if max_tasks >= projected_count + 1 and len(matched_specs) >= 3:
            blueprints.append(
                _TaskBlueprint(
                    key="observability",
                    title="Add structured logging and operational error diagnostics",
                    description=(
                        "Configure sanitized structured logging, latency tracking, and "
                        "actionable error diagnostics without exposing secrets."
                    ),
                    milestone_key="M4",
                    depends_on_keys=docs_deps,
                    requires_human_approval=False,
                    subtasks=(
                        ("Configure structured request logging", "Log status, latency, and safe context.", 2.0),
                        ("Verify error boundary sanitization", "Ensure stack traces and secrets stay private.", 1.5),
                    ),
                )
            )
            docs_deps = ("observability",)
            projected_count += 1

        blueprints.append(
            _TaskBlueprint(
                key="docs_release",
                title="Finalize documentation and deployment readiness checks",
                description=(
                    "Document setup instructions, API contracts, environment variables, "
                    "and pre-release verification checklists."
                ),
                milestone_key="M4",
                depends_on_keys=docs_deps,
                requires_human_approval=True,
                subtasks=(
                    ("Update architecture & API docs", "Record finalized endpoints and env vars.", 2.0),
                    ("Run pre-release readiness audit", "Verify secrets hygiene and health checks.", 1.5),
                ),
            )
        )

        # Enforce max_tasks strictly without leaving dangling dependencies.
        selected = self._select_within_budget(blueprints, max_tasks=max_tasks)
        kept_keys = {bp.key for bp in selected}

        milestone_defs = {
            "M1": ("Foundation & Data Model", "Project scaffolding, architecture, and schema migrations.", 1),
            "M2": ("Core Platform Capabilities", "Primary functional modules and user workflows.", 2),
            "M3": ("Transactions, Controls & Integration", "Advanced workflows, payments, and operational dashboards.", 3),
            "M4": ("Quality Assurance & Release Readiness", "Automated verification, security review, and documentation.", 4),
        }

        used_milestones = {bp.milestone_key for bp in selected}
        milestones: list[PlannerMilestone] = []
        for seq, key in enumerate(
            [k for k in ("M1", "M2", "M3", "M4") if k in used_milestones],
            start=1,
        ):
            title, desc, _ = milestone_defs[key]
            milestones.append(
                PlannerMilestone(
                    milestone_key=key,
                    title=title,
                    description=desc,
                    sequence_order=seq,
                )
            )

        key_to_temp_id = {bp.key: f"T{idx}" for idx, bp in enumerate(selected, start=1)}
        tasks: list[PlannerTask] = []
        for idx, bp in enumerate(selected, start=1):
            valid_deps = [
                key_to_temp_id[dep_key]
                for dep_key in bp.depends_on_keys
                if dep_key in kept_keys and dep_key != bp.key
            ]
            subtasks = [
                PlannerSubtask(title=s_title, description=s_desc, estimated_hours=s_hours)
                for s_title, s_desc, s_hours in bp.subtasks
            ]
            total_sub_hours = round(sum(s.estimated_hours for s in subtasks), 1) or 4.0
            tasks.append(
                PlannerTask(
                    temp_id=key_to_temp_id[bp.key],
                    title=bp.title,
                    description=bp.description,
                    priority="MEDIUM",
                    estimated_hours=total_sub_hours,
                    milestone_key=bp.milestone_key,
                    dependencies=valid_deps,
                    execution_order=idx,
                    requires_human_approval=bp.requires_human_approval,
                    subtasks=subtasks,
                )
            )

        return milestones, tasks
