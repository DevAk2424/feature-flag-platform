"""Groundedness checker for explainer evals.

An LLM explanation is *grounded* when every number it states also appears
in the prompt the model was given (the recommendation's own numbers and
reasons) and when it names the recommendation's action. Any other number
is an invented metric — exactly what the explainer must never do.

Numbers are compared as floats with a small tolerance so formatting
differences ("8.0%" vs "8.00%", "0.90" vs "0.9") do not count as
hallucinations. The checker is deliberately strict about *values* and
lenient about *formatting*.
"""
from __future__ import annotations

import re

_NUMBER_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?%?")

_ACTION_WORDS = {
    "CONTINUE_ROLLOUT": ("continue", "continue_rollout"),
    "HOLD": ("hold",),
    "ROLLBACK": ("rollback", "roll back"),
}


def _numbers_annotated(text: str) -> list[tuple[float, bool]]:
    """Numeric values in `text` as (value, is_percent) pairs."""
    out = []
    for tok in _NUMBER_RE.findall(text or ""):
        try:
            out.append((float(tok.rstrip("%").replace(",", "")),
                        tok.endswith("%")))
        except ValueError:
            continue
    return out


def numbers_in(text: str) -> list[float]:
    """All numeric values in `text`, as floats (percent signs ignored)."""
    return [value for value, _ in _numbers_annotated(text)]


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 0.01 + 1e-6 * abs(b)


def check_grounded(explanation_text: str, prompt: str, action: str) -> list[str]:
    """Return a list of groundedness violations (empty list = grounded).

    Violations: a number in the explanation that does not appear (within
    tolerance) in the prompt, or the recommendation's action not named.
    """
    violations = []
    allowed = numbers_in(prompt)
    for value, is_percent in _numbers_annotated(explanation_text):
        if any(_close(value, ref) for ref in allowed):
            continue
        # "65%" is the same number as the prompt's "0.65": a percent in
        # the explanation may be written as the matching fraction.
        if is_percent and any(_close(value / 100.0, ref) for ref in allowed):
            continue
        violations.append(f"invented number: {value:g} (not in prompt)")
    words = [w for w in _ACTION_WORDS.get(action, (action.lower(),))]
    lowered = (explanation_text or "").lower()
    if not any(w in lowered for w in words):
        violations.append(f"action {action} not named in explanation")
    return violations
