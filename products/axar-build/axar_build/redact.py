"""Secret redaction for everything stored or shown by the control plane.

Owner rule: never store or forward secrets. Text that looks like a credential is
replaced before it touches the database, GitHub or any model adapter.
"""

from __future__ import annotations

import re

_PATTERNS = [
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),                 # GitHub tokens
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{16,}"),      # Anthropic / OpenAI style keys
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),                     # Google API keys
    re.compile(r"AKIA[0-9A-Z]{16}"),                            # AWS access key id
    re.compile(r"xox[abpr]-[A-Za-z0-9\-]{10,}"),                # Slack
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{16,}"),
    re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key)\s*[:=]\s*\S+"),
    re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^:\s/]+:[^@\s]+@"),  # DSN with password
]

MARK = "[REDACTED]"


def redact(text: str) -> tuple[str, int]:
    count = 0
    for p in _PATTERNS:
        text, n = p.subn(MARK, text)
        count += n
    return text, count
