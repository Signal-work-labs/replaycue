"""Literal outcome wording to review in existing transcript lines, not inferred outcomes."""
from __future__ import annotations

import math
import re
from typing import Any

MAX_PER_KIND = 40
# Narrow English cues by design. Never extract an assignee, deadline or decision
# from surrounding prose; even direct wording can be a quote, question or reversal.
_PATTERNS = {
    "decision": re.compile(
        r"\b(?:we (?:have )?(?:decided|agreed)(?:\s+to|\s+on)?|"
        r"we['’]ve (?:decided|agreed)(?:\s+to|\s+on)?|"
        r"(?:the|our) decision (?:is|was)|let['’]s go with|"
        r"we(?: are|['’]re) going with|(?:we|I) approve(?:d)?)\b", re.IGNORECASE
    ),
    "follow_up": re.compile(
        r"\b(?:(?:I|we)(?:\s+will|['’]ll|\s+am going to|\s+are going to)\s+"
        r"(?:send|share|prepare|draft|schedule|book|email|review|confirm|follow\s+up|get\s+back|"
        r"check|update|deliver|create|complete|arrange|contact|provide)\b|"
        r"let\s+me\s+(?:send|share|prepare|draft|schedule|email|check|confirm|follow\s+up|get\s+back)\b|"
        r"action\s+items?\b|next\s+steps?\b|follow[- ]up\b)", re.IGNORECASE
    ),
}


def review_cues(segments: list[dict[str, Any]]) -> dict[str, Any]:
    """One literal match per line and kind, in transcript order, bounded output.

    The actual transcript remains the evidence. No model calls, write side effects,
    speaker inference, action status or claimed completeness. Counts can exceed the
    returned bounded list; the original transcript search remains available.
    """
    counts = {kind: 0 for kind in _PATTERNS}
    cues: list[dict[str, Any]] = []
    for segment in segments:
        text = segment["text"]
        timestamp = segment["start_s"]
        if not text or not math.isfinite(timestamp) or timestamp < 0:
            continue
        for kind, pattern in _PATTERNS.items():
            match = pattern.search(text)
            if not match:
                continue
            counts[kind] += 1
            if counts[kind] <= MAX_PER_KIND:
                cues.append({"kind": kind, "segment_id": segment["id"],
                             "start_s": timestamp, "phrase": match.group(0)})
    return {"cues": cues, "counts": counts, "limit_per_kind": MAX_PER_KIND}
