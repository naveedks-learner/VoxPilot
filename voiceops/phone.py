"""Phone number normalisation to E.164."""
from __future__ import annotations

import phonenumbers


def normalize_phone(raw: str | None, default_region: str = "IN") -> str | None:
    """Return the number in E.164 form, or None if it is not a valid number."""
    if not raw or not raw.strip():
        return None
    try:
        num = phonenumbers.parse(raw.strip(), default_region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(num):
        return None
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)
