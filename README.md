![HoudiPal Banner](assets/houdipal-banner.jpg)

# HoudiPal — AI Co-Pilot for SideFX Houdini

**HoudiPal** (`v1.0.0`) is an open-source (GPL-3.0), native `PySide6` dockable AI Co-Pilot built directly inside **SideFX Houdini** (`20.5` – `22.0+`). It helps you build, debug, and learn SOPs, DOPs, Pyro, RBD, Vellum, VDBs, and VEX with clean, undoable `hou` node networks and 1-click FX starters.

> **Support Development ($5+ on Gumroad):** HoudiPal is open-source (GPL-3.0). If it saves you time in Houdini, please consider picking it up for **$5+ on [Gumroad](https://pkrisppy.gumroad.com/l/ahpqnn)** — every purchase directly helps support ongoing maintenance and new free 3D tools.

> [!NOTE]
> Looking for the two-way **Blender ↔ Houdini** geometry & VDB bridge? Check out **[Houdini to Blender](https://github.com/krisppy/houdini-to-blender)** — our separate, standalone two-way bridge. **HoudiPal** focuses purely on being a fast, zero-VRAM-overhead in-Houdini AI co-pilot.

## Key Features (`v1.0.0`)

- **Local Multi-Chat History (`+ New` & `History`):** Start fresh conversations anytime without losing previous threads. All chats are saved locally as JSON in `<Houdini Prefs>/houdipal_chats/` (no cloud needed) with live search, custom rename, delete, preserved model badges, and runnable Python code blocks.
- **Custom Instructions & Chat Persona Tag:** Set persistent style, tone, or workflow rules in **Settings**, with automatic or custom persona badge labeling on chat cards (e.g., `HOUDIPAL (Persona)`).

- **Native Houdini Qt (`PySide6`) Theme:** Inherits Houdini's native Qt theme and HiDPI UI scaling seamlessly so it feels built-in, docking into any Houdini pane or opening as a floating window from the **HoudiPal** shelf.
- **Chat-First `<HANDOFF:SCRIPT>` Smart Routing (`Auto / Chat / Script`):**
  - `Auto`: Routes to your **Chat** model first for fast Q&A; if you ask to build or modify nodes/VEX/FX, the Chat model hands off seamlessly to your **Script/Code** model without flickering `<HANDOFF:SCRIPT>` in the chat feed.
  - `Chat`: Forces Q&A / explanation mode.
  - `Script`: Forces direct runnable `hou` Python generation.
- **10 Zero-Dependency AI Providers:** Antigravity CLI (`agy`), Claude Code CLI (`claude`), OpenAI Codex CLI (`codex`), OpenRouter, OpenAI, Anthropic, Google Gemini, DeepSeek, local Ollama, and Custom OpenAI-Compatible endpoints — all via Python stdlib (`urllib` / `subprocess`) with **zero GPU VRAM overhead** so Houdini's OpenCL/GPU solvers keep 100% of your VRAM.
- **1-Click FX Starters:** Instantly drop down battle-tested Houdini 20.5–22.0 node networks (automatically wiring your selected `/obj` or SOP geometry via `object_merge`, or creating a clean procedural starter):
  1. **Pyro Smoke / Fire** (`pyrosource` → `volumerasterizeattributes` → `pyrosolver` → `OUT_PYRO_VDB`)
  2. **RBD Destruction** (`rbdmaterialfracture` → `rbdbulletsolver` → `OUT_RBD`)
  3. **Vellum Cloth** (`vellumconstraints` → `vellumsolver` → `OUT_VELLUM`)
  4. **VDB Procedural Remesh** (`vdbfrompolygons` → `vdbsmoothsdf` → `convertvdb` → `OUT_VDB_REMESH`)
- **FX Idea Roller:** Pick a category (*Pyro*, *RBD*, *Vellum*, *VDB & Procedural SOPs*, *VEX / Motion FX*), optionally focus on your selected node, and roll 3 actionable FX ideas to send straight to chat.
- **Viewport Vision & Live Scene Context:** Attach your active Scene Viewer screenshot (one-shot auto-untick after send) and live `/obj` + selected SOP stats.
- **Undoable `hou` Script Runner:** Every AI code block renders in a dark-slate `PYTHON` box with **Run in Houdini** (`hou.undos.group`) and **Copy**, plus **Ask AI to Fix** if a script throws an error.

## Houdini Apprentice Compatibility

HoudiPal works fully on **Houdini Apprentice**, **Houdini Indie**, **Core**, and **FX**!
Note that SideFX restricts `.abc` and `.usdc` export on the free Apprentice tier, while **OpenVDB (`.vdb`)** volumes, `.obj` geometry, and all in-Houdini SOP/Pyro/RBD/Vellum/VEX workflows run without restriction.

## Installation (Houdini Package)

1. Download `houdipal-v1.0.0.zip` from [Gumroad](https://pkrisppy.gumroad.com/l/ahpqnn) or [GitHub Releases](https://github.com/krisppy/HoudiPal/releases) and extract it.
2. Copy both `HoudiPal.json` and the `HoudiPal/` folder into your Houdini user `packages` directory:
   - **Windows:** `C:\Users\<You>\Documents\houdini22.0\packages\` (or `houdini20.5\packages\`)
   - **macOS:** `~/Library/Preferences/houdini/22.0/packages/`
   - **Linux:** `~/houdini22.0/packages/`
3. Restart Houdini.
4. Open HoudiPal via:
   - Any pane's **`+` (New Tab) → New Pane Tab Type → Python Panel**, then choose **HoudiPal** from the Python Panel dropdown, **or**
   - Add the **HoudiPal** shelf (`+` on shelf bar → **Shelves → HoudiPal**) and click **HoudiPal**.

## Community & Support

- **Questions, ideas, or showcase:** [GitHub Discussions](https://github.com/krisppy/HoudiPal/discussions)
- **Bug reports & feature requests:** [Open an Issue](https://github.com/krisppy/HoudiPal/issues/new/choose)

## License

GPL-3.0-or-later — see [LICENSE](LICENSE).
