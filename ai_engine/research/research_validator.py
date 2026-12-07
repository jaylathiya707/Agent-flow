"""Schema and domain integrity validator for Research Agent reports."""

from typing import Any

from pydantic import ValidationError

from ai_engine.research.schemas import (
    FALLBACK_KNOWLEDGE_NOTE,
    LLM_KNOWLEDGE_NOTE,
    DevelopmentApproach,
    ResearchReportData,
    ResearchValidationReport,
    RiskSeverityLiteral,
    TechnicalRisk,
    TechnologyRecommendation,
)

_ALLOWED_SEVERITIES: set[str] = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
_SEVERITY_ALIASES: dict[str, RiskSeverityLiteral] = {
    "LOW": "LOW",
    "MEDIUM": "MEDIUM",
    "MODERATE": "MEDIUM",
    "HIGH": "HIGH",
    "CRITICAL": "CRITICAL",
    "SEVERE": "CRITICAL",
}


class ResearchValidator:
    """Validates and optionally repairs candidate ResearchReportData outputs."""

    @staticmethod
    def _clean_list(values: Any) -> list[str]:
        if not isinstance(values, list):
            return []
        cleaned: list[str] = []
        for item in values:
            text = str(item).strip()
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned

    def _repair_payload(
        self,
        raw: dict[str, Any],
        *,
        is_fallback: bool,
    ) -> tuple[dict[str, Any], list[str], list[str]]:
        """Normalize raw LLM or candidate payloads while preserving honesty constraints."""
        data = dict(raw)
        repaired: list[str] = []
        warnings: list[str] = []

        objective = str(data.get("objective") or "").strip()
        domain = str(data.get("domain") or "Web Application").strip()[:120]
        if not data.get("report_title") or not str(data.get("report_title")).strip():
            base = objective[:80] if objective else "Project Research"
            data["report_title"] = f"Research Brief: {base}"[:200]
            repaired.append("Synthesized missing report_title from objective.")

        if not data.get("domain") or not str(data.get("domain")).strip():
            data["domain"] = domain
            repaired.append("Defaulted missing domain to 'Web Application'.")

        if not data.get("domain_context") or not str(data.get("domain_context")).strip():
            data["domain_context"] = (
                f"Architectural research context for the {domain} domain."
            )
            repaired.append("Added default domain_context summary.")

        for field in (
            "sub_domains",
            "functional_requirements",
            "technical_requirements",
            "non_functional_requirements",
            "implementation_challenges",
            "assumptions",
            "missing_information",
            "planner_hints",
        ):
            data[field] = self._clean_list(data.get(field, []))

        # Normalize technology recommendations
        raw_techs = data.get("technology_recommendations")
        norm_techs: list[dict[str, Any]] = []
        if isinstance(raw_techs, list):
            for idx, entry in enumerate(raw_techs):
                if not isinstance(entry, dict):
                    continue
                rec = str(entry.get("recommendation") or "").strip()
                if not rec:
                    continue
                cat = str(entry.get("category") or f"Technology {idx + 1}").strip()
                rat = str(
                    entry.get("rationale")
                    or "Selected to satisfy core system requirements cleanly."
                ).strip()
                norm_techs.append(
                    {
                        "category": cat[:100],
                        "recommendation": rec[:200],
                        "rationale": rat,
                        "tradeoffs": self._clean_list(entry.get("tradeoffs", [])),
                        "alternatives": self._clean_list(entry.get("alternatives", [])),
                    }
                )
        data["technology_recommendations"] = norm_techs

        # Normalize technical risks
        raw_risks = data.get("technical_risks")
        norm_risks: list[dict[str, Any]] = []
        if isinstance(raw_risks, list):
            for idx, entry in enumerate(raw_risks):
                if isinstance(entry, str) and entry.strip():
                    norm_risks.append(
                        {
                            "title": f"Technical Risk {idx + 1}",
                            "severity": "MEDIUM",
                            "impact": entry.strip(),
                            "mitigation": "Mitigate via staged validation and automated testing.",
                        }
                    )
                    repaired.append(f"Expanded string risk #{idx + 1} into structured TechnicalRisk.")
                    continue
                if not isinstance(entry, dict):
                    continue
                title = str(entry.get("title") or "").strip()
                if not title:
                    continue
                raw_sev = str(entry.get("severity") or "MEDIUM").strip().upper()
                sev = _SEVERITY_ALIASES.get(raw_sev)
                if sev is None:
                    sev = "MEDIUM"
                    repaired.append(f"Normalized unknown risk severity '{raw_sev}' to MEDIUM.")
                norm_risks.append(
                    {
                        "title": title[:200],
                        "severity": sev,
                        "impact": str(
                            entry.get("impact") or "Potential delivery or runtime disruption."
                        ).strip(),
                        "mitigation": str(
                            entry.get("mitigation")
                            or "Address early via modular boundaries and verification."
                        ).strip(),
                    }
                )
        data["technical_risks"] = norm_risks

        # Normalize development approach
        approach = data.get("development_approach")
        if not isinstance(approach, dict):
            data["development_approach"] = {
                "methodology": "Iterative Vertical-Slice Delivery",
                "architecture_pattern": "Modular API + Persistent Relational Backend",
                "recommended_phases": [
                    "Foundation & Schema",
                    "Core Services & API",
                    "UI Integration",
                    "Testing & Hardening",
                ],
                "verification_strategy": "Automated API/service tests and strict frontend typechecks.",
            }
            repaired.append("Populated missing development_approach structure.")
        else:
            norm_approach = dict(approach)
            if not str(norm_approach.get("methodology") or "").strip():
                norm_approach["methodology"] = "Iterative Vertical-Slice Delivery"
            if not str(norm_approach.get("architecture_pattern") or "").strip():
                norm_approach["architecture_pattern"] = "Modular Layered Architecture"
            if not str(norm_approach.get("verification_strategy") or "").strip():
                norm_approach["verification_strategy"] = (
                    "Automated backend integration tests and strict type checks."
                )
            norm_approach["recommended_phases"] = self._clean_list(
                norm_approach.get("recommended_phases", [])
            )
            data["development_approach"] = norm_approach

        # Enforce truthful provenance note (never claim external web search)
        expected_note = FALLBACK_KNOWLEDGE_NOTE if is_fallback else LLM_KNOWLEDGE_NOTE
        raw_note = str(data.get("knowledge_basis_note") or "").strip()
        if not raw_note or "http" in raw_note.lower() or "retrieved from" in raw_note.lower():
            data["knowledge_basis_note"] = expected_note
            if raw_note:
                repaired.append("Replaced unverified citation claim in knowledge_basis_note.")

        if not data["missing_information"]:
            warnings.append("No missing_information items flagged; verify scope assumptions.")

        return data, repaired, warnings

    def validate_report(
        self,
        raw_report: dict[str, Any] | ResearchReportData,
        *,
        repair: bool = True,
        is_fallback: bool = True,
    ) -> tuple[ResearchReportData | None, ResearchValidationReport]:
        """Validate a candidate research report against structure and completeness rules."""
        payload = (
            raw_report.model_dump()
            if isinstance(raw_report, ResearchReportData)
            else dict(raw_report)
        )
        repaired_issues: list[str] = []
        warnings: list[str] = []
        errors: list[str] = []

        if repair:
            payload, repaired_issues, warnings = self._repair_payload(
                payload,
                is_fallback=is_fallback,
            )

        try:
            report = ResearchReportData.model_validate(payload)
        except ValidationError as exc:
            for err in exc.errors():
                loc = ".".join(str(p) for p in err.get("loc", ()))
                errors.append(f"{loc}: {err.get('msg', 'invalid value')}")
            return None, ResearchValidationReport(
                is_valid=False,
                status="INVALID",
                errors=errors,
                warnings=warnings,
                repaired_issues=repaired_issues,
            )

        if not report.objective.strip():
            errors.append("Research report objective must not be empty.")
        if not report.executive_summary.strip():
            errors.append("Research report executive_summary must not be empty.")
        if not report.functional_requirements and not report.technical_requirements:
            errors.append(
                "Research report must contain at least one functional or technical requirement."
            )
        if not report.technology_recommendations:
            errors.append(
                "Research report must include at least one technology recommendation."
            )
        for idx, risk in enumerate(report.technical_risks):
            if risk.severity not in _ALLOWED_SEVERITIES:
                errors.append(f"Risk #{idx + 1} has invalid severity '{risk.severity}'.")

        # Validate nested objects adhere strictly
        for tech in report.technology_recommendations:
            if not isinstance(tech, TechnologyRecommendation) or not tech.recommendation.strip():
                errors.append("Technology recommendation entry cannot be empty.")
        for risk in report.technical_risks:
            if not isinstance(risk, TechnicalRisk) or not risk.title.strip():
                errors.append("Technical risk entry must include a title.")
        if not isinstance(report.development_approach, DevelopmentApproach):
            errors.append("Invalid development_approach object.")

        if errors:
            return None, ResearchValidationReport(
                is_valid=False,
                status="INVALID",
                errors=errors,
                warnings=warnings,
                repaired_issues=repaired_issues,
            )

        status = "REPAIRED" if repaired_issues else "VALID"
        return report, ResearchValidationReport(
            is_valid=True,
            status=status,
            errors=[],
            warnings=warnings,
            repaired_issues=repaired_issues,
        )
