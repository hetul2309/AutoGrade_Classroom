"""
backend/app/trustgrade/config.py
--------------------------------
The TrustGrade canary token. The grader-side defences are always on.
"""

import secrets

# In-memory session canary token (changes per server restart, never stored in DB or client)
_SESSION_CANARY: str = f"TG_CANARY_{secrets.token_hex(8).upper()}"


def get_canary_token() -> str:
    """Returns the active TrustGrade canary token."""
    return _SESSION_CANARY
