"""Cost estimation foundation for Phase 12 Evaluation & Benchmarking."""

from dataclasses import dataclass

PRICING_TABLE_VERSION = "2026.12.v1"


@dataclass(frozen=True)
class ModelPricingSpec:
    """Reference per-1M-token USD schedule for explicit estimation only (never actual billing)."""

    provider: str
    model_prefix: str
    input_cost_per_1m_usd: float
    output_cost_per_1m_usd: float
    notes: str = ""


@dataclass(frozen=True)
class CostEstimateResult:
    """Transparent cost estimate preserving unknown pricing as None rather than guessing."""

    estimated_cost_usd: float | None
    pricing_version: str | None
    provider: str | None
    model_name: str | None
    is_estimated: bool
    status_note: str


_REFERENCE_PRICING_TABLE: tuple[ModelPricingSpec, ...] = (
    ModelPricingSpec(
        provider="openai",
        model_prefix="gpt-4o-mini",
        input_cost_per_1m_usd=0.15,
        output_cost_per_1m_usd=0.60,
        notes="Reference public OpenAI pricing snapshot.",
    ),
    ModelPricingSpec(
        provider="openai_compatible",
        model_prefix="gpt-4o-mini",
        input_cost_per_1m_usd=0.15,
        output_cost_per_1m_usd=0.60,
        notes="Reference OpenAI-compatible gpt-4o-mini schedule.",
    ),
    ModelPricingSpec(
        provider="openai",
        model_prefix="gpt-4o",
        input_cost_per_1m_usd=2.50,
        output_cost_per_1m_usd=10.00,
        notes="Reference public OpenAI pricing snapshot.",
    ),
    ModelPricingSpec(
        provider="openai_compatible",
        model_prefix="gpt-4o",
        input_cost_per_1m_usd=2.50,
        output_cost_per_1m_usd=10.00,
        notes="Reference OpenAI-compatible gpt-4o schedule.",
    ),
    ModelPricingSpec(
        provider="openai",
        model_prefix="gpt-4.1-mini",
        input_cost_per_1m_usd=0.40,
        output_cost_per_1m_usd=1.60,
        notes="Reference public OpenAI pricing snapshot.",
    ),
    ModelPricingSpec(
        provider="openai",
        model_prefix="gpt-4.1",
        input_cost_per_1m_usd=2.00,
        output_cost_per_1m_usd=8.00,
        notes="Reference public OpenAI pricing snapshot.",
    ),
)


def lookup_model_pricing(
    provider: str | None,
    model_name: str | None,
    *,
    pricing_table: tuple[ModelPricingSpec, ...] = _REFERENCE_PRICING_TABLE,
) -> ModelPricingSpec | None:
    """Resolve an explicit pricing entry for `(provider, model_name)` or return None."""
    norm_provider = (provider or "").strip().lower()
    norm_model = (model_name or "").strip().lower()
    if not norm_provider or not norm_model:
        return None

    # Prefer exact/longest prefix matches within the exact provider.
    candidates = [
        spec
        for spec in pricing_table
        if spec.provider.lower() == norm_provider and norm_model.startswith(spec.model_prefix.lower())
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda s: len(s.model_prefix), reverse=True)
    return candidates[0]


def estimate_llm_cost(
    *,
    provider: str | None,
    model_name: str | None,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    usage_source: str | None = None,
    pricing_table: tuple[ModelPricingSpec, ...] = _REFERENCE_PRICING_TABLE,
    pricing_version: str = PRICING_TABLE_VERSION,
) -> CostEstimateResult:
    """Estimate non-billing LLM cost strictly when pricing and token counts are known."""
    norm_provider = (provider or "").strip().lower()
    norm_source = (usage_source or "").strip().upper()

    if norm_provider in {"deterministic_fallback", "fallback", "offline", "none"} or norm_source == "FALLBACK_ZERO":
        return CostEstimateResult(
            estimated_cost_usd=0.0,
            pricing_version=pricing_version,
            provider=provider,
            model_name=model_name,
            is_estimated=True,
            status_note="Zero external LLM cost (offline deterministic fallback).",
        )

    if prompt_tokens is None or completion_tokens is None or prompt_tokens < 0 or completion_tokens < 0:
        return CostEstimateResult(
            estimated_cost_usd=None,
            pricing_version=None,
            provider=provider,
            model_name=model_name,
            is_estimated=False,
            status_note="Cost unavailable: provider token usage counts were not returned.",
        )

    spec = lookup_model_pricing(provider, model_name, pricing_table=pricing_table)
    if spec is None:
        return CostEstimateResult(
            estimated_cost_usd=None,
            pricing_version=None,
            provider=provider,
            model_name=model_name,
            is_estimated=False,
            status_note="Cost unavailable: no reference pricing schedule configured for provider/model.",
        )

    estimated = (
        (prompt_tokens * spec.input_cost_per_1m_usd)
        + (completion_tokens * spec.output_cost_per_1m_usd)
    ) / 1_000_000.0
    return CostEstimateResult(
        estimated_cost_usd=round(max(0.0, estimated), 8),
        pricing_version=pricing_version,
        provider=provider,
        model_name=model_name,
        is_estimated=True,
        status_note="Estimated from reference per-token pricing table (not billing truth).",
    )


__all__ = [
    "CostEstimateResult",
    "ModelPricingSpec",
    "PRICING_TABLE_VERSION",
    "estimate_llm_cost",
    "lookup_model_pricing",
]
