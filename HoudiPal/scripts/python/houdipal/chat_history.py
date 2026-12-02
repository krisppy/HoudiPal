"""Local JSON multi-chat history persistence for HoudiPal (Houdini 20.5 - 22.0+).

Zero external dependencies. Saves each conversation as an atomic JSON file under
`<Houdini Prefs>/houdipal_chats/<id>.json` (or `~/.houdipal_chats` fallback).
"""

import copy
from datetime import datetime
import json
import os
import re
import uuid


_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _now_iso():
    """Return local ISO-8601 timestamp string (seconds precision)."""
    return datetime.now().isoformat(timespec="seconds")


def _safe_chat_id(chat_id):
    """Sanitize a chat ID so it can never escape the chats directory."""
    cleaned = _SAFE_ID_RE.sub("", str(chat_id or "").strip())
    return cleaned


def get_chats_dir(chats_dir=None):
    """Resolve and ensure the local directory storing HoudiPal chat JSON files."""
    if chats_dir:
        os.makedirs(chats_dir, exist_ok=True)
        return chats_dir

    try:
        import hou  # type: ignore

        prefs_dir = hou.homeHoudiniDirectory()
        if prefs_dir:
            target = os.path.join(prefs_dir, "houdipal_chats")
            os.makedirs(target, exist_ok=True)
            return target
    except Exception:
        pass

    fallback = os.path.join(os.path.expanduser("~"), ".houdipal_chats")
    os.makedirs(fallback, exist_ok=True)
    return fallback


def new_chat(title="New Chat"):
    """Create a fresh in-memory chat dictionary with a unique timestamped ID."""
    now_dt = datetime.now()
    now_iso = now_dt.isoformat(timespec="seconds")
    chat_id = f"{now_dt.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    return {
        "id": chat_id,
        "title": str(title or "New Chat").strip() or "New Chat",
        "title_custom": False,
        "created_at": now_iso,
        "updated_at": now_iso,
        "messages": [],
    }


def derive_title(messages, fallback="New Chat", max_len=52):
    """Derive a concise single-line title from the first non-empty user message."""
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        if str(msg.get("role") or "").lower() != "user":
            continue
        raw = str(msg.get("content") or msg.get("text") or "").strip()
        if not raw:
            continue
        collapsed = " ".join(raw.split())
        if len(collapsed) > max_len:
            return collapsed[: max(1, max_len - 1)].rstrip() + "…"
        return collapsed
    return fallback


def format_timestamp_short(iso_str):
    """Format an ISO timestamp as 'Today HH:MM', 'Yesterday HH:MM', or 'Mon DD, HH:MM'."""
    raw = str(iso_str or "").strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw)
        today = datetime.now().date()
        delta_days = (today - dt.date()).days
        hm = dt.strftime("%H:%M")
        if delta_days == 0:
            return f"Today {hm}"
        if delta_days == 1:
            return f"Yesterday {hm}"
        return dt.strftime("%b %d, %H:%M")
    except Exception:
        return raw[:16].replace("T", " ")


def _normalize_message(msg):
    """Normalize a message entry into HoudiPal's persistent JSON schema."""
    if not isinstance(msg, dict):
        return None
    role = str(msg.get("role") or "assistant").lower()
    content = str(msg.get("content") if msg.get("content") is not None else (msg.get("text") or ""))
    return {
        "role": role,
        "content": content,
        "meta": str(msg.get("meta") or ""),
        "persona": str(msg.get("persona") or ""),
        "kind": str(msg.get("kind") or "message"),
        "timestamp": str(msg.get("timestamp") or ""),
    }


def _normalize_chat(raw):
    """Validate and normalize a loaded chat dictionary."""
    if not isinstance(raw, dict):
        return None
    chat_id = _safe_chat_id(raw.get("id"))
    if not chat_id:
        return None
    msgs = []
    raw_msgs = raw.get("messages")
    if isinstance(raw_msgs, list):
        for item in raw_msgs:
            norm = _normalize_message(item)
            if norm is not None:
                msgs.append(norm)
    title = str(raw.get("title") or "").strip()
    title_custom = bool(raw.get("title_custom", False))
    if not title:
        title = derive_title(msgs)
    return {
        "id": chat_id,
        "title": title,
        "title_custom": title_custom,
        "created_at": str(raw.get("created_at") or _now_iso()),
        "updated_at": str(raw.get("updated_at") or raw.get("created_at") or _now_iso()),
        "messages": msgs,
    }


def save_chat(chat, chats_dir=None):
    """Persist a chat dictionary atomically to `<chats_dir>/<id>.json`."""
    if not isinstance(chat, dict):
        raise ValueError("chat must be a dict")
    chat_id = _safe_chat_id(chat.get("id"))
    if not chat_id:
        fresh = new_chat(chat.get("title") or "New Chat")
        chat_id = fresh["id"]
        chat["id"] = chat_id

    target_dir = get_chats_dir(chats_dir)
    norm_msgs = []
    for item in chat.get("messages") or []:
        norm = _normalize_message(item)
        if norm is not None:
            norm_msgs.append(norm)

    title_custom = bool(chat.get("title_custom", False))
    title = str(chat.get("title") or "").strip()
    if not title_custom:
        title = derive_title(norm_msgs, fallback=title or "New Chat")
    elif not title:
        title = "New Chat"

    now_iso = _now_iso()
    created_at = str(chat.get("created_at") or now_iso)
    payload = {
        "id": chat_id,
        "title": title,
        "title_custom": title_custom,
        "created_at": created_at,
        "updated_at": now_iso,
        "messages": norm_msgs,
    }

    # Sync normalized fields back onto caller's dict
    chat["id"] = payload["id"]
    chat["title"] = payload["title"]
    chat["title_custom"] = payload["title_custom"]
    chat["created_at"] = payload["created_at"]
    chat["updated_at"] = payload["updated_at"]
    chat["messages"] = copy.deepcopy(norm_msgs)

    out_path = os.path.join(target_dir, f"{chat_id}.json")
    tmp_path = out_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    os.replace(tmp_path, out_path)
    return out_path


def load_chat(chat_id, chats_dir=None):
    """Load and normalize `<chats_dir>/<chat_id>.json`, or return None."""
    safe_id = _safe_chat_id(chat_id)
    if not safe_id:
        return None
    target_dir = get_chats_dir(chats_dir)
    path = os.path.join(target_dir, f"{safe_id}.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        return _normalize_chat(raw)
    except Exception:
        return None


def _build_preview(messages, max_len=72):
    """Return a short single-line preview from the latest non-empty chat message."""
    for msg in reversed(messages or []):
        if not isinstance(msg, dict):
            continue
        if msg.get("kind", "message") != "message":
            continue
        txt = " ".join(str(msg.get("content") or "").split())
        if txt:
            if len(txt) > max_len:
                return txt[: max(1, max_len - 1)].rstrip() + "…"
            return txt
    for msg in reversed(messages or []):
        if isinstance(msg, dict):
            txt = " ".join(str(msg.get("content") or "").split())
            if txt:
                return txt[: max(1, max_len - 1)].rstrip() + "…" if len(txt) > max_len else txt
    return ""


def list_chats(chats_dir=None, query=""):
    """List saved chats sorted newest-first, optionally filtered by `query`."""
    target_dir = get_chats_dir(chats_dir)
    q = str(query or "").strip().lower()
    items = []

    try:
        names = os.listdir(target_dir)
    except Exception:
        return []

    for fname in names:
        if not fname.endswith(".json"):
            continue
        fpath = os.path.join(target_dir, fname)
        if not os.path.isfile(fpath):
            continue
        try:
            with open(fpath, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            chat = _normalize_chat(raw)
            if chat is None:
                continue
        except Exception:
            continue

        if q:
            hay_title = chat["title"].lower()
            if q not in hay_title:
                matched = any(
                    q in str(m.get("content") or "").lower()
                    for m in chat["messages"]
                )
                if not matched:
                    continue

        items.append({
            "id": chat["id"],
            "title": chat["title"],
            "created_at": chat["created_at"],
            "updated_at": chat["updated_at"],
            "message_count": len(chat["messages"]),
            "preview": _build_preview(chat["messages"]),
        })

    items.sort(key=lambda entry: (entry.get("updated_at") or "", entry.get("id") or ""), reverse=True)
    return items


def rename_chat(chat_id, new_title, chats_dir=None):
    """Rename a saved chat and mark its title as custom so auto-derive won't overwrite it."""
    cleaned = str(new_title or "").strip()
    if not cleaned:
        return None
    chat = load_chat(chat_id, chats_dir=chats_dir)
    if chat is None:
        return None
    chat["title"] = cleaned
    chat["title_custom"] = True
    save_chat(chat, chats_dir=chats_dir)
    return chat


def delete_chat(chat_id, chats_dir=None):
    """Delete `<chats_dir>/<chat_id>.json` if it exists."""
    safe_id = _safe_chat_id(chat_id)
    if not safe_id:
        return False
    target_dir = get_chats_dir(chats_dir)
    path = os.path.join(target_dir, f"{safe_id}.json")
    if not os.path.isfile(path):
        return False
    try:
        os.remove(path)
        return True
    except Exception:
        return False
