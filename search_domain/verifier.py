"""Default evidence verifier and a deliberately small, auditable policy."""

from __future__ import annotations

from .models import GoalSpec, Observation, VerificationResult
import re


class EvidenceVerifier:
    """Match obligations against explicit facts, then apply a strength threshold."""

    def verify(self, goal: GoalSpec, observation: Observation) -> VerificationResult:
        facts = [item.strip().lower() for item in observation.facts]
        matched = []
        for item in goal.obligations:
            key = item.strip().lower()
            # Explicit adapter evidence takes precedence over heuristic text.
            if item in observation.obligation_evidence:
                if observation.obligation_evidence[item]:
                    matched.append(item)
                continue
            pattern = r"(?<![\w-])" + r"\s+".join(re.escape(part) for part in key.split()) + r"(?![\w-])"
            if any(re.search(pattern, fact) and not re.search(
                    r"(?:\bnot\b|\bfalse\b|\bunknown\b|\bcontradict(?:s|ion|ed)?\b)", fact,
                    re.IGNORECASE) for fact in facts):
                matched.append(item)
        coverage = len(matched) / max(1, len(goal.obligations))
        passed = bool(
            observation.success
            and observation.evidence_strength >= goal.evidence_threshold
            and coverage > 0.0
        )
        rationale = "threshold_met" if passed else "execution_evidence_or_obligation_match_failed"
        return VerificationResult(matched, coverage, passed, rationale)
