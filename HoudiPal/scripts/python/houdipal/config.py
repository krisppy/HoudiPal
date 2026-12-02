"""JSON settings persistence for HoudiPal (Houdini 20.5 - 22.0+).

Zero external dependencies. Persists provider settings, API keys, CLI paths,
routing mode, and chat context toggles inside Houdini's user preferences directory.
"""

import copy
import json
import os
import re

PROVIDERS = [
    ("OPENROUTER", "OpenRouter"),
    ("OPENAI", "OpenAI"),
    ("ANTHROPIC", "Anthropic (Claude)"),
    ("GEMINI", "Google Gemini"),
    ("DEEPSEEK", "DeepSeek"),
    ("OLLAMA", "Ollama (Local)"),
    ("CLAUDE_CLI", "Claude Code CLI"),
    ("CODEX_CLI", "OpenAI Codex CLI"),
    ("ANTIGRAVITY_CLI", "Antigravity CLI (agy)"),
    ("CUSTOM", "Custom OpenAI-Compatible"),
]

PROVIDER_DEFAULTS = {
    "OPENROUTER": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "anthropic/claude-sonnet-4",
    },
    "OPENAI": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4.1",
    },
    "ANTHROPIC": {
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-20250514",
    },
    "GEMINI": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
    },
    "DEEPSEEK": {
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
    },
    "OLLAMA": {
        "base_url": "http://localhost:11434/v1",
        "model": "qwen2.5-coder:7b",
    },
    "CLAUDE_CLI": {
        "base_url": "",
        "model": "sonnet",
    },
    "CODEX_CLI": {
        "base_url": "",
        "model": "gpt-5-codex",
    },
    "ANTIGRAVITY_CLI": {
        "base_url": "",
        "model": "gemini-4-neon-medium",
    },
    "CUSTOM": {
        "base_url": "http://localhost:8000/v1",
        "model": "",
    },
}


def default_config():
    """Build a fresh default HoudiPal configuration dictionary."""
    return {
        "provider": "OPENROUTER",
        "providers": {
            key: {
                "api_key": "",
                "base_url": val["base_url"],
                "model": val["model"],
                "chat_model": val["model"],
                "vision_model": "",
                "code_model": "",
            }
            for key, val in PROVIDER_DEFAULTS.items()
        },
        "route_mode": "auto",           # "auto" | "chat" | "script"
        "attach_scene_context": True,
        "attach_viewport": False,
        "response_style": "balanced",   # "concise" | "balanced" | "detailed"
        "chat_font_size": 14,           # 12 | 14 | 16 | 18 | 20
        "custom_instructions": "",
        "persona_tag": "",
        "last_chat_id": "",
    }


def get_config_path():
    """Resolve the persistent JSON config path in Houdini's user prefs directory."""
    try:
        import hou  # type: ignore

        prefs_dir = hou.homeHoudiniDirectory()
        if prefs_dir:
            os.makedirs(prefs_dir, exist_ok=True)
            return os.path.join(prefs_dir, "houdipal_config.json")
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), ".houdipal_config.json")


def load_config(path=None):
    """Load HoudiPal settings from JSON, filling in any missing defaults."""
    cfg = default_config()
    cfg_path = path or get_config_path()
    if not os.path.isfile(cfg_path):
        return cfg

    try:
        with open(cfg_path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            return cfg

        for key in cfg:
            if key == "providers":
                continue
            if key in raw and raw[key] is not None:
                cfg[key] = raw[key]

        raw_providers = raw.get("providers")
        if isinstance(raw_providers, dict):
            for prov_key, prov_defaults in cfg["providers"].items():
                saved_prov = raw_providers.get(prov_key)
                if isinstance(saved_prov, dict):
                    merged = copy.deepcopy(prov_defaults)
                    for field in ("api_key", "base_url", "model", "chat_model", "vision_model", "code_model"):
                        if field in saved_prov and saved_prov[field] is not None:
                            merged[field] = str(saved_prov[field])
                    if not saved_prov.get("chat_model") and saved_prov.get("model"):
                        merged["chat_model"] = str(saved_prov["model"])
                    merged["model"] = merged["chat_model"]
                    cfg["providers"][prov_key] = merged
    except Exception:
        return cfg

    return cfg


def save_config(cfg, path=None):
    """Persist HoudiPal settings atomically to JSON."""
    cfg_path = path or get_config_path()
    parent = os.path.dirname(os.path.abspath(cfg_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = cfg_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
    os.replace(tmp_path, cfg_path)
    return cfg_path


def get_provider_models(cfg, provider=None):
    """Return dict {'chat': str, 'vision': str, 'code': str} for a provider."""
    prov = str(provider or cfg.get("provider") or "OPENROUTER").upper()
    providers = cfg.get("providers") or {}
    entry = providers.get(prov) or PROVIDER_DEFAULTS.get(prov) or {}
    defaults = PROVIDER_DEFAULTS.get(prov, {"base_url": "", "model": ""})
    chat_m = str(entry.get("chat_model") or entry.get("model") or defaults.get("model") or "").strip()
    vision_m = str(entry.get("vision_model") or "").strip()
    code_m = str(entry.get("code_model") or "").strip()
    return {
        "chat": chat_m,
        "vision": vision_m,
        "code": code_m,
    }


def get_active_provider_settings(cfg):
    """Return (provider, base_url, api_key, chat_model) for the active provider."""
    provider = str(cfg.get("provider") or "OPENROUTER").upper()
    providers = cfg.get("providers") or {}
    entry = providers.get(provider) or PROVIDER_DEFAULTS.get(provider) or {}
    defaults = PROVIDER_DEFAULTS.get(provider, {"base_url": "", "model": ""})
    base_url = str(entry.get("base_url") if entry.get("base_url") is not None else defaults["base_url"])
    api_key = str(entry.get("api_key") or "")
    models = get_provider_models(cfg, provider)
    return provider, base_url, api_key, models["chat"]


def get_model_for_task(cfg, task="chat"):
    """Resolve (provider, base_url, api_key, model, role_label) for 'chat', 'vision', or 'code'."""
    t = str(task or "chat").lower()
    provider, base_url, api_key, chat_m = get_active_provider_settings(cfg)
    models = get_provider_models(cfg, provider)
    if t == "vision":
        return provider, base_url, api_key, (models["vision"] or chat_m), "Vision"
    if t in ("code", "script"):
        return provider, base_url, api_key, (models["code"] or chat_m), "Script"
    return provider, base_url, api_key, chat_m, "Chat"


_RE_PERSONA_STYLE = re.compile(
    r"\bin\s+(?:a\s+|an\s+|the\s+)?(.+?)\s+(?:style|mode|voice|tone|persona)\b",
    re.IGNORECASE,
)
_RE_PERSONA_LIKE = re.compile(
    r"\b(?:reply|respond|talk|speak|act|answer|write)\s+(?:like|as)\s+(?:a\s+|an\s+|the\s+)?([^,\.\-\n;]+)",
    re.IGNORECASE,
)
_RE_PERSONA_CUT = re.compile(
    r"\b(?:inspecting|narrating|treating|sailing|reviewing|teaching|analyzing|motivating|talking|speaking|explaining|guiding|helping|who|that|from|with|about|while|when)\b.*$",
    re.IGNORECASE,
)


def get_active_persona_tag(cfg):
    """Return the active persona label for chat headers, e.g. 'Snoop Dogg' -> 'HOUDIPAL (Snoop Dogg)'."""
    if not isinstance(cfg, dict):
        return ""
    explicit = str(cfg.get("persona_tag") or "").strip()
    if explicit:
        return explicit[:28]

    ci = str(cfg.get("custom_instructions") or "").strip()
    if not ci:
        return ""

    candidate = ""
    m = _RE_PERSONA_STYLE.search(ci)
    if m:
        candidate = m.group(1)
    else:
        m = _RE_PERSONA_LIKE.search(ci)
        if m:
            candidate = m.group(1)

    if not candidate:
        return ""

    candidate = _RE_PERSONA_CUT.sub("", candidate).strip(" \t\r\n'\"-:,.;()")
    candidate = re.sub(r"\s+(?:style|mode|voice|tone|persona)$", "", candidate, flags=re.IGNORECASE).strip()
    words = candidate.split()
    if not words or len(words) > 4:
        return ""
    if candidate.islower():
        candidate = " ".join(w.capitalize() for w in words)
    return candidate[:28]
