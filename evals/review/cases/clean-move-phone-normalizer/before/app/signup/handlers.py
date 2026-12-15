import re

from app.errors import BadRequest
from app.users import create_user

_NON_DIGITS = re.compile(r"[^\d+]")


def normalize_phone(raw, default_country="1"):
    """Return a phone number in +<country><number> form, or None if it is unusable."""
    if not raw:
        return None
    digits = _NON_DIGITS.sub("", raw.strip())
    if digits.startswith("+"):
        digits = "+" + digits[1:].replace("+", "")
    elif digits.startswith("00"):
        digits = "+" + digits[2:]
    else:
        digits = "+" + default_country + digits.lstrip("0")
    if not 8 <= len(digits) - 1 <= 15:
        return None
    return digits


def signup(db, form):
    phone = normalize_phone(form.get("phone"))
    if form.get("phone") and phone is None:
        raise BadRequest("phone number is not valid")
    return create_user(db, email=form["email"], phone=phone)
