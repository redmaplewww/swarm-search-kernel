"""Default evidence verifier and a deliberately small, auditable policy."""

from __future__ import annotations

from .models import GoalSpec, Observation, VerificationResult


class EvidenceVerifier:
    """Match obligations against explicit facts, then apply a strength threshold."""

    def verify(self, goal: GoalSpec, observation: Observation) -> VerificationResult:
        facts = " ".join(observation.facts).lower()
        matched = [item for item in goal.obligations if item.lower() in facts]
        coverage = len(matched) / max(1, len(goal.obligations))
        passed = bool(observation.success and observation.evidence_strength >= goal.evidence_threshold)
        rationale = "threshold_met" if passed else "execution_or_evidence_threshold_not_met"
        return VerificationResult(matched, coverage, passed, rationale)
