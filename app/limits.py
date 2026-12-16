"""How much may be stored. Demo chats and real accounts have separate limits, so neither can use up the other's."""
from flask import current_app

from . import queries


def storageError(user, size):
    """Why this user cannot store another `size` bytes, or None."""
    config = current_app.config
    if not user.demoID:
        mine, everyone = queries.getStoredBytes(user.id)
        if mine + size > config["USER_MAX_BYTES"]:
            return "Your storage is full."
        if everyone + size > config["MAX_TOTAL_BYTES"]:
            return "This server's storage is full, so it can't take new messages."
        return None
    messages, demoBytes, allBytes = queries.getDemoUsage(user.demoID)
    if messages >= config["DEMO_MAX_MESSAGES"] or demoBytes + size > config["DEMO_MAX_BYTES"]:
        return "This demo has reached its limit."
    if allBytes + size > config["DEMO_MAX_TOTAL_BYTES"]:
        return "The demo is busy. Try again in a few minutes."
    return None
