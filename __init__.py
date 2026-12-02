"""fanmemory — exact per-subscriber memory plugin.

Registers one tool (`fan_memory`) backed by a profile-scoped SQLite store.
Fuzzy user-modelling is Honcho's job; this plugin holds the facts that must
never be wrong: tier, purchases, offers, media-sent dedupe, promises.
"""

from __future__ import annotations

import logging

from . import tools

logger = logging.getLogger("fanmemory")

TOOLSET = "fanmemory"


def register(ctx):
    ctx.register_tool(
        name="fan_memory",
        toolset=TOOLSET,
        schema=tools.SCHEMA,
        handler=tools.fan_memory,
    )
    logger.debug("fanmemory: registered fan_memory tool")
