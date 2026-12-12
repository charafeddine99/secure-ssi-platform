"""Rules for the name a person signs up with (holder sign-up, step 1).

The name is what the account shows; it is not checked against any register and proves nothing. So the rule
only keeps it usable and safe to display: 2-200 characters after trimming, not only spaces, and no control
characters or bidirectional overrides that could make it render as something else. Any script and any number
of words are accepted.
"""

import unicodedata

MINIMUM_LENGTH = 2
MAXIMUM_LENGTH = 200
# Bidirectional embeddings, overrides and isolates: they can make a name display as another one.
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def normalized_display_name(value: str) -> str:
    """The stored form: trimmed at both ends, inner spacing kept as typed."""
    return value.strip()


def display_name_problem(value: str) -> str | None:
    """Returns why a name is refused, or None if it is acceptable."""
    name = normalized_display_name(value)
    if len(name) < MINIMUM_LENGTH:
        return f"Enter your name ({MINIMUM_LENGTH} to {MAXIMUM_LENGTH} characters)."
    if len(name) > MAXIMUM_LENGTH:
        return f"Use at most {MAXIMUM_LENGTH} characters for your name."
    for character in name:
        if character in _BIDI_CONTROLS or unicodedata.category(character) == "Cc":
            return "Your name contains a character that cannot be used."
    return None
