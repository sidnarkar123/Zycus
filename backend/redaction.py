import re
from typing import Tuple, List

# Patterns for credentials, passwords, OTPs, and API tokens
PASSWORD_PATTERNS = [
    # Explicit password assignments: e.g. "password was Summer@2026", "password: abc"
    re.compile(r'(?i)(?:password|passwd|pwd|pass)\s*(?:was|is|=|:|->|\s)\s*([^\s,.;]+)', re.UNICODE),
    # Employee credentials / temp passwords with mixed characters and symbols
    re.compile(r'(?i)\b(?:old|new|temp)?\s*password\s*(?:was|is|:)?\s*([A-Za-z0-9!@#$%^&*()_+=\-{}[\]:;\"\'<>,.?/~`]+)', re.UNICODE),
]

OTP_PATTERNS = [
    # 6-digit or 4-digit verification/OTP codes
    re.compile(r'(?i)\b(?:otp|code|pin|token|verification\s*code)\s*(?:is|was|=|:)?\s*(\d{4,8})\b'),
    re.compile(r'\b\d{6}\b'), # generic 6-digit number if context mentions auth/otp
]

TOKEN_PATTERNS = [
    re.compile(r'\b(gsk_[A-Za-z0-9_-]{20,})\b'),           # Groq API key pattern
    re.compile(r'\b(AIza[0-9A-Za-z-_]{35})\b'),            # Google API key pattern
    re.compile(r'\b(sk-[A-Za-z0-9_-]{20,})\b'),             # Generic API key pattern
    re.compile(r'\b(ghp_[A-Za-z0-9]{36})\b'),              # GitHub token
    re.compile(r'(?i)\b(bearer\s+[A-Za-z0-9._\-~+/]+=*)\b') # Bearer token
]

def redact_sensitive_data(text: str) -> Tuple[str, bool, List[str]]:
    """
    Deterministic secret redaction before any model call or log persistence.
    Returns: (redacted_text, was_redacted, list_of_redaction_types)
    """
    if not text:
        return text, False, []

    redacted = text
    redaction_types = []

    # 1. Redact specific passwords
    # Notice: Summer@2026 in "my old password was Summer@2026"
    for pattern in PASSWORD_PATTERNS:
        matches = list(pattern.finditer(redacted))
        for m in reversed(matches):
            val = m.group(1).strip()
            # Don't redact common English words if accidentally matched
            if val.lower() not in {"reset", "please", "the", "it", "my", "a", "an", "for"}:
                start, end = m.span(1)
                redacted = redacted[:start] + "[REDACTED_PASSWORD]" + redacted[end:]
                if "password" not in redaction_types:
                    redaction_types.append("password")

    # 2. Redact tokens & API keys
    for pattern in TOKEN_PATTERNS:
        matches = list(pattern.finditer(redacted))
        for m in reversed(matches):
            start, end = m.span(1)
            redacted = redacted[:start] + "[REDACTED_KEY]" + redacted[end:]
            if "api_key" not in redaction_types:
                redaction_types.append("api_key")

    # 3. Check for standalone OTP pattern if OTP mentioned
    if re.search(r'(?i)\b(otp|code|pin)\b', text):
        for pattern in OTP_PATTERNS:
            matches = list(pattern.finditer(redacted))
            for m in reversed(matches):
                if "[REDACTED" in m.group(0):
                    continue
                start, end = m.span(0)
                redacted = redacted[:start] + "[REDACTED_OTP]" + redacted[end:]
                if "otp" not in redaction_types:
                    redaction_types.append("otp")

    was_redacted = len(redaction_types) > 0 or ("[REDACTED" in redacted)
    return redacted, was_redacted, redaction_types
