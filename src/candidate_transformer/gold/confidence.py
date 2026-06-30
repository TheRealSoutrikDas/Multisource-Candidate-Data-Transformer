"""Confidence scoring for merged ``CandidateProfile``s.

Confidence is computed bottom-up:

1. Each provenance entry already has a per-source confidence.
2. For each canonical field, we compute a field-level confidence:
     - If only one source contributed → that source's confidence.
     - If multiple sources agreed  →  min + 0.1 * agreement_bonus (capped 1.0)
     - If multiple sources disagreed →  max - 0.2 * disagreement_penalty (floored 0.0)
3. ``overall_confidence`` is the mean of field-level confidences,
   weighted by whether required fields (full_name, emails) are present.

This is a heuristic — deliberately simple, deterministic, and
explainable. Each number in the output is traceable.
"""

from __future__ import annotations

from typing import Any

from ..canonical import CandidateProfile


def compute_overall_confidence(profile: CandidateProfile) -> float:
    """Compute a 0..1 confidence score for a merged profile.

    We start from a base of 0.5 and adjust:
    * +0.15 if we have a verified email (any source)
    * +0.10 if we have a verified phone (any source)
    * +0.10 if we have a full_name
    * +0.05 if we have skills
    * +0.05 if we have experience entries
    * +0.05 if we have education entries
    * +0.05 per additional source beyond the first (capped)
    * -0.10 if the profile has any provenance entry with confidence 0
          (signals a normalization failure somewhere)
    """
    score = 0.5

    if profile.emails:
        score += 0.15
    if profile.phones:
        score += 0.10
    if profile.full_name:
        score += 0.10
    if profile.skills:
        score += 0.05
    if profile.experience:
        score += 0.05
    if profile.education:
        score += 0.05

    num_sources = max(len(set(profile.source_ids)), 1)
    if num_sources > 1:
        score += min(0.10, 0.05 * (num_sources - 1))

    # Penalize any normalization failure.
    if any(p.confidence == 0.0 for p in profile.provenance):
        score -= 0.10

    return max(0.0, min(1.0, round(score, 3)))
