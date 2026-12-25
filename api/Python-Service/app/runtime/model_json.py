"""Reads the JSON object out of a model's reply."""
from __future__ import annotations

import json
import re

MAX_MODEL_RESPONSE_CHARS = 80_000


class AnalysisError(ValueError):
    """A model analysis could not finish; the message is safe to show and says what to do."""


def _last_json_object(content: str) -> dict | None:
    """The last complete JSON object in a reply that mixes reasoning prose with JSON drafts.

    Some models think aloud in the answer and revise: the final object is the one they settled on.
    """
    decoder, found, index = json.JSONDecoder(), None, 0
    while True:
        index = content.find("{", index)
        if index < 0:
            return found
        try:
            value, end = decoder.raw_decode(content, index)
        except ValueError:
            index += 1
            continue
        if isinstance(value, dict):
            found = value
        index = end


def parse_model_json(content: str) -> dict:
    if not isinstance(content, str) or len(content) > MAX_MODEL_RESPONSE_CHARS:
        raise AnalysisError("The configured model returned an invalid response. Retry the analysis.")
    candidate = content.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.I)
    try:
        result = json.loads(candidate)
    except (TypeError, ValueError) as exc:
        result = _last_json_object(content)
        if result is None:
            raise AnalysisError("The configured model returned invalid structured data. Retry the analysis.") from exc
    if not isinstance(result, dict):
        raise AnalysisError("The configured model returned invalid structured data. Retry the analysis.")
    return result
