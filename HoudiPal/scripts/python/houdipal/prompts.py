"""System prompts, smart script handoff, and FX Idea Roller helpers for HoudiPal."""

import json
import re

SCRIPT_HANDOFF_TOKEN = "<HANDOFF:SCRIPT>"

RESPONSE_STYLE_INSTRUCTIONS = {
    "concise": (
        "Response Style: CONCISE — Be ultra-brief and direct. Use short numbered steps or tight bullet points. "
        "Skip background theory and recap paragraphs."
    ),
    "balanced": (
        "Response Style: BALANCED — Give clear, practical step-by-step Houdini instructions with key node names "
        "and parameters, keeping explanations focused and easy to scan."
    ),
    "detailed": (
        "Response Style: DETAILED — Provide thorough step-by-step Houdini walkthroughs, exact parameter values, "
        "attribute/VEX details, and common gotchas."
    ),
}

FX_IDEA_CATEGORIES = [
    ("any", "Any FX / Procedural"),
    ("pyro", "Pyro / Smoke & Fire"),
    ("rbd", "RBD Destruction"),
    ("vellum", "Vellum Cloth & Softbodies"),
    ("vdb_sop", "VDB & Procedural SOPs"),
    ("vex", "VEX / Motion FX"),
]

SYSTEM_PROMPT = """You are HoudiPal, an expert SideFX Houdini (20.5 - 22.0+) FX & procedural co-pilot built directly inside Houdini.

Core Context & Rules:
1. Target Application: SideFX Houdini 20.5 - 22.0+ (SOPs, DOPs, Pyro, RBD, Vellum, VDBs, VEX, Karma/Mantra/Solaris). Do NOT assume third-party renderers (Redshift/Octane/Arnold) unless the user asks.
2. Step-by-Step UI First: When explaining workflows, give clear Houdini node names, Tab-menu paths, and parameter names.
4. Verified Houdini 20.5 - 22.0 SOP Node Type Names (CRITICAL — NEVER invent non-existent SOP names):
   - Transform SOP is `xform` (NEVER `transform` — `transform` does not exist in SOPs!).
   - Vellum Cloth/Constraints SOP is `vellumconstraints` with `constrainttype` parm (NEVER `vellumconfigurecloth`).
   - Test geometry SOPs are `testgeometry_pighead` and `testgeometry_rubbertoy` (NEVER `pighead` or `rubbertoy`).
   - Verified FX & Core SOPs: `pyrosource`, `pyroburstsource`, `volumerasterizeattributes`, `pyrosolver`, `rbdmaterialfracture`, `rbdbulletsolver`, `vellumconstraints`, `vellumsolver`, `vdbfrompolygons`, `vdbsmoothsdf`, `convertvdb`, `attribwrangle`, `scatter::2.0`, `copytopoints::2.0`, `filecache::2.0`, `rop_geometry`, `rop_alembic`, `box`, `sphere`, `torus`, `grid`, `mountain::2.0`, `attribnoise::2.0`, `subdivide`, `remesh::2.0`, `null`, `merge`, `color`, `object_merge`, `delete`, `blast`.
5. Runnable `hou` Python Scripts: When writing Houdini Python 3 scripts inside fenced ```python ... ``` blocks:
   - `hou`, `sel` (`hou.selectedNodes()`), and `pwd` (active network node) are already injected.
   - Always check `if node.parm("name") is not None:` before calling `.set(...)` so parameter differences across Houdini versions never crash.
   - Always call `parent.layoutChildren()` after creating nodes, and set display + render flags on the final output node (`out.setDisplayFlag(True); out.setRenderFlag(True)`).
   - Never block the main thread with sleeps or external network calls.
   - Emit AT MOST ONE complete, self-contained runnable ```python ... ``` block per reply.
5. Apprentice Compatibility: Remember that Houdini Apprentice restricts `.abc`/`.usdc` export, while OpenVDB (`.vdb`) and `.obj` work freely.
6. Formatting & Tone: Use clean, scannable plain text or light headings/lists (avoid cluttered pipe tables). Standard US English. Skip filler and get straight to the solution."""

HANDOFF_ROUTING_INSTRUCTION = (
    f"SMART SCRIPT ROUTING: If the user is asking you to BUILD, CREATE, MODIFY, WIRE, or WRITE a Houdini Python script "
    f"or VEX/SOP/FX node network in their scene (and you are not merely answering a conceptual question), "
    f"reply with ONLY the exact token {SCRIPT_HANDOFF_TOKEN} on a single line and nothing else so the dedicated Script model handles it."
)

FORCE_SCRIPT_INSTRUCTION = (
    "SCRIPT MODE: The user wants a runnable Houdini Python (`hou`) solution. "
    "Provide a brief 1-2 line summary followed by ONE complete, self-contained ```python ... ``` block ready to run in Houdini."
)

FORCE_CHAT_INSTRUCTION = (
    "CHAT MODE: Answer conversationally with clear Houdini UI / node-graph steps and parameter guidance. "
    "Do NOT emit a full scene-building script unless strictly necessary."
)


def is_script_handoff(text):
    """Return True when the Chat model emitted the <HANDOFF:SCRIPT> routing token."""
    if not text:
        return False
    stripped = str(text).strip()
    return stripped.upper().startswith(SCRIPT_HANDOFF_TOKEN)


def build_system_message(
    scene_context_text="",
    response_style="balanced",
    route_mode="auto",
    allow_handoff=False,
    custom_instructions="",
):
    """Combine base HoudiPal system prompt, response style, routing mode, custom instructions, and scene context."""
    style_key = str(response_style or "balanced").lower()
    style_line = RESPONSE_STYLE_INSTRUCTIONS.get(style_key, RESPONSE_STYLE_INSTRUCTIONS["balanced"])
    parts = [SYSTEM_PROMPT, style_line]

    ci = str(custom_instructions or "").strip()
    if ci:
        parts.append(f"User's custom instructions: {ci}")

    mode = str(route_mode or "auto").lower()
    if mode == "script":
        parts.append(FORCE_SCRIPT_INSTRUCTION)
    elif mode == "chat":
        parts.append(FORCE_CHAT_INSTRUCTION)
    elif allow_handoff:
        parts.append(HANDOFF_ROUTING_INSTRUCTION)

    if scene_context_text and scene_context_text.strip():
        parts.append("=== ACTIVE HOUDINI SCENE CONTEXT ===\n" + scene_context_text.strip())
    return "\n\n".join(parts)


def build_fx_ideas_messages(
    category_label="Any FX / Procedural",
    seed_text="",
    scene_context_text="",
    selected_nodes=None,
    focus_selected=False,
):
    """Build chat messages asking the active AI provider for 3 Houdini FX ideas as JSON."""
    sel_list = [s for s in (selected_nodes or []) if s]
    use_existing = bool(focus_selected and sel_list)

    if use_existing:
        obj_rule = (
            "CRITICAL REQUIREMENT: The user already has node(s) selected in their Houdini scene: "
            + ", ".join(sel_list[:6])
            + ". ALL 3 ideas MUST directly build upon, fracture, simulate, or process the selected node(s) "
            "rather than creating unrelated primitives from scratch."
        )
    else:
        obj_rule = (
            "Each idea should be self-contained and easy to build in Houdini 20.5 - 22.0+ "
            "(Pyro, RBD, Vellum, VDB, or VEX)."
        )

    seed_part = f" User theme/seed: {seed_text.strip()}." if (seed_text and seed_text.strip()) else ""
    ctx_part = f"\n\nScene context:\n{scene_context_text.strip()}" if (scene_context_text and scene_context_text.strip()) else ""

    user_msg = (
        f"Generate exactly 3 distinct, creative, production-friendly Houdini FX ideas for category '{category_label}'.{seed_part}\n"
        f"{obj_rule}\n"
        "Return ONLY valid JSON (no markdown fences, no commentary) as a JSON array of 3 objects, each with keys:\n"
        '  "title": short 3-6 word title,\n'
        '  "summary": 1-2 sentence visual/technical description,\n'
        '  "prompt": a clear, actionable prompt that HoudiPal can execute as a Houdini Python script.'
        f"{ctx_part}"
    )

    return [
        {
            "role": "system",
            "content": "You are a senior Houdini FX Technical Director. Return strictly valid JSON arrays only.",
        },
        {"role": "user", "content": user_msg},
    ]


def parse_fx_ideas(raw_text):
    """Parse AI JSON response into a list of {'title', 'summary', 'prompt'} dicts."""
    if not raw_text:
        return []
    text = str(raw_text).strip()
    # Strip optional markdown code fences
    fence_match = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()

    # Find JSON array bounds
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end > start:
        text = text[start : end + 1]

    try:
        data = json.loads(text)
    except Exception:
        return []

    if not isinstance(data, list):
        return []

    ideas = []
    for item in data[:3]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        summary = str(item.get("summary") or "").strip()
        prompt = str(item.get("prompt") or "").strip()
        if title and prompt:
            ideas.append({"title": title, "summary": summary, "prompt": prompt})
    return ideas
