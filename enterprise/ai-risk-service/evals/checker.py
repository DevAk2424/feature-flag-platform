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


def numbers_in(text: str) -> list[float]:
    """All numeric values in `text`, as floats (percent signs ignored)."""
    out = []
    for tok in _NUMBER_RE.findall(text or ""):
        try:
            out.append(float(tok.rstrip("%").replace(",", "")))
        except ValueError:
            continue
    return out


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 0.01 + 1e-6 * abs(b)


def check_grounded(explanation_text: str, prompt: str, action: str) -> list[str]:
    """Return a list of groundedness violations (empty list = grounded).

    Violations: a number in the explanation that does not appear (within
    tolerance) in the prompt, or the recommendation's action not named.
    """
    violations = []
    allowed = numbers_in(prompt)
    for value in numbers_in(explanation_text):
        if not any(_close(value, ref) for ref in allowed):
            violations.append(f"invented number: {value:g} (not in prompt)")
    words = [w for w in _ACTION_WORDS.get(action, (action.lower(),))]
    lowered = (explanation_text or "").lower()
    if not any(w in lowered for w in words):
        violations.append(f"action {action} not named in explanation")
    return violations
