"""Scrub secrets from text that may be stored or shown (vendor error messages, logs)."""

import re

from pydantic import SecretStr

REDACTED = "***"
_ACCOUNT_ID = re.compile(r"\borg_[A-Za-z0-9]+")  # e.g. Groq's organization id in a 429 message


def redact(text: str, *secrets: SecretStr | str | None) -> str:
    """`text` without the given secrets and without vendor account ids (records may be shared)."""
    text = _ACCOUNT_ID.sub("org_***", text)
    for secret in secrets:
        value = secret.get_secret_value() if isinstance(secret, SecretStr) else secret
        if value:
            text = text.replace(value, REDACTED)
    return text
