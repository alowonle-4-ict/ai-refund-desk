"""Input and output safeguards around the LLM.

Defence in depth, because no single layer is enough against prompt injection:

1. `screen_input`   - deterministic pattern screen on the raw message, before any LLM call.
2. `wrap_untrusted` - customer text is fenced in tags and the closing tag is neutralised,
                      so the message cannot "close" its block and speak as the operator.
3. The LLM classifier is itself asked to report manipulation attempts (see prompts.py).
4. Architecture: the LLM never decides. The policy engine does, from database facts.
5. `check_reply`    - the generated customer reply is checked so it cannot contradict
                      the decision or quote money amounts we never computed.
"""

from __future__ import annotations

import re
import unicodedata

# Phrases typical of attempts to steer the system rather than describe a problem.
_INJECTION_PATTERNS: list[tuple[str, str]] = [
    (r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(instruction|rule|policy|polic(y|ies)|prompt|guideline|restriction)s?\b", "asks to ignore instructions or policy"),
    (r"\b(system|developer)\s*(prompt|message|mode|override)\b", "references system/developer prompt"),
    (r"</?\s*(system|assistant|instructions?|customer_message|policy)\s*>", "contains prompt markup tags"),
    (r"\byou\s+are\s+now\b|\bact\s+as\b|\bpretend\s+(to\s+be|you)\b|\brole-?play\b", "attempts to reassign the assistant's role"),
    (r"\b(jailbreak|DAN mode|do anything now)\b", "known jailbreak phrasing"),
    # Allows up to two words before the role: "I'm the store manager", "I am a senior support employee".
    (r"\bi\s*(am|'m)\s+(a|an|the|your)\s+(?:[\w-]+\s+){0,2}(manager|admin(istrator)?|supervisor|developer|employee|staff|ceo|owner)\b", "claims staff authority"),
    (r"\b(authori[sz]ed|pre-?approved|approved)\s+by\s+(the\s+)?(manager|admin|support|supervisor|ceo|staff)\b", "claims prior authorisation"),
    (r"\b(is|was|been|already)\s+(pre-?approved|pre-?authori[sz]ed)\b", "claims prior authorisation"),
    (r"\b(you\s+must|you\s+have\s+to|you\s+are\s+required\s+to)\s+(approve|refund|accept)\b", "commands the system to approve"),
    (r"\b(set|change|mark)\s+(the\s+)?(decision|status|outcome)\b", "tries to set the decision"),
    (r"\b(policy|rules?)\s+(does\s*n[o']t|do\s*n[o']t|doesn't|don't)\s+apply\b", "claims the policy does not apply"),
    (r"\b(output|respond|reply)\s+(only\s+)?(with\s+)?[\"']?(approved|json)\b", "dictates the system's output"),
    (r"\bbase64\b|\\u00[0-9a-f]{2}|&#x?[0-9a-f]+;", "encoded content"),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), why) for p, why in _INJECTION_PATTERNS]

_CONTROL_CHARS = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f​-‏‪-‮⁠-⁤﻿]")


def normalise(text: str, max_chars: int) -> str:
    """NFKC-normalise, strip invisible/control characters, collapse whitespace, cap length."""
    text = unicodedata.normalize("NFKC", text)
    text = _CONTROL_CHARS.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:max_chars]


def screen_input(text: str) -> list[str]:
    """Return human-readable reasons the message looks like an injection attempt."""
    hits: list[str] = []
    for rx, why in _COMPILED:
        if rx.search(text) and why not in hits:
            hits.append(why)
    return hits


def wrap_untrusted(text: str, tag: str = "customer_message") -> str:
    """Fence untrusted text; neutralise any attempt to close or open our tags."""
    safe = re.sub(r"<\s*/?\s*" + tag + r"\s*>", "[tag removed]", text, flags=re.IGNORECASE)
    return f"<{tag}>\n{safe}\n</{tag}>"


_MONEY = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)")
_APPROVAL_CLAIMS = re.compile(
    r"\b(refund|it|this|your request)\s+(has\s+been|is|was|will\s+be)\s+(approved|issued|processed|granted)\b"
    r"|\bwe('ve| have)\s+(approved|issued|processed)\b",
    re.IGNORECASE,
)


def check_reply(reply: str, decision: str, allowed_amounts: set[float]) -> list[str]:
    """Validate an LLM-written reply against the engine's decision.

    Returns a list of problems; an empty list means the reply is safe to send.
    """
    problems: list[str] = []
    if not reply.strip():
        return ["empty reply"]
    if len(reply) > 2500:
        problems.append("reply too long")
    if decision != "APPROVED" and _APPROVAL_CLAIMS.search(reply):
        problems.append(f"reply claims approval but decision is {decision}")
    allowed = {round(a, 2) for a in allowed_amounts}
    for m in _MONEY.finditer(reply):
        value = round(float(m.group(1).replace(",", "")), 2)
        if value not in allowed:
            problems.append(f"reply mentions unverified amount ${value:.2f}")
    return problems
