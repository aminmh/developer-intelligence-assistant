"""Detect and redact secrets and credentials in user prompts before they leave the app.

Standard library only. The history secrets check (``code_quality/history_secrets.py``) runs an
external scanner binary over Git bundles, so its rules cannot be reused in-process; the patterns
below cover the same provider formats that matter in a chat question, plus a Shannon-entropy check
for unknown token formats.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

# Order matters: specific provider formats run before the generic ones, so a value is labelled by
# the most precise kind. Each pattern's group "secret" (or the whole match) is what gets replaced.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S)),
    ("aws_access_key", re.compile(r"\b(?P<secret>(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA|ANVA|AIPA)[A-Z0-9]{16})\b")),
    ("aws_secret_key", re.compile(r"(?i)aws[_\-\s.]*secret[_\-\s.]*(?:access[_\-\s.]*)?key\W{0,5}(?P<secret>[A-Za-z0-9/+=]{40})\b")),
    ("github_token", re.compile(r"\b(?P<secret>(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255}))\b")),
    ("gitlab_token", re.compile(r"\b(?P<secret>glpat-[A-Za-z0-9_\-]{20,})")),
    ("slack_token", re.compile(r"\b(?P<secret>xox[abposr]-[A-Za-z0-9-]{10,})")),
    ("stripe_key", re.compile(r"\b(?P<secret>(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,})\b")),
    ("google_api_key", re.compile(r"\b(?P<secret>AIza[0-9A-Za-z_\-]{35})")),
    ("anthropic_key", re.compile(r"\b(?P<secret>sk-ant-[A-Za-z0-9_\-]{20,})")),
    ("openai_key", re.compile(r"\b(?P<secret>sk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,})")),
    ("jwt", re.compile(r"\b(?P<secret>eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,})")),
    ("url_credentials", re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://[^\s:/@]+:(?P<secret>[^\s@/]{3,})@")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+(?P<secret>[A-Za-z0-9._~+/\-]{16,}=*)")),
    ("credential_assignment", re.compile(
        r"(?i)\b[\w.\-]*(?:password|passwd|pwd|secret|api[_\-]?key|access[_\-]?key|auth[_\-]?token|token|client[_\-]?secret)"
        r"[\w.\-]*[\"']?\s*(?:=|:|=>)\s*[\"']?(?P<secret>[^\s\"',;]{6,})")),
]

_REDACTED = re.compile(r"\[REDACTED:[a-z_]+\]")

# Without this, a model reads a marker as the literal value in the user's config and tells them to
# "replace the placeholder", when the user typed a real value that was removed before the request.
REDACTION_INSTRUCTION = (
    "\n\nREDACTED VALUES: A marker like [REDACTED:aws_access_key] in the user's message stands for a "
    "secret the user really typed, removed before the message reached you. It is not the literal "
    "value in their code or configuration, so never say the marker or a placeholder is the cause of "
    "a problem. Answer as if a real value of that kind were there, and never ask the user to send it."
)
_CANDIDATE = re.compile(r"[A-Za-z0-9_\-+=]{24,}")
_HEX = re.compile(r"[0-9a-fA-F]+")
_ENTROPY_THRESHOLD = 4.3


@dataclass
class Redaction:
    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def redacted(self) -> bool:
        return bool(self.counts)

    def summary(self) -> list[dict[str, int | str]]:
        return [{"kind": kind, "count": count} for kind, count in sorted(self.counts.items())]


_WORD = re.compile(r"[A-Za-z_.\-]+")


def _plausible_value(value: str) -> bool:
    """A literal credential, not a word, identifier, variable, call or validation rule."""
    if _WORD.fullmatch(value) or any(c in value for c in "($|{}<>[]"):
        return False
    return any(c.isdigit() or c in "!@#%^&*+/=~?" for c in value)


def _entropy(value: str) -> float:
    counts = Counter(value)
    total = len(value)
    return -sum(n / total * math.log2(n / total) for n in counts.values())


def _looks_random(token: str) -> bool:
    """A long mixed-case, digit-bearing token whose characters are close to uniformly random."""
    if _HEX.fullmatch(token):  # commit hashes, digests: not credentials we can tell apart
        return False
    if sum(c.isdigit() for c in token) < 2 or not any(c.isupper() for c in token) or not any(c.islower() for c in token):
        return False
    return _entropy(token) >= _ENTROPY_THRESHOLD


def redact(text: str) -> Redaction:
    """Replace each detected secret with ``[REDACTED:<kind>]``; idempotent."""
    if not isinstance(text, str) or not text:
        return Redaction(text if isinstance(text, str) else "")
    counts: Counter[str] = Counter()

    for kind, pattern in _PATTERNS:
        def replace(match: re.Match[str], kind: str = kind) -> str:
            secret = match.groupdict().get("secret")
            if secret is None:
                counts[kind] += 1
                return f"[REDACTED:{kind}]"
            if _REDACTED.fullmatch(secret) or secret.startswith("[REDACTED"):
                return match.group(0)
            if kind == "credential_assignment" and not _plausible_value(secret):
                return match.group(0)
            counts[kind] += 1
            start, end = match.span("secret")
            offset = match.start()
            whole = match.group(0)
            return whole[: start - offset] + f"[REDACTED:{kind}]" + whole[end - offset:]

        text = pattern.sub(replace, text)

    def high_entropy(match: re.Match[str]) -> str:
        token = match.group(0)
        if not _looks_random(token):
            return token
        counts["high_entropy_token"] += 1
        return "[REDACTED:high_entropy_token]"

    text = _CANDIDATE.sub(high_entropy, text)
    return Redaction(text, dict(counts))


_LABELS = {
    "private_key": "a private key",
    "aws_access_key": "an AWS access key",
    "aws_secret_key": "an AWS secret key",
    "github_token": "a GitHub token",
    "gitlab_token": "a GitLab token",
    "slack_token": "a Slack token",
    "stripe_key": "a Stripe key",
    "google_api_key": "a Google API key",
    "anthropic_key": "an Anthropic API key",
    "openai_key": "an OpenAI-style API key",
    "jwt": "a JSON Web Token",
    "url_credentials": "a password in a URL",
    "bearer_token": "a bearer token",
    "credential_assignment": "a password or key value",
    "high_entropy_token": "a random-looking token",
}


def notice(redaction: Redaction) -> str | None:
    """A plain-language message for the user, or None when nothing was redacted."""
    if not redaction.redacted:
        return None
    kinds = ", ".join(_LABELS.get(kind, kind) for kind in sorted(redaction.counts))
    return (f"Your question contained what looks like {kinds}. It was replaced with [REDACTED] "
            "before anything was sent to the model. Rotate the credential if it is real.")


class GuardrailError(RuntimeError):
    """The prompt could not be checked; it must not be sent."""


def redact_or_block(text: str) -> Redaction:
    """``redact`` that turns any scanner failure into ``GuardrailError`` (fail closed)."""
    try:
        return redact(text)
    except Exception as exc:  # noqa: BLE001 — never send an unchecked prompt
        raise GuardrailError("The question could not be checked for secrets, so it was not sent.") from exc
