"""Tool schema + handler for the fanmemory plugin.

One tool, many actions — the model calls `fan_memory(action=...)`. Fewer tools
means a smaller schema and less chance the model picks the wrong one.
"""

from __future__ import annotations

import json
from typing import Any, Dict

from .store import FanStore

SCHEMA: Dict[str, Any] = {
    "name": "fan_memory",
    "description": (
        "Exact per-subscriber memory. Use this instead of trying to remember: "
        "money and assets must never be guessed. "
        "action='profile' returns everything known about a subscriber (tier, spend, "
        "open offers, unresolved promises, media already sent) — call it before "
        "replying to a subscriber. "
        "action='set' updates facts/tier/nickname. "
        "action='log_offer' records a PPV/tip offer you just sent. "
        "action='offer_status' marks an offer ignored/accepted/declined. "
        "action='log_purchase' records a real payment (unlock/tip/custom). "
        "action='mark_media_sent' records a media send and TELLS YOU if it is a "
        "duplicate — always call this before sending media. "
        "action='add_hook' records a promise you made ('send pic after shower'); "
        "action='resolve_hook' closes it. "
        "action='reset_session' wipes THIS thread's interaction memory (media sent) "
        "while keeping purchases, offers and promises. "
        "action='session_events' replays everything offered and bought in one "
        "session (for auto-research)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "profile", "set", "log_offer", "offer_status", "log_purchase",
                    "mark_media_sent", "add_hook", "resolve_hook", "reset_session",
                    "session_events",
                ],
                "description": "Which operation to perform.",
            },
            "sub_id": {"type": "string", "description": "Subscriber id (platform user id)."},
            "nickname": {"type": "string"},
            "tz": {"type": "string"},
            "tier": {"type": "string", "enum": ["whale", "tipper", "ppv", "freeloader", "unknown"]},
            "price_sensitivity": {"type": "number"},
            "notes": {"type": "string"},
            "facts": {"type": "object", "description": "JSON of durable personal facts."},
            "kinks": {"type": "object"},
            "offer_ref": {"type": "string", "description": "Your label/id for the offer."},
            "price": {"type": "number"},
            "offer_id": {"type": "integer"},
            "status": {"type": "string", "enum": ["pending", "ignored", "accepted", "declined"]},
            "item_id": {"type": "string"},
            "amount": {"type": "number"},
            "kind": {"type": "string", "enum": ["unlock", "tip", "custom"]},
            "media_id": {"type": "string"},
            "promise": {"type": "string"},
            "due_at": {"type": "string", "description": "ISO timestamp or free text."},
            "hook_id": {"type": "integer"},
            "session_id": {
                "type": "string",
                "description": "Chat session id to attach this event to. Usually left "
                "out — the plugin fills it from the current conversation.",
            },
        },
        "required": ["action", "sub_id"],
    },
}


def _store() -> FanStore:
    """Resolve a profile-scoped DB file via Hermes' plugin storage and open it."""
    from plugins.plugin_storage import plugin_db  # Hermes-provided, profile-scoped

    conn = plugin_db("fanmemory")  # WAL-mode sqlite3.Connection
    path = next(
        (row[2] for row in conn.execute("PRAGMA database_list").fetchall() if row[1] == "main"),
        None,
    )
    if not path:
        raise RuntimeError("could not resolve plugin db path")
    return FanStore(path)


def _ok(**kw) -> str:
    return json.dumps({"ok": True, **kw}, ensure_ascii=False, default=str)


def _err(msg: str) -> str:
    return json.dumps({"ok": False, "error": msg}, ensure_ascii=False)


def fan_memory(args: dict, **kwargs) -> str:
    try:
        action = (args.get("action") or "").strip()
        sub_id = (args.get("sub_id") or "").strip()
        if not action:
            return _err("action is required")
        # session_events can span subscribers; every other action needs a sub_id.
        if not sub_id and action != "session_events":
            return _err("sub_id is required")

        store = _store()
        # Session id: explicit arg wins, else the live conversation id from the
        # runtime. This is what makes offers/purchases replayable per session.
        session_id = (args.get("session_id")
                      or kwargs.get("conversation_id")
                      or kwargs.get("session_id"))

        if action == "profile":
            return _ok(profile=store.profile(sub_id))

        if action == "session_events":
            sid = args.get("session_id") or session_id
            if not sid:
                return _err("session_id is required (or pass it explicitly)")
            return _ok(events=store.session_events(sid, args.get("sub_id") or None))

        if action == "set":
            return _ok(subscriber=store.upsert_subscriber(
                sub_id,
                nickname=args.get("nickname"),
                tz=args.get("tz"),
                tier=args.get("tier"),
                price_sensitivity=args.get("price_sensitivity"),
                notes=args.get("notes"),
                facts=args.get("facts"),
                kinks=args.get("kinks"),
            ))

        if action == "log_offer":
            return _ok(offer=store.log_offer(sub_id, args["offer_ref"], args.get("price"),
                                             session_id=session_id))

        if action == "offer_status":
            ok = store.set_offer_status(int(args["offer_id"]), args["status"])
            return _ok(updated=ok) if ok else _err("offer_id not found")

        if action == "log_purchase":
            return _ok(purchase=store.log_purchase(
                sub_id, args["item_id"], float(args.get("amount") or 0),
                args.get("kind") or "unlock", session_id=session_id))

        if action == "mark_media_sent":
            res = store.mark_media_sent(sub_id, args["media_id"], session_id)
            res["note"] = ("DUPLICATE — this was already sent in this thread; pick another."
                           if res["duplicate"] else "recorded, safe to send")
            return _ok(**res)

        if action == "add_hook":
            return _ok(hook=store.add_hook(sub_id, args["promise"], args.get("due_at")))

        if action == "resolve_hook":
            ok = store.resolve_hook(int(args["hook_id"]))
            return _ok(resolved=ok) if ok else _err("hook_id not found")

        if action == "reset_session":
            return _ok(cleared=store.reset_session(sub_id))

        return _err(f"unknown action: {action}")

    except KeyError as e:
        return _err(f"missing required field: {e}")
    except Exception as e:  # never raise — always return JSON
        return _err(f"{type(e).__name__}: {e}")
