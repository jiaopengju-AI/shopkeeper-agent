"""Normalize only a single whole-response SQL code fence before validation."""

import re


def unwrap_sql(text: str) -> str:
    match = re.fullmatch(
        r"\s*```(?:sql|mysql)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```\s*",
        text, flags=re.IGNORECASE | re.DOTALL,
    )
    if match and "```" not in match[1]:
        return match[1].strip()
    return text
