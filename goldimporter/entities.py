# SPDX-License-Identifier: GPL-3.0-or-later
"""Entity keys on Blender objects."""

from __future__ import annotations

import math

# Blender's custom property names hold at most 63 bytes.
MAX_KEY_BYTES = 63


def set_entity_keys(obj, entity: dict[str, str]) -> list[str]:
    """Store an entity's keys as custom properties; returns the keys that could not be stored."""
    refused = []
    for key, value in entity.items():
        if not key or len(key.encode("utf-8")) > MAX_KEY_BYTES:
            refused.append(key)
            continue
        try:
            obj[key] = value
        except (KeyError, TypeError, ValueError):
            refused.append(key)
    return refused


def finite_int(text: str, default: int = 0) -> int:
    """An integer key value; anything unreadable (including nan and inf) gives the default."""
    try:
        value = float(text)
    except (TypeError, ValueError):
        return default
    return int(value) if math.isfinite(value) else default
