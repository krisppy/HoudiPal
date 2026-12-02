import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

ANTHROPIC_VERSION = "2023-06-01"
RECOMMENDED_MODELS_URL = "https://raw.githubusercontent.com/krisppy/BlendPal/main/recommended_models.json"
CLI_PROVIDERS = ("CLAUDE_CLI", "CODEX_CLI", "ANTIGRAVITY_CLI")

CLI_MODELS_CATALOG = {
    "CLAUDE_CLI": [
        "sonnet",
        "haiku",
        "opus",
        "claude-sonnet-5.5",
        "claude-haiku-5.5",
        "claude-opus-5.5",
    ],
    "CODEX_CLI": [
        "gpt-5-codex",
        "gpt-5-mini",
        "gpt-5",
        "o3",
        "gpt-4.1",
    ],
    "ANTIGRAVITY_CLI": [
        "gemini-4-neon-medium",
        "gemini-4-neon-high",
        "gemini-4-neon-low",
        "gemini-4-carbon-medium",
        "gemini-4-carbon-high",
        "gemini-4-hydrogen-medium",
        "gemini-4-hydrogen-high",
        "claude-sonnet-5-5-medium",
        "claude-sonnet-5-5-high",
        "claude-opus-5-5-medium",
        "claude-opus-5-5-high",
    ],
}


def is_cli_provider(provider):
    return (provider or "").upper() in CLI_PROVIDERS


def resolve_cli_binary(provider, custom_path=""):
    """Resolve the executable path for a subscription CLI provider (custom path -> PATH -> common install dirs)."""
    custom = (custom_path or "").strip().strip('"').strip("'")
    if custom:
        if os.path.isfile(custom):
            return custom
        found_custom = shutil.which(custom)
        if found_custom:
            return found_custom

    prov = (provider or "").upper()
    exe_names = {
        "CLAUDE_CLI": ("claude",),
        "CODEX_CLI": ("codex",),
        "ANTIGRAVITY_CLI": ("agy",),
    }.get(prov, ())

    for name in exe_names:
        found = shutil.which(name)
        if found:
            return found

    home = os.path.expanduser("~")
    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")
    candidates = []
    if prov == "CLAUDE_CLI":
        candidates = [
            os.path.join(home, ".local", "bin", "claude.exe"),
            os.path.join(home, ".local", "bin", "claude"),
            os.path.join(appdata, "npm", "claude.cmd") if appdata else "",
            os.path.join(home, ".claude", "local", "claude.exe"),
            "/usr/local/bin/claude",
            "/opt/homebrew/bin/claude",
        ]
    elif prov == "CODEX_CLI":
        candidates = [
            os.path.join(localappdata, "Programs", "OpenAI", "Codex", "bin", "codex.exe") if localappdata else "",
            os.path.join(appdata, "npm", "codex.cmd") if appdata else "",
            os.path.join(home, ".local", "bin", "codex.exe"),
            os.path.join(home, ".local", "bin", "codex"),
            "/usr/local/bin/codex",
            "/opt/homebrew/bin/codex",
        ]
    elif prov == "ANTIGRAVITY_CLI":
        candidates = [
            os.path.join(localappdata, "agy", "bin", "agy.exe") if localappdata else "",
            os.path.join(home, ".local", "bin", "agy.exe"),
            os.path.join(home, ".local", "bin", "agy"),
            os.path.join(home, ".agy", "bin", "agy"),
            "/usr/local/bin/agy",
            "/opt/homebrew/bin/agy",
        ]

    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return ""


def _friendly_cli_error(provider, raw_err):
    """Translate raw CLI stderr/JSON errors into plain-English instructions for Houdini artists."""
    msg = (raw_err or "").strip()
    low = msg.lower()
    cli_cmd = {"ANTIGRAVITY_CLI": "agy", "CLAUDE_CLI": "claude", "CODEX_CLI": "codex"}.get(provider, "the CLI")
    if any(k in low for k in ("authentication required", "not authenticated", "not logged in", "please login", "run login", "unauthorized", "invalid api key")):
        return f"Sign-in required: open your terminal, run '{cli_cmd}' once to log into your account, then retry in HoudiPal."
    if any(k in low for k in ("credit balance is too low", "insufficient", "quota", "rate limit", "limit reached", "too many requests")):
        return f"Your subscription quota or credit limit was reached ({msg[:110]}). Check your usage meter or try a lighter model."
    return msg


def _subprocess_creationflags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _subprocess_startupinfo():
    """Return a Windows STARTUPINFO hiding any console/helper window flash."""
    if os.name != "nt":
        return None
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        return si
    except Exception:
        return None


def _clean_cli_env():
    """Return a clean copy of os.environ without Houdini's overridden SSL/Python vars.

    Houdini sets SSL_CERT_FILE / SSL_CERT_DIR to Maxon's bundled CA store, which
    causes Go/Node CLI binaries (like Antigravity 'agy') to fail TLS verification
    with 'x509: certificate signed by unknown authority'. Stripping these lets the
    CLI use the OS native root certificate store.
    """
    env = os.environ.copy()
    for var in (
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "PYTHONHOME",
        "PYTHONPATH",
    ):
        env.pop(var, None)
    return env



def _cli_version_check(provider, custom_path="", timeout=12):
    """Verify the CLI binary exists and responds to --version."""
    exe = resolve_cli_binary(provider, custom_path)
    if not exe:
        label = {
            "CLAUDE_CLI": "Claude Code",
            "CODEX_CLI": "OpenAI Codex",
            "ANTIGRAVITY_CLI": "Antigravity (agy)",
        }.get(provider, provider)
        return False, f"{label} CLI not found. Install it or set the custom CLI path in Preferences.", ""
    try:
        proc = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_subprocess_creationflags(),
            startupinfo=_subprocess_startupinfo(),
            env=_clean_cli_env(),
        )
        ver = (proc.stdout or proc.stderr or "").strip().splitlines()
        ver_str = ver[0].strip() if ver else os.path.basename(exe)
        if proc.returncode != 0 and not ver_str:
            return False, f"CLI exited with code {proc.returncode}", exe
        return True, ver_str, exe
    except Exception as exc:
        return False, f"Could not run CLI ({exe}): {exc}", exe


def _cli_fetch_antigravity_models(exe, timeout=15):
    """Run `agy models` to dynamically list models available in the user's Antigravity subscription."""
    try:
        proc = subprocess.run(
            [exe, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_subprocess_creationflags(),
            startupinfo=_subprocess_startupinfo(),
            env=_clean_cli_env(),
        )
        if proc.returncode != 0:
            return []
        models = []
        seen = set()
        for raw_line in (proc.stdout or "").splitlines():
            line = raw_line.strip()
            if not line or line.lower().startswith("fetching") or "\t" not in line:
                continue
            slug = line.split("\t", 1)[0].strip()
            if slug and " " not in slug and slug not in seen:
                seen.add(slug)
                models.append(slug)
        return models
    except Exception:
        return []


def _format_reset_countdown(iso_str):
    """Format an ISO-8601 UTC reset_time into compact '(3h 12m)' / '(6d 2h)' countdown (empty if unused/past)."""
    s = (iso_str or "").strip()
    if not s or s.startswith("1970-"):
        return ""
    try:
        from datetime import datetime, timezone
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        secs = int((dt - datetime.now(timezone.utc)).total_seconds())
        if secs <= 30:
            return ""
        days, rem = divmod(secs, 86400)
        hours, rem = divmod(rem, 3600)
        mins = rem // 60
        if days > 0:
            return f"{days}d {hours}h" if hours > 0 else f"{days}d"
        if hours > 0:
            return f"{hours}h {mins}m" if mins > 0 else f"{hours}h"
        return f"{max(1, mins)}m"
    except Exception:
        return ""


def fetch_antigravity_usage(custom_path="", timeout=20):
    """Fetch live Antigravity subscription quota via `agy -p /usage --output-format json` (0 tokens used)."""
    exe = resolve_cli_binary("ANTIGRAVITY_CLI", custom_path)
    if not exe:
        return False, "Antigravity CLI (agy) not found", {}
    try:
        proc = subprocess.run(
            [exe, "-p", "/usage", "--output-format", "json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_subprocess_creationflags(),
            startupinfo=_subprocess_startupinfo(),
            env=_clean_cli_env(),
        )
    except Exception as exc:
        return False, f"Could not query agy /usage: {exc}", {}

    raw_out = (proc.stdout or "").strip()
    if not raw_out:
        err = (proc.stderr or "").strip()
        return False, err[:160] or f"agy /usage exited with code {proc.returncode}", {}

    data = None
    for candidate in (raw_out, *(raw_out.splitlines()[::-1])):
        candidate = candidate.strip()
        if candidate.startswith("{"):
            try:
                data = json.loads(candidate)
                break
            except Exception:
                continue
    if not isinstance(data, dict):
        return False, "Could not parse agy /usage JSON output", {}

    if data.get("status") not in ("SUCCESS", "", None):
        return False, str(data.get("error") or f"agy /usage status: {data.get('status')}"), {}

    details = {
        "gemini_5h": -1.0,
        "gemini_weekly": -1.0,
        "thirdparty_5h": -1.0,
        "thirdparty_weekly": -1.0,
        "gemini_5h_reset": "",
        "gemini_weekly_reset": "",
        "thirdparty_5h_reset": "",
        "thirdparty_weekly_reset": "",
        "groups": [],
    }
    cmd_data = ((data.get("command") or {}).get("data") or {}) if isinstance(data.get("command"), dict) else {}
    groups = cmd_data.get("groups") if isinstance(cmd_data, dict) else None
    if isinstance(groups, list):
        for grp in groups:
            if not isinstance(grp, dict):
                continue
            gname = str(grp.get("name") or "")
            gl = gname.lower()
            is_gemini = "gemini" in gl
            is_3p = ("claude" in gl) or ("gpt" in gl) or ("3p" in gl)
            for b in (grp.get("buckets") or []):
                if not isinstance(b, dict):
                    continue
                frac = b.get("remaining_fraction")
                if frac is None:
                    continue
                try:
                    frac_f = max(0.0, min(1.0, float(frac)))
                except (TypeError, ValueError):
                    continue
                win = str(b.get("window") or "").lower()
                bid = str(b.get("id") or "").lower()
                rst = _format_reset_countdown(b.get("reset_time"))
                if is_gemini or bid.startswith("gemini"):
                    if win == "5h" or "5h" in bid:
                        details["gemini_5h"] = frac_f
                        details["gemini_5h_reset"] = rst
                    elif win == "weekly" or "weekly" in bid:
                        details["gemini_weekly"] = frac_f
                        details["gemini_weekly_reset"] = rst
                elif is_3p or bid.startswith("3p"):
                    if win == "5h" or "5h" in bid:
                        details["thirdparty_5h"] = frac_f
                        details["thirdparty_5h_reset"] = rst
                    elif win == "weekly" or "weekly" in bid:
                        details["thirdparty_weekly"] = frac_f
                        details["thirdparty_weekly_reset"] = rst
            details["groups"].append(grp)

    parts = []
    if details["gemini_5h"] >= 0 or details["gemini_weekly"] >= 0:
        g5 = f"{int(round(details['gemini_5h'] * 100))}%" if details["gemini_5h"] >= 0 else "--"
        gw = f"{int(round(details['gemini_weekly'] * 100))}%" if details["gemini_weekly"] >= 0 else "--"
        parts.append(f"Gemini 5h: {g5} · Wk: {gw}")
    if details["thirdparty_5h"] >= 0 or details["thirdparty_weekly"] >= 0:
        c5 = f"{int(round(details['thirdparty_5h'] * 100))}%" if details["thirdparty_5h"] >= 0 else "--"
        cw = f"{int(round(details['thirdparty_weekly'] * 100))}%" if details["thirdparty_weekly"] >= 0 else "--"
        parts.append(f"Claude/GPT 5h: {c5} · Wk: {cw}")
    summary = "  |  ".join(parts) if parts else "Quota active"
    return True, summary, details


def _prepare_cli_messages(messages):
    """Split messages into (system_text, user_prompt_text, temp_image_paths, inline_images)."""
    system_parts = []
    turns = []
    temp_images = []
    inline_images = []

    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")
        if role == "system":
            if isinstance(content, str) and content.strip():
                system_parts.append(content.strip())
            continue

        text_chunks = []
        if isinstance(content, str):
            text_chunks.append(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "text":
                    text_chunks.append(part.get("text", ""))
                elif part.get("type") == "image_url":
                    iu = part.get("image_url")
                    url = iu.get("url", "") if isinstance(iu, dict) else str(iu)
                    if url.startswith("data:image/") and "," in url:
                        try:
                            hdr, b64 = url.split(",", 1)
                            media = hdr.split(";")[0].replace("data:", "").strip() or "image/png"
                            inline_images.append((media, b64))
                            ext = "jpg" if ("jpeg" in hdr or "jpg" in hdr) else "png"
                            fd, path = tempfile.mkstemp(prefix="cinepal_cli_img_", suffix=f".{ext}")
                            with os.fdopen(fd, "wb") as f:
                                f.write(base64.b64decode(b64))
                            temp_images.append(path)
                        except Exception:
                            pass
        body = "\n".join(t for t in text_chunks if t).strip()
        if body:
            turns.append((role, body))

    if len(turns) == 1 and turns[0][0] == "user":
        prompt_text = turns[0][1]
    else:
        lines = []
        for role, body in turns:
            who = "User" if role == "user" else "Assistant"
            lines.append(f"{who}:\n{body}")
        prompt_text = "\n\n".join(lines)

    return "\n\n".join(system_parts), prompt_text, temp_images, inline_images


def _run_cli_completion(provider, custom_path, model, messages, on_chunk=None, cancel_event=None, timeout=120, usage_out=None):
    """Execute a non-interactive subscription CLI turn (Claude Code, Codex, or Antigravity) with streaming output."""
    exe = resolve_cli_binary(provider, custom_path)
    if not exe:
        raise RuntimeError(f"{provider} CLI binary not found. Set its path in BlendPal Preferences.")

    system_text, prompt_text, temp_images, inline_images = _prepare_cli_messages(messages)
    temp_sys_file = None
    proc = None
    try:
        cmd = []
        stdin_payload = prompt_text
        model_arg = (model or "").strip()

        if provider == "CLAUDE_CLI":
            cmd = [
                exe,
                "-p",
                "--output-format", "stream-json",
                "--verbose",
                "--include-partial-messages",
                "--no-session-persistence",
                "--tools", "",
            ]
            if model_arg and model_arg.lower() != "default":
                cmd.extend(["--model", model_arg])
            if system_text:
                fd, temp_sys_file = tempfile.mkstemp(prefix="blendpal_sys_", suffix=".txt")
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(system_text)
                cmd.extend(["--system-prompt-file", temp_sys_file])
            if inline_images:
                cmd.extend(["--input-format", "stream-json"])
                blocks = [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": media, "data": b64},
                    }
                    for media, b64 in inline_images
                ]
                blocks.append({"type": "text", "text": prompt_text})
                stdin_payload = json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}) + "\n"

        elif provider == "CODEX_CLI":
            cmd = [
                exe,
                "exec",
                "--json",
                "--ephemeral",
                "--skip-git-repo-check",
                "--sandbox", "read-only",
            ]
            if model_arg and model_arg.lower() != "default":
                cmd.extend(["-m", model_arg])
            for img_p in temp_images:
                cmd.extend(["-i", img_p])
            cmd.append("-")
            if system_text:
                stdin_payload = f"SYSTEM INSTRUCTIONS:\n{system_text}\n\n---\n\n{prompt_text}"

        elif provider == "ANTIGRAVITY_CLI":
            cmd = [
                exe,
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--disable-slash-commands",
            ]
            if model_arg and model_arg.lower() != "default":
                cmd.extend(["--model", model_arg])
            full_prompt = f"SYSTEM INSTRUCTIONS:\n{system_text}\n\n---\n\n{prompt_text}" if system_text else prompt_text
            if temp_images:
                img_dirs = []
                for img_p in temp_images:
                    d = os.path.dirname(os.path.abspath(img_p))
                    if d and d not in img_dirs:
                        img_dirs.append(d)
                for d in img_dirs:
                    cmd.extend(["--add-dir", d])
                img_list = "\n".join(f"- {p}" for p in temp_images)
                full_prompt += (
                    "\n\n[Attached image file(s) — use your read_file/view_file tool to inspect these image(s) "
                    f"before answering, and do not modify files or run shell commands:\n{img_list}\n]"
                )
            else:
                full_prompt += "\n\n[Respond directly in text; do not modify files or run shell commands.]"
            stdin_payload = json.dumps({"event": "user", "message": {"content": full_prompt}}) + "\n"
        else:
            raise RuntimeError(f"Unsupported CLI provider: {provider}")

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_subprocess_creationflags(),
            startupinfo=_subprocess_startupinfo(),
            env=_clean_cli_env(),
        )
        try:
            proc.stdin.write(stdin_payload)
            proc.stdin.close()
        except Exception:
            pass

        full_parts = []
        fallback_result = ""
        plain_lines = []

        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    proc.terminate()
                except Exception:
                    pass
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                plain_lines.append(raw_line)
                if on_chunk and not full_parts:
                    on_chunk("".join(plain_lines))
                continue

            if not isinstance(evt, dict):
                continue
            etype = evt.get("type", "")

            # --- Claude Code stream-json ---
            if provider == "CLAUDE_CLI":
                if etype == "stream_event":
                    inner = evt.get("event") or {}
                    itype = inner.get("type", "")
                    if itype == "content_block_delta":
                        delta = inner.get("delta") or {}
                        if delta.get("type") == "text_delta":
                            tok = delta.get("text", "")
                            if tok:
                                full_parts.append(tok)
                                if on_chunk:
                                    on_chunk("".join(full_parts))
                elif etype == "assistant":
                    msg_obj = evt.get("message") or {}
                    if isinstance(msg_obj.get("usage"), dict):
                        _record_usage_into(usage_out, msg_obj["usage"], model=model_arg or "claude-cli")
                    if not full_parts:
                        blocks = msg_obj.get("content") or []
                        txt = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                        if txt:
                            fallback_result = txt
                            if on_chunk:
                                on_chunk(txt)
                elif etype == "result":
                    if evt.get("is_error"):
                        raise RuntimeError(_friendly_cli_error(provider, str(evt.get("result") or "Claude CLI returned an error")))
                    if isinstance(evt.get("usage"), dict):
                        _record_usage_into(usage_out, evt["usage"], model=model_arg or "claude-cli")
                    if usage_out is not None and "cost" not in usage_out:
                        usage_out["cost"] = 0.0
                    res_txt = evt.get("result")
                    if isinstance(res_txt, str) and res_txt:
                        fallback_result = res_txt

            # --- OpenAI Codex exec --json ---
            elif provider == "CODEX_CLI":
                if etype == "item.completed":
                    item = evt.get("item") or {}
                    if item.get("type") in ("agent_message", "message"):
                        txt = item.get("text") or ""
                        if not txt and isinstance(item.get("content"), list):
                            txt = "".join(c.get("text", "") for c in item["content"] if isinstance(c, dict))
                        if txt:
                            full_parts.append(txt)
                            if on_chunk:
                                on_chunk("".join(full_parts))
                elif etype in ("item.delta", "response.output_text.delta"):
                    tok = evt.get("delta") or evt.get("text") or ""
                    if isinstance(tok, str) and tok:
                        full_parts.append(tok)
                        if on_chunk:
                            on_chunk("".join(full_parts))
                elif etype == "turn.completed":
                    if isinstance(evt.get("usage"), dict):
                        _record_usage_into(usage_out, evt["usage"], model=model_arg or "codex-cli")
                    if usage_out is not None and "cost" not in usage_out:
                        usage_out["cost"] = 0.0
                elif etype == "error":
                    raise RuntimeError(str(evt.get("message") or evt))

            # --- Antigravity CLI (agy) stream-json ---
            elif provider == "ANTIGRAVITY_CLI":
                ev_name = evt.get("event", "")
                if ev_name == "step_update":
                    su = evt.get("step_update") or {}
                    if isinstance(su, dict) and su.get("step_type") == "agent_response":
                        tok = su.get("text_delta") or ""
                        if isinstance(tok, str) and tok:
                            full_parts.append(tok)
                            if on_chunk:
                                on_chunk("".join(full_parts))
                elif ev_name == "result":
                    res = evt.get("result") or {}
                    if isinstance(res, dict):
                        status = str(res.get("status") or "")
                        if status and status != "SUCCESS":
                            raise RuntimeError(_friendly_cli_error(provider, str(res.get("error") or f"Antigravity CLI returned status: {status}")))
                        if isinstance(res.get("usage"), dict):
                            _record_usage_into(usage_out, res["usage"], model=model_arg or "antigravity-cli")
                        if usage_out is not None and "cost" not in usage_out:
                            usage_out["cost"] = 0.0
                        res_txt = res.get("response")
                        if isinstance(res_txt, str) and res_txt:
                            fallback_result = res_txt

        stderr_txt = ""
        try:
            proc.wait(timeout=15)
            stderr_txt = (proc.stderr.read() or "").strip()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

        final_text = "".join(full_parts) or fallback_result or "".join(plain_lines).strip()
        if not final_text and (cancel_event is None or not cancel_event.is_set()):
            err_detail = stderr_txt[:260] if stderr_txt else f"CLI exited with code {proc.returncode}"
            raise RuntimeError(_friendly_cli_error(provider, err_detail))
        if usage_out is not None and "model" not in usage_out:
            usage_out["model"] = model_arg or provider.lower()
            usage_out.setdefault("cost", 0.0)
        return final_text
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        if temp_sys_file and os.path.isfile(temp_sys_file):
            try:
                os.remove(temp_sys_file)
            except Exception:
                pass
        for p in temp_images:
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except Exception:
                    pass


def fetch_recommended_models(url=RECOMMENDED_MODELS_URL, timeout=10):
    """Fetch curated recommended models JSON from GitHub raw URL (silent fallback if offline)."""
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "HoudiPal/1.4.9",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get("providers"), dict):
            return False, "Invalid recommended_models.json schema", None
        return True, "Updated recommended models", data
    except urllib.error.HTTPError as err:
        return False, _extract_http_error(err), None
    except Exception as exc:
        return False, str(exc), None


def _build_headers(provider, api_key):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if provider == "ANTHROPIC":
        if api_key:
            headers["x-api-key"] = api_key.strip()
        headers["anthropic-version"] = ANTHROPIC_VERSION
        return headers
    if api_key and provider != "OLLAMA":
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    elif provider == "OLLAMA":
        headers["Authorization"] = "Bearer ollama"
    if provider == "OPENROUTER":
        headers["HTTP-Referer"] = "https://maxon.net"
        headers["X-Title"] = "HoudiPal"
    return headers


def _extract_http_error(err):
    try:
        raw = err.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            e = parsed.get("error")
            if isinstance(e, dict):
                return f"HTTP {err.code}: {e.get('message') or raw[:200]}"
            if isinstance(e, str):
                return f"HTTP {err.code}: {e}"
        return f"HTTP {err.code}: {raw[:200]}"
    except Exception:
        return f"HTTP {err.code}: {err.reason}"


def _convert_messages_to_anthropic(messages):
    """Convert OpenAI-style messages (including data:image/... vision blocks) to Anthropic format."""
    system_parts = []
    out_msgs = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")
        if role == "system":
            if isinstance(content, str):
                system_parts.append(content)
            continue
        if isinstance(content, str):
            out_msgs.append({"role": role, "content": content})
        elif isinstance(content, list):
            blocks = []
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = part.get("type")
                if ptype == "text":
                    blocks.append({"type": "text", "text": part.get("text", "")})
                elif ptype == "image_url":
                    iu = part.get("image_url")
                    url = iu.get("url", "") if isinstance(iu, dict) else str(iu)
                    if url.startswith("data:image/") and "," in url:
                        hdr, b64 = url.split(",", 1)
                        media = hdr.split(";")[0].replace("data:", "")
                        blocks.append({
                            "type": "image",
                            "source": {"type": "base64", "media_type": media, "data": b64},
                        })
            out_msgs.append({"role": role, "content": blocks or ""})
    return "\n\n".join(system_parts), out_msgs


def fetch_models(provider, base_url, api_key, timeout=25):
    """Fetch available models from the provider's /models endpoint (or verify CLI binary for subscription CLIs)."""
    if is_cli_provider(provider):
        ok, ver_msg, exe = _cli_version_check(provider, custom_path=base_url, timeout=min(timeout, 15))
        if not ok:
            return False, ver_msg, {"chat": [], "vision": [], "image": [], "meta": {}}
        if provider == "ANTIGRAVITY_CLI":
            live_models = _cli_fetch_antigravity_models(exe, timeout=min(timeout, 15))
            models = live_models if live_models else list(CLI_MODELS_CATALOG.get(provider, []))
            src_lbl = "live subscription models" if live_models else "preset models"
            return True, f"Antigravity CLI ready ({ver_msg}) — {len(models)} {src_lbl}", {
                "chat": models,
                "vision": models,
                "image": ["antigravity-image-generator"],
                "meta": {},
            }
        models = list(CLI_MODELS_CATALOG.get(provider, []))
        img_models = ["codex-image-generator"] if provider == "CODEX_CLI" else []
        return True, f"CLI ready ({ver_msg}) — {len(models)} preset models", {
            "chat": models,
            "vision": models,
            "image": img_models,
            "meta": {},
        }
    base = base_url.rstrip("/")
    url = base + ("/models?output_modalities=all" if provider == "OPENROUTER" else "/models")
    headers = _build_headers(provider, api_key)
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            data = json.loads(body)
    except urllib.error.HTTPError as err:
        return False, _extract_http_error(err), {"chat": [], "vision": [], "image": []}
    except Exception as exc:
        if provider == "OLLAMA" and ("10061" in str(exc) or "refused" in str(exc).lower()):
            return False, f"Ollama is not running on {base}. Start the Ollama app (or run 'ollama serve') and retry.", {"chat": [], "vision": [], "image": []}
        return False, str(exc), {"chat": [], "vision": [], "image": []}

    raw_items = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    chat_models = []
    vision_models = []
    image_models = []
    model_meta = {}
    seen = set()

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid:
            continue
        if provider == "GEMINI" and mid.startswith("models/"):
            mid = mid[len("models/"):]
        if mid in seen:
            continue
        seen.add(mid)
        arch = item.get("architecture") if isinstance(item.get("architecture"), dict) else None
        if arch:
            in_mods = arch.get("input_modalities") or []
            out_mods = arch.get("output_modalities") or []
            if "text" in out_mods or not out_mods:
                chat_models.append(mid)
            if "image" in in_mods and ("text" in out_mods or not out_mods):
                vision_models.append(mid)
            if "image" in out_mods:
                image_models.append(mid)
        else:
            chat_models.append(mid)

        is_image_out = bool(arch and "image" in (arch.get("output_modalities") or []))

        # Capture context window, created timestamp, free flag & live pricing metadata (OpenRouter & compatible)
        ctx_len = item.get("context_length")
        pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else None
        raw_created = item.get("created")
        created_ts = None
        if raw_created is not None:
            try:
                c_val = int(raw_created)
                if c_val > 0:
                    created_ts = c_val
            except (TypeError, ValueError):
                pass
        is_free_tag = ":free" in mid.lower()
        if ctx_len is not None or pricing or created_ts is not None or is_free_tag:
            entry = {}
            if ctx_len is not None:
                try:
                    entry["ctx"] = int(ctx_len)
                except (TypeError, ValueError):
                    pass
            if created_ts is not None:
                entry["created"] = created_ts
            if pricing:
                for src_k, dst_k, mult in (
                    ("prompt", "in", 1_000_000.0),
                    ("completion", "out", 1_000_000.0),
                    ("image_output", "img_out", 1_000_000.0),
                    ("image", "img", 1.0),
                    ("request", "req", 1.0),
                ):
                    raw_val = pricing.get(src_k)
                    if raw_val is not None:
                        try:
                            val_f = float(raw_val)
                            if val_f >= 0.0:
                                entry[dst_k] = val_f * mult
                        except (TypeError, ValueError):
                            pass
                # Some image-only models expose `image_token` without `image_output`
                if "img_out" not in entry and pricing.get("image_token") is not None:
                    try:
                        val_f = float(pricing["image_token"])
                        if val_f >= 0.0:
                            entry["img_out"] = val_f * 1_000_000.0
                    except (TypeError, ValueError):
                        pass
            if is_free_tag:
                entry["free"] = True
            elif (
                pricing
                and entry.get("in") == 0.0
                and entry.get("out") == 0.0
                and not (entry.get("img_out") or 0.0)
                and not (entry.get("img") or 0.0)
                and not (entry.get("req") or 0.0)
                and not is_image_out
            ):
                entry["free"] = True
            if entry:
                model_meta[mid] = entry

    chat_models.sort(key=str.lower)
    vision_models.sort(key=str.lower)
    image_models.sort(key=str.lower)
    if not vision_models:
        vision_models = list(chat_models)
    if not image_models:
        image_models = list(chat_models)

    summary = f"Loaded {len(chat_models)} models"
    if provider == "OPENROUTER":
        summary = f"Loaded {len(chat_models)} chat, {len(vision_models)} vision, {len(image_models)} image models"
    return True, summary, {
        "chat": chat_models,
        "vision": vision_models,
        "image": image_models,
        "meta": model_meta,
    }


def _record_usage_into(usage_out, raw_usage, model=""):
    """Normalize token & cost metadata from OpenRouter / OpenAI / Anthropic into usage_out."""
    if usage_out is None or not isinstance(raw_usage, dict):
        return
    p_tok = raw_usage.get("prompt_tokens")
    if p_tok is None:
        p_tok = raw_usage.get("input_tokens")
    c_tok = raw_usage.get("completion_tokens")
    if c_tok is None:
        c_tok = raw_usage.get("output_tokens")
    t_tok = raw_usage.get("total_tokens")
    if p_tok is not None:
        usage_out["prompt_tokens"] = int(p_tok)
    if c_tok is not None:
        usage_out["completion_tokens"] = int(c_tok)
    if t_tok is not None:
        usage_out["total_tokens"] = int(t_tok)
    elif "prompt_tokens" in usage_out or "completion_tokens" in usage_out:
        usage_out["total_tokens"] = int(usage_out.get("prompt_tokens", 0)) + int(usage_out.get("completion_tokens", 0))

    cost = raw_usage.get("cost")
    if cost is None and isinstance(raw_usage.get("cost_details"), dict):
        cost = raw_usage["cost_details"].get("upstream_inference_cost")
    if cost is not None:
        try:
            usage_out["cost"] = float(cost)
        except (TypeError, ValueError):
            pass
    elif model and ":free" in model.lower():
        usage_out["cost"] = 0.0
    if model:
        usage_out["model"] = model


def fetch_openrouter_credits(base_url, api_key, timeout=15):
    """Fetch OpenRouter remaining credits / key usage via /credits with /key fallback."""
    if not api_key or not api_key.strip():
        return False, "No OpenRouter API key set", {}
    base = base_url.rstrip("/")
    headers = _build_headers("OPENROUTER", api_key)

    # 1. Try /credits (returns total_credits & total_usage for account balance)
    try:
        req = urllib.request.Request(base + "/credits", headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict) and ("total_credits" in data or "total_usage" in data):
            total_credits = float(data.get("total_credits") or 0.0)
            total_usage = float(data.get("total_usage") or 0.0)
            remaining = max(0.0, total_credits - total_usage)
            summary = f"${remaining:.2f} left (${total_usage:.2f} / ${total_credits:.2f})"
            return True, summary, {
                "remaining": remaining,
                "total_credits": total_credits,
                "total_usage": total_usage,
                "summary": summary,
            }
    except Exception:
        pass

    # 2. Fallback to /key (returns usage & optional limit_remaining)
    try:
        req = urllib.request.Request(base + "/key", headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict):
            usage = float(data.get("usage") or 0.0)
            limit_rem = data.get("limit_remaining")
            limit = data.get("limit")
            if limit_rem is not None:
                rem_f = float(limit_rem)
                summary = f"${rem_f:.2f} left (key used ${usage:.2f})"
                return True, summary, {"remaining": rem_f, "total_usage": usage, "limit": limit, "summary": summary}
            summary = f"Key used: ${usage:.3f}"
            return True, summary, {"remaining": None, "total_usage": usage, "summary": summary}
    except urllib.error.HTTPError as err:
        return False, _extract_http_error(err), {}
    except Exception as exc:
        return False, str(exc), {}

    return False, "Could not parse OpenRouter credits response", {}


def pull_ollama_model(base_url, model_id, on_progress=None, cancel_event=None, timeout=600):
    """Stream-download a model via local Ollama's native POST /api/pull endpoint."""
    base = (base_url or "http://127.0.0.1:11434/v1").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    url = base + "/api/pull"
    payload = json.dumps({"name": model_id.strip(), "stream": True}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/x-ndjson"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                if cancel_event is not None and cancel_event.is_set():
                    return False, "Download cancelled"
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if "error" in evt:
                    return False, str(evt["error"])
                status = str(evt.get("status") or "")
                completed = evt.get("completed")
                total = evt.get("total")
                if on_progress:
                    if isinstance(completed, (int, float)) and isinstance(total, (int, float)) and total > 0:
                        frac = max(0.0, min(1.0, float(completed) / float(total)))
                        pct = int(round(100.0 * frac))
                        gb_done = completed / (1024 ** 3)
                        gb_tot = total / (1024 ** 3)
                        on_progress(f"Downloading {model_id}: {pct}% ({gb_done:.1f}/{gb_tot:.1f} GB)", frac)
                    elif status:
                        on_progress(f"Ollama {model_id}: {status}", None)
        return True, f"Downloaded {model_id}"
    except urllib.error.HTTPError as err:
        return False, _extract_http_error(err)
    except Exception as exc:
        if "10061" in str(exc) or "refused" in str(exc).lower():
            return False, f"Ollama is not running on {base}. Start the Ollama app first."
        return False, str(exc)


def test_connection(provider, base_url, api_key, timeout=20):
    """Verify API connectivity and return (ok, message, categorized_models)."""
    ok, msg, models = fetch_models(provider, base_url, api_key, timeout=timeout)
    if ok:
        return True, f"Connected — {msg}", models
    return False, msg, models


def chat_completion_stream(
    provider,
    base_url,
    api_key,
    model,
    messages,
    use_web_docs=False,
    on_chunk=None,
    cancel_event=None,
    timeout=90,
    usage_out=None,
):
    """Stream a chat completion over SSE (supports OpenAI-compatible, native Anthropic, and Subscription CLIs)."""
    if is_cli_provider(provider):
        return _run_cli_completion(
            provider=provider,
            custom_path=base_url,
            model=model,
            messages=messages,
            on_chunk=on_chunk,
            cancel_event=cancel_event,
            timeout=timeout,
            usage_out=usage_out,
        )
    if provider == "ANTHROPIC":
        return _anthropic_stream(
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=messages,
            on_chunk=on_chunk,
            cancel_event=cancel_event,
            timeout=timeout,
            usage_out=usage_out,
        )

    url = base_url.rstrip("/") + "/chat/completions"
    headers = _build_headers(provider, api_key)
    headers["Accept"] = "text/event-stream"
    payload = {
        "model": model.strip(),
        "messages": messages,
        "stream": True,
    }
    if provider == "OPENROUTER":
        payload["usage"] = {"include": True}
    elif provider in ("OPENAI", "DEEPSEEK"):
        payload["stream_options"] = {"include_usage": True}
    if use_web_docs and provider == "OPENROUTER":
        payload["plugins"] = [{
            "id": "web",
            "max_results": 5,
            "search_prompt": (
                "A web search was conducted to verify Blender details. "
                "Incorporate accurate findings directly into your response. "
                "Do NOT insert inline markdown links, URLs, or domain source citations into the response text."
            ),
        }]

    data_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")
    full_parts = []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                if cancel_event is not None and cancel_event.is_set():
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":") or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if "error" in event:
                    err_obj = event["error"]
                    msg = err_obj.get("message", str(err_obj)) if isinstance(err_obj, dict) else str(err_obj)
                    raise RuntimeError(msg)
                if isinstance(event.get("usage"), dict):
                    _record_usage_into(usage_out, event["usage"], model=model)
                choices = event.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                token = delta.get("content")
                if token:
                    full_parts.append(token)
                    if on_chunk:
                        on_chunk("".join(full_parts))
        return "".join(full_parts)
    except urllib.error.HTTPError as err:
        raise RuntimeError(_extract_http_error(err))


def _anthropic_stream(base_url, api_key, model, messages, on_chunk=None, cancel_event=None, timeout=90, usage_out=None):
    url = base_url.rstrip("/") + "/messages"
    headers = _build_headers("ANTHROPIC", api_key)
    headers["Accept"] = "text/event-stream"
    system_text, anth_msgs = _convert_messages_to_anthropic(messages)
    payload = {
        "model": model.strip(),
        "max_tokens": 4096,
        "stream": True,
        "messages": anth_msgs,
    }
    if system_text:
        payload["system"] = system_text

    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    full_parts = []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                if cancel_event is not None and cancel_event.is_set():
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                try:
                    event = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                etype = event.get("type")
                if etype == "error":
                    err_obj = event.get("error", {})
                    raise RuntimeError(err_obj.get("message", str(err_obj)))
                elif etype == "message_start":
                    msg_obj = event.get("message") or {}
                    if isinstance(msg_obj.get("usage"), dict):
                        _record_usage_into(usage_out, msg_obj["usage"], model=model)
                elif etype == "message_delta":
                    if isinstance(event.get("usage"), dict):
                        _record_usage_into(usage_out, event["usage"], model=model)
                elif etype == "content_block_delta":
                    delta = event.get("delta") or {}
                    if delta.get("type") == "text_delta":
                        token = delta.get("text", "")
                        if token:
                            full_parts.append(token)
                            if on_chunk:
                                on_chunk("".join(full_parts))
                elif etype == "message_stop":
                    break
        return "".join(full_parts)
    except urllib.error.HTTPError as err:
        raise RuntimeError(_extract_http_error(err))


def chat_completion_sync(
    provider,
    base_url,
    api_key,
    model,
    messages,
    use_web_docs=False,
    timeout=90,
    temperature=None,
    usage_out=None,
):
    """Non-streaming completion for structured JSON outputs and prompt enhancement."""
    if is_cli_provider(provider):
        return _run_cli_completion(
            provider=provider,
            custom_path=base_url,
            model=model,
            messages=messages,
            on_chunk=None,
            cancel_event=None,
            timeout=timeout,
            usage_out=usage_out,
        )
    if provider == "ANTHROPIC":
        url = base_url.rstrip("/") + "/messages"
        headers = _build_headers("ANTHROPIC", api_key)
        system_text, anth_msgs = _convert_messages_to_anthropic(messages)
        payload = {
            "model": model.strip(),
            "max_tokens": 4096,
            "messages": anth_msgs,
        }
        if system_text:
            payload["system"] = system_text
        if temperature is not None:
            payload["temperature"] = float(temperature)

        def _send_anth(pl):
            req = urllib.request.Request(url, data=json.dumps(pl).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if isinstance(data.get("usage"), dict):
                _record_usage_into(usage_out, data["usage"], model=model)
            blocks = data.get("content") or []
            return "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")

        try:
            return _send_anth(payload)
        except urllib.error.HTTPError as err:
            if err.code == 400 and "temperature" in payload:
                payload.pop("temperature", None)
                try:
                    return _send_anth(payload)
                except urllib.error.HTTPError as err2:
                    raise RuntimeError(_extract_http_error(err2))
            raise RuntimeError(_extract_http_error(err))

    url = base_url.rstrip("/") + "/chat/completions"
    headers = _build_headers(provider, api_key)
    payload = {
        "model": model.strip(),
        "messages": messages,
        "stream": False,
    }
    if provider == "OPENROUTER":
        payload["usage"] = {"include": True}
    if temperature is not None:
        payload["temperature"] = float(temperature)
    if use_web_docs and provider == "OPENROUTER":
        payload["plugins"] = [{
            "id": "web",
            "max_results": 5,
            "search_prompt": (
                "A web search was conducted to verify Blender details. "
                "Incorporate accurate findings directly into your response. "
                "Do NOT insert inline markdown links, URLs, or domain source citations into the response text."
            ),
        }]

    def _send_oai(pl):
        req = urllib.request.Request(url, data=json.dumps(pl).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        if "error" in data:
            err_obj = data["error"]
            raise RuntimeError(err_obj.get("message", str(err_obj)) if isinstance(err_obj, dict) else str(err_obj))
        if isinstance(data.get("usage"), dict):
            _record_usage_into(usage_out, data["usage"], model=model)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("Empty response from model")
        return choices[0].get("message", {}).get("content", "")

    try:
        return _send_oai(payload)
    except urllib.error.HTTPError as err:
        if err.code == 400 and "temperature" in payload:
            payload.pop("temperature", None)
            try:
                return _send_oai(payload)
            except urllib.error.HTTPError as err2:
                raise RuntimeError(_extract_http_error(err2))
        raise RuntimeError(_extract_http_error(err))


def _generate_image_antigravity(custom_path, prompt, aspect_ratio="1:1", timeout=150, usage_out=None, cancel_event=None):
    """Generate an image via Antigravity CLI's built-in `image-generator` subagent (included in subscription)."""
    exe = resolve_cli_binary("ANTIGRAVITY_CLI", custom_path)
    if not exe:
        raise RuntimeError("Antigravity CLI (agy) not found. Install it or set its path in HoudiPal Settings.")

    ar_note = f" Aspect ratio: {aspect_ratio}." if (aspect_ratio and aspect_ratio != "AUTO") else ""
    full_prompt = (
        f"Generate an image using your built-in image-generator subagent with this brief: {prompt}.{ar_note} "
        "Do NOT run any shell commands or MCP tools (such as Canva or Flow). "
        "Launch invoke_subagent with TypeName='image-generator', stop calling tools and wait for it to finish, "
        "then reply with the exact absolute file path to the saved image."
    )
    cmd = [
        exe,
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--disable-slash-commands",
        "--model", "gemini-4-neon-medium",
    ]
    stdin_payload = json.dumps({"event": "user", "message": {"content": full_prompt}}) + "\n"
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_subprocess_creationflags(),
        startupinfo=_subprocess_startupinfo(),
            env=_clean_cli_env(),
    )
    try:
        try:
            proc.stdin.write(stdin_payload)
            proc.stdin.close()
        except Exception:
            pass

        conv_id = ""
        response_txt = ""
        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                raise RuntimeError("Image generation cancelled.")
            line = raw_line.strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except Exception:
                continue
            if not isinstance(evt, dict):
                continue
            ev_name = evt.get("event", "")
            if ev_name == "init" and evt.get("conversation_id"):
                conv_id = str(evt.get("conversation_id"))
            elif ev_name == "result":
                res = evt.get("result") or {}
                if isinstance(res, dict):
                    if res.get("conversation_id"):
                        conv_id = str(res.get("conversation_id"))
                    status = str(res.get("status") or "")
                    if status and status != "SUCCESS":
                        raise RuntimeError(_friendly_cli_error("ANTIGRAVITY_CLI", str(res.get("error") or f"Antigravity image generation failed ({status})")))
                    if isinstance(res.get("usage"), dict):
                        _record_usage_into(usage_out, res["usage"], model="antigravity-image-generator")
                    if usage_out is not None:
                        usage_out["cost"] = 0.0
                    response_txt = str(res.get("response") or "")

        stderr_txt = ""
        try:
            proc.wait(timeout=15)
            stderr_txt = (proc.stderr.read() or "").strip()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    found_path = ""
    # 1. Extract explicit absolute image path from response text
    for m in re.finditer(r"([A-Za-z]:[\\/][^\s`\"'<>|()]+?\.(?:png|jpe?g|webp)|/[^\s`\"'<>|()]+?\.(?:png|jpe?g|webp))", response_txt, re.IGNORECASE):
        cand = m.group(1).strip()
        if os.path.isfile(cand):
            found_path = cand
            break

    # 2. Fallback: scan ~/.gemini/antigravity-cli/brain/<conv_id> for generated image files
    if not found_path and conv_id:
        brain_dir = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "brain", conv_id)
        if os.path.isdir(brain_dir):
            best = []
            for fn in os.listdir(brain_dir):
                if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    fp = os.path.join(brain_dir, fn)
                    if os.path.isfile(fp):
                        best.append((os.path.getmtime(fp), fp))
            if best:
                best.sort(reverse=True)
                found_path = best[0][1]

    if not found_path:
        err_hint = (stderr_txt or response_txt or "").strip()[:220]
        raise RuntimeError(_friendly_cli_error("ANTIGRAVITY_CLI", f"Antigravity CLI did not produce an image file — check your Antigravity quota limit or try another provider in HoudiPal Settings. {err_hint}"))

    with open(found_path, "rb") as f:
        img_bytes = f.read()
    ext = os.path.splitext(found_path)[1].lstrip(".").lower() or "png"
    if ext == "jpeg":
        ext = "jpg"
    if usage_out is not None and "model" not in usage_out:
        usage_out["model"] = "antigravity-image-generator"
        usage_out["cost"] = 0.0
    return img_bytes, ext


def _sniff_image_ext(raw_bytes, fallback="png"):
    """Detect image file extension from magic bytes."""
    if not raw_bytes or len(raw_bytes) < 12:
        return fallback
    if raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if raw_bytes[:3] == b"\xff\xd8\xff":
        return "jpg"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "webp"
    return fallback


def _decode_base64_image_bytes(val):
    """Decode raw base64 or data:image/...;base64,... string into (bytes, ext) if valid image bytes."""
    if not isinstance(val, str):
        return None, None
    s = val.strip()
    if len(s) < 64:
        return None, None
    ext_hint = "png"
    if s.startswith("data:image/"):
        header, _, payload = s.partition(",")
        if not payload:
            return None, None
        hlow = header.lower()
        if "jpeg" in hlow or "jpg" in hlow:
            ext_hint = "jpg"
        elif "webp" in hlow:
            ext_hint = "webp"
        s = payload.strip()
    try:
        raw = base64.b64decode(s, validate=False)
    except Exception:
        return None, None
    ext = _sniff_image_ext(raw, fallback="")
    if not ext:
        return None, None
    return raw, ext or ext_hint


def _extract_codex_image_from_obj(obj):
    """Inspect a Codex JSONL event/item dict for an inline base64 image payload or saved image path."""
    if not isinstance(obj, dict):
        return None, None, ""
    itype = str(obj.get("type") or "").lower()
    if "image" in itype or any(k in obj for k in ("image_base64", "b64_json", "saved_path")):
        for key in ("result", "image_base64", "b64_json", "data", "image"):
            val = obj.get(key)
            if isinstance(val, str):
                raw, ext = _decode_base64_image_bytes(val)
                if raw:
                    return raw, ext, ""
        for pkey in ("saved_path", "file_path", "output_path", "path"):
            pval = obj.get(pkey)
            if isinstance(pval, str) and pval.strip().lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                return None, None, pval.strip()
    return None, None, ""


def _generate_image_codex(custom_path, prompt, aspect_ratio="1:1", timeout=150, usage_out=None, cancel_event=None, reference_image_path=""):
    """Generate (or edit) an image via OpenAI Codex CLI's built-in `image_generation` tool (included in ChatGPT subscription)."""
    exe = resolve_cli_binary("CODEX_CLI", custom_path)
    if not exe:
        raise RuntimeError("OpenAI Codex CLI (codex) not found. Install it or set its path in BlendPal Preferences.")

    ar_note = f" Aspect ratio: {aspect_ratio}." if (aspect_ratio and aspect_ratio != "AUTO") else ""
    ref_ok = bool(reference_image_path and os.path.isfile(reference_image_path))
    if ref_ok:
        full_prompt = (
            f"Use your built-in image_generation tool to edit/transform the attached reference image according to this brief: {prompt}.{ar_note} "
            "Do NOT run shell commands, do NOT write Python/SVG/HTML code to draw an image, and do NOT modify any files. "
            "Call the built-in image_generation tool once and reply with the saved image path."
        )
    else:
        full_prompt = (
            f"Use your built-in image_generation tool to generate an image with this brief: {prompt}.{ar_note} "
            "Do NOT run shell commands, do NOT write Python/SVG/HTML code to draw an image, and do NOT modify any files. "
            "Call the built-in image_generation tool once and reply with the saved image path."
        )

    tmp_dir = tempfile.mkdtemp(prefix="blendpal_codex_img_")
    start_ts = time.time() - 1.5
    cmd = [
        exe,
        "exec",
        "--json",
        "--ephemeral",
        "--skip-git-repo-check",
        "--enable", "image_generation",
        "--sandbox", "workspace-write",
        "-C", tmp_dir,
    ]
    if ref_ok:
        cmd.extend(["-i", os.path.abspath(reference_image_path)])
    cmd.append("-")

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_subprocess_creationflags(),
        startupinfo=_subprocess_startupinfo(),
            env=_clean_cli_env(),
    )

    inline_bytes = None
    inline_ext = "png"
    candidate_paths = []
    thread_id = ""
    response_parts = []
    stderr_txt = ""

    try:
        try:
            proc.stdin.write(full_prompt)
            proc.stdin.close()
        except Exception:
            pass

        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                raise RuntimeError("Image generation cancelled.")
            line = raw_line.strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except Exception:
                continue
            if not isinstance(evt, dict):
                continue

            etype = str(evt.get("type") or "")
            if evt.get("thread_id") and not thread_id:
                thread_id = str(evt.get("thread_id"))

            if etype == "error":
                raise RuntimeError(_friendly_cli_error("CODEX_CLI", str(evt.get("message") or evt)))

            if etype == "turn.completed":
                if isinstance(evt.get("usage"), dict):
                    _record_usage_into(usage_out, evt["usage"], model="codex-image-generator")
                if usage_out is not None:
                    usage_out["cost"] = 0.0

            for obj in (evt, evt.get("item")):
                raw_b, ext_b, spath = _extract_codex_image_from_obj(obj)
                if raw_b:
                    inline_bytes, inline_ext = raw_b, ext_b
                if spath:
                    candidate_paths.append(spath)

            item = evt.get("item")
            if isinstance(item, dict) and item.get("type") in ("agent_message", "message"):
                txt = item.get("text") or ""
                if not txt and isinstance(item.get("content"), list):
                    txt = "".join(c.get("text", "") for c in item["content"] if isinstance(c, dict))
                if txt:
                    response_parts.append(txt)

        try:
            proc.wait(timeout=15)
            stderr_txt = (proc.stderr.read() or "").strip()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    try:
        if inline_bytes:
            if usage_out is not None and "model" not in usage_out:
                usage_out["model"] = "codex-image-generator"
                usage_out["cost"] = 0.0
            return inline_bytes, inline_ext

        response_txt = "\n".join(response_parts)
        found_path = ""

        for m in re.finditer(r"([A-Za-z]:[\\/][^\s`\"'<>|()]+?\.(?:png|jpe?g|webp)|/[^\s`\"'<>|()]+?\.(?:png|jpe?g|webp))", response_txt, re.IGNORECASE):
            candidate_paths.append(m.group(1).strip())
        for cand in candidate_paths:
            if os.path.isfile(cand):
                found_path = cand
                break

        if not found_path:
            codex_home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
            search_roots = [tmp_dir]
            gen_root = os.path.join(codex_home, "generated_images")
            if thread_id:
                search_roots.append(os.path.join(gen_root, thread_id))
            search_roots.append(gen_root)

            best = []
            for sroot in search_roots:
                if not os.path.isdir(sroot):
                    continue
                for rdir, _dirs, files in os.walk(sroot):
                    for fn in files:
                        if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                            fp = os.path.join(rdir, fn)
                            try:
                                mt = os.path.getmtime(fp)
                            except OSError:
                                continue
                            if mt >= start_ts:
                                best.append((mt, fp))
                if best:
                    break
            if best:
                best.sort(reverse=True)
                found_path = best[0][1]

        if not found_path:
            err_hint = (stderr_txt or response_txt or "").strip()[:240]
            raise RuntimeError(
                _friendly_cli_error(
                    "CODEX_CLI",
                    f"Codex CLI did not produce an image. Make sure your Codex CLI is up to date (`codex --version`) and signed in with ChatGPT, or pick a backup Image Generator in Preferences. {err_hint}",
                )
            )

        with open(found_path, "rb") as f:
            img_bytes = f.read()
        ext = os.path.splitext(found_path)[1].lstrip(".").lower() or _sniff_image_ext(img_bytes)
        if ext == "jpeg":
            ext = "jpg"
        if usage_out is not None and "model" not in usage_out:
            usage_out["model"] = "codex-image-generator"
            usage_out["cost"] = 0.0
        return img_bytes, ext
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _gemini_native_generate_image(api_key, model, prompt, aspect_ratio="1:1", timeout=120, usage_out=None):
    """Generate an image via Google AI Studio's native Gemini :generateContent endpoint (responseModalities=['IMAGE'])."""
    mid = model.strip()
    if mid.startswith("models/"):
        mid = mid[len("models/"):]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{mid}:generateContent?key={api_key.strip()}"
    gen_cfg = {"responseModalities": ["IMAGE", "TEXT"]}
    if aspect_ratio and aspect_ratio != "AUTO":
        gen_cfg["imageConfig"] = {"aspectRatio": aspect_ratio}
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": gen_cfg,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as err:
        raise RuntimeError(_extract_http_error(err))

    um = data.get("usageMetadata")
    if isinstance(um, dict) and usage_out is not None:
        _record_usage_into(
            usage_out,
            {
                "prompt_tokens": um.get("promptTokenCount", 0),
                "completion_tokens": um.get("candidatesTokenCount", 0),
                "total_tokens": um.get("totalTokenCount", 0),
            },
            model=mid,
        )

    for cand in (data.get("candidates") or []):
        parts = ((cand.get("content") or {}).get("parts") or []) if isinstance(cand, dict) else []
        for part in parts:
            if not isinstance(part, dict):
                continue
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                mime = str(inline.get("mimeType") or inline.get("mime_type") or "image/png").lower()
                ext = "jpg" if ("jpeg" in mime or "jpg" in mime) else ("webp" if "webp" in mime else "png")
                return base64.b64decode(inline["data"]), ext
    raise RuntimeError("No image returned by Gemini model. Check that your Image Gen Model supports image output.")


def generate_image(
    provider,
    base_url,
    api_key,
    model,
    prompt,
    aspect_ratio="1:1",
    timeout=120,
    usage_out=None,
    cancel_event=None,
):
    """Generate an image via Antigravity CLI, Codex CLI, OpenRouter, Gemini API, or OpenAI."""
    if provider == "ANTIGRAVITY_CLI":
        return _generate_image_antigravity(
            custom_path=base_url,
            prompt=prompt,
            aspect_ratio=aspect_ratio,
            timeout=max(150, timeout),
            usage_out=usage_out,
            cancel_event=cancel_event,
        )
    if provider == "CODEX_CLI":
        return _generate_image_codex(
            custom_path=base_url,
            prompt=prompt,
            aspect_ratio=aspect_ratio,
            timeout=max(150, timeout),
            usage_out=usage_out,
            cancel_event=cancel_event,
        )
    if is_cli_provider(provider):
        raise RuntimeError("This CLI provider does not support direct image generation. Switch to Antigravity CLI, Codex CLI, OpenRouter, OpenAI, or Gemini in HoudiPal Settings.")
    if provider == "ANTHROPIC":
        raise RuntimeError("Anthropic does not offer native image generation. Switch to Antigravity CLI, Codex CLI, OpenRouter, OpenAI, or Gemini in HoudiPal Settings.")
    if provider == "GEMINI" and not (model or "").strip().lower().startswith("imagen"):
        return _gemini_native_generate_image(
            api_key=api_key,
            model=model,
            prompt=prompt,
            aspect_ratio=aspect_ratio,
            timeout=timeout,
            usage_out=usage_out,
        )

    headers = _build_headers(provider, api_key)
    if provider == "OPENROUTER":
        url = base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": model.strip(),
            "modalities": ["image", "text"],
            "messages": [{"role": "user", "content": prompt}],
            "usage": {"include": True},
        }
        if aspect_ratio and aspect_ratio != "AUTO":
            payload["image_config"] = {"aspect_ratio": aspect_ratio}
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if isinstance(data.get("usage"), dict):
                _record_usage_into(usage_out, data["usage"], model=model)
            img_bytes, ext = _extract_image_from_chat_response(data)
            if img_bytes:
                return img_bytes, ext
        except urllib.error.HTTPError as err:
            first_err = _extract_http_error(err)
            try:
                return _openai_images_endpoint(base_url, headers, model, prompt, aspect_ratio, timeout)
            except Exception:
                raise RuntimeError(first_err)
        raise RuntimeError("No image returned by model. Check that your Image Gen Model supports image output.")

    return _openai_images_endpoint(base_url, headers, model, prompt, aspect_ratio, timeout)


def _load_image_for_edit(image_path="", image_data_url=""):
    """Normalize local path or data URL into (raw_bytes, mime_type, ext, temp_path_to_cleanup, file_path)."""
    temp_path = ""
    if image_path and os.path.isfile(image_path):
        with open(image_path, "rb") as f:
            raw = f.read()
        ext = os.path.splitext(image_path)[1].lstrip(".").lower() or "png"
        if ext == "jpeg":
            ext = "jpg"
        mime = "image/jpeg" if ext == "jpg" else ("image/webp" if ext == "webp" else "image/png")
        return raw, mime, ext, "", image_path

    if image_data_url and image_data_url.startswith("data:image/") and "," in image_data_url:
        hdr, b64 = image_data_url.split(",", 1)
        mime = hdr.split(";")[0].replace("data:", "").strip() or "image/png"
        ext = "jpg" if ("jpeg" in mime or "jpg" in mime) else ("webp" if "webp" in mime else "png")
        raw = base64.b64decode(b64)
        fd, temp_path = tempfile.mkstemp(prefix="blendpal_edit_in_", suffix=f".{ext}")
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        return raw, mime, ext, temp_path, temp_path

    raise RuntimeError("No valid input image provided for AI image editing.")


def _edit_image_antigravity(custom_path, image_path, prompt, aspect_ratio="AUTO", timeout=180, usage_out=None, cancel_event=None):
    """Edit an existing local image via Antigravity CLI's built-in `image-generator` subagent."""
    exe = resolve_cli_binary("ANTIGRAVITY_CLI", custom_path)
    if not exe:
        raise RuntimeError("Antigravity CLI (agy) not found. Install it or set its path in HoudiPal Settings.")

    ar_note = f" Preserve exact aspect ratio ({aspect_ratio})." if (aspect_ratio and aspect_ratio != "AUTO") else " Preserve the exact aspect ratio and framing of the input image."
    full_prompt = (
        f"Edit the existing image file at `{image_path}` using your built-in image-generator subagent with this brief: {prompt}.{ar_note} "
        "Do NOT run any shell commands or MCP tools (such as Canva or Flow). "
        "Launch invoke_subagent with TypeName='image-generator', pass the exact input image path and instructions in its Prompt, "
        "stop calling tools and wait for it to finish, then reply with the exact absolute file path to the saved edited image."
    )
    cmd = [
        exe,
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--disable-slash-commands",
        "--model", "gemini-4-neon-medium",
    ]
    stdin_payload = json.dumps({"event": "user", "message": {"content": full_prompt}}) + "\n"
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_subprocess_creationflags(),
        startupinfo=_subprocess_startupinfo(),
            env=_clean_cli_env(),
    )
    try:
        try:
            proc.stdin.write(stdin_payload)
            proc.stdin.close()
        except Exception:
            pass

        conv_id = ""
        response_txt = ""
        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                raise RuntimeError("Image edit cancelled.")
            line = raw_line.strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except Exception:
                continue
            if not isinstance(evt, dict):
                continue
            ev_name = evt.get("event", "")
            if ev_name == "init" and evt.get("conversation_id"):
                conv_id = str(evt.get("conversation_id"))
            elif ev_name == "result":
                res = evt.get("result") or {}
                if isinstance(res, dict):
                    if res.get("conversation_id"):
                        conv_id = str(res.get("conversation_id"))
                    status = str(res.get("status") or "")
                    if status and status != "SUCCESS":
                        raise RuntimeError(_friendly_cli_error("ANTIGRAVITY_CLI", str(res.get("error") or f"Antigravity image edit failed ({status})")))
                    if isinstance(res.get("usage"), dict):
                        _record_usage_into(usage_out, res["usage"], model="antigravity-image-generator")
                    if usage_out is not None:
                        usage_out["cost"] = 0.0
                    response_txt = str(res.get("response") or "")

        stderr_txt = ""
        try:
            proc.wait(timeout=15)
            stderr_txt = (proc.stderr.read() or "").strip()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    norm_in = os.path.normcase(os.path.abspath(image_path))
    found_path = ""
    for m in re.finditer(r"([A-Za-z]:[\\/][^\s`\"'<>|()]+?\.(?:png|jpe?g|webp)|/[^\s`\"'<>|()]+?\.(?:png|jpe?g|webp))", response_txt, re.IGNORECASE):
        cand = m.group(1).strip()
        if os.path.isfile(cand) and os.path.normcase(os.path.abspath(cand)) != norm_in:
            found_path = cand
            break

    if not found_path and conv_id:
        brain_dir = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "brain", conv_id)
        if os.path.isdir(brain_dir):
            best = []
            for fn in os.listdir(brain_dir):
                if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    fp = os.path.join(brain_dir, fn)
                    if os.path.isfile(fp) and os.path.normcase(os.path.abspath(fp)) != norm_in:
                        best.append((os.path.getmtime(fp), fp))
            if best:
                best.sort(reverse=True)
                found_path = best[0][1]

    if not found_path:
        err_hint = (stderr_txt or response_txt or "").strip()[:220]
        raise RuntimeError(_friendly_cli_error("ANTIGRAVITY_CLI", f"Antigravity CLI did not produce an edited image file — check your Antigravity quota limit or try a backup Image Generator in Preferences. {err_hint}"))

    with open(found_path, "rb") as f:
        img_bytes = f.read()
    ext = os.path.splitext(found_path)[1].lstrip(".").lower() or "png"
    if ext == "jpeg":
        ext = "jpg"
    if usage_out is not None and "model" not in usage_out:
        usage_out["model"] = "antigravity-image-generator"
        usage_out["cost"] = 0.0
    return img_bytes, ext


def _gemini_native_edit_image(api_key, model, raw_bytes, mime, prompt, aspect_ratio="AUTO", timeout=150, usage_out=None):
    """Edit an image via Google AI Studio's native Gemini :generateContent endpoint (inlineData + prompt -> IMAGE)."""
    mid = model.strip()
    if mid.startswith("models/"):
        mid = mid[len("models/"):]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{mid}:generateContent?key={api_key.strip()}"
    gen_cfg = {"responseModalities": ["IMAGE", "TEXT"]}
    if aspect_ratio and aspect_ratio != "AUTO":
        gen_cfg["imageConfig"] = {"aspectRatio": aspect_ratio}
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    payload = {
        "contents": [{
            "parts": [
                {"inlineData": {"mimeType": mime, "data": b64}},
                {"text": prompt},
            ]
        }],
        "generationConfig": gen_cfg,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as err:
        raise RuntimeError(_extract_http_error(err))

    um = data.get("usageMetadata")
    if isinstance(um, dict) and usage_out is not None:
        _record_usage_into(
            usage_out,
            {
                "prompt_tokens": um.get("promptTokenCount", 0),
                "completion_tokens": um.get("candidatesTokenCount", 0),
                "total_tokens": um.get("totalTokenCount", 0),
            },
            model=mid,
        )

    for cand in (data.get("candidates") or []):
        parts = ((cand.get("content") or {}).get("parts") or []) if isinstance(cand, dict) else []
        for part in parts:
            if not isinstance(part, dict):
                continue
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                out_mime = str(inline.get("mimeType") or inline.get("mime_type") or "image/png").lower()
                ext = "jpg" if ("jpeg" in out_mime or "jpg" in out_mime) else ("webp" if "webp" in out_mime else "png")
                return base64.b64decode(inline["data"]), ext
    raise RuntimeError("No edited image returned by Gemini model. Use a Gemini image model (e.g. gemini-3.1-flash-lite-image).")


def _openai_images_edit_endpoint(base_url, headers, model, raw_bytes, mime, ext, prompt, timeout=150):
    """Edit an image via OpenAI-compatible multipart /images/edits endpoint (e.g. gpt-image-1)."""
    boundary = "----BlendPalMultipartBoundary7MA4YWxkTrZu0gW"
    parts = []

    def _add_field(name, value):
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )

    _add_field("model", model.strip())
    _add_field("prompt", prompt)
    _add_field("n", "1")
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="input.{ext}"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8")
        + raw_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req_headers = dict(headers)
    req_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    url = base_url.rstrip("/") + "/images/edits"
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as err:
        raise RuntimeError(_extract_http_error(err))

    items = data.get("data") or []
    if not items:
        raise RuntimeError("No edited image data returned")
    first = items[0]
    if "b64_json" in first and first["b64_json"]:
        return base64.b64decode(first["b64_json"]), "png"
    if "url" in first and first["url"]:
        return _download_url_bytes(first["url"], timeout=timeout)
    raise RuntimeError("Image edit response contained neither b64_json nor url")


def edit_image(
    provider,
    base_url,
    api_key,
    model,
    prompt,
    image_path="",
    image_data_url="",
    aspect_ratio="AUTO",
    timeout=150,
    usage_out=None,
    cancel_event=None,
):
    """Edit an existing image with AI (Antigravity CLI, Gemini API, OpenRouter, or OpenAI)."""
    raw_bytes, mime, ext, temp_path, disk_path = _load_image_for_edit(image_path=image_path, image_data_url=image_data_url)
    try:
        if provider == "ANTIGRAVITY_CLI":
            return _edit_image_antigravity(
                custom_path=base_url,
                image_path=disk_path,
                prompt=prompt,
                aspect_ratio=aspect_ratio,
                timeout=max(180, timeout),
                usage_out=usage_out,
                cancel_event=cancel_event,
            )
        if provider == "CODEX_CLI":
            return _generate_image_codex(
                custom_path=base_url,
                prompt=prompt,
                aspect_ratio=aspect_ratio,
                timeout=max(180, timeout),
                usage_out=usage_out,
                cancel_event=cancel_event,
                reference_image_path=disk_path,
            )
        if is_cli_provider(provider):
            raise RuntimeError("This CLI provider does not support AI image editing. Pick a backup Image Generator (Antigravity, Codex, OpenRouter, OpenAI, or Gemini) in BlendPal Preferences.")
        if provider == "ANTHROPIC":
            raise RuntimeError("Anthropic does not offer native image editing. Pick a backup Image Generator (Antigravity, Codex, OpenRouter, OpenAI, or Gemini) in BlendPal Preferences.")
        if provider == "GEMINI":
            return _gemini_native_edit_image(
                api_key=api_key,
                model=model,
                raw_bytes=raw_bytes,
                mime=mime,
                prompt=prompt,
                aspect_ratio=aspect_ratio,
                timeout=timeout,
                usage_out=usage_out,
            )

        headers = _build_headers(provider, api_key)
        if provider == "OPENROUTER":
            data_url = f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}"
            url = base_url.rstrip("/") + "/chat/completions"
            payload = {
                "model": model.strip(),
                "modalities": ["image", "text"],
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }],
                "usage": {"include": True},
            }
            if aspect_ratio and aspect_ratio != "AUTO":
                payload["image_config"] = {"aspect_ratio": aspect_ratio}
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as err:
                raise RuntimeError(_extract_http_error(err))
            if isinstance(data.get("usage"), dict):
                _record_usage_into(usage_out, data["usage"], model=model)
            img_bytes, out_ext = _extract_image_from_chat_response(data)
            if img_bytes:
                return img_bytes, out_ext
            raise RuntimeError("No edited image returned by OpenRouter model. Use a multimodal image model like google/gemini-3.1-flash-lite-image.")

        return _openai_images_edit_endpoint(base_url, headers, model, raw_bytes, mime, ext, prompt, timeout=timeout)
    finally:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass


def _openai_images_endpoint(base_url, headers, model, prompt, aspect_ratio, timeout):
    size_map = {
        "1:1": "1024x1024",
        "16:9": "1536x1024",
        "9:16": "1024x1536",
        "4:3": "1024x1024",
        "AUTO": "1024x1024",
    }
    url = base_url.rstrip("/") + "/images/generations"
    payload = {
        "model": model.strip(),
        "prompt": prompt,
        "size": size_map.get(aspect_ratio, "1024x1024"),
        "n": 1,
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as err:
        raise RuntimeError(_extract_http_error(err))

    items = data.get("data") or []
    if not items:
        raise RuntimeError("No image data returned")
    first = items[0]
    if "b64_json" in first and first["b64_json"]:
        return base64.b64decode(first["b64_json"]), "png"
    if "url" in first and first["url"]:
        return _download_url_bytes(first["url"], timeout=timeout)
    raise RuntimeError("Image response contained neither b64_json nor url")


def _extract_image_from_chat_response(data):
    choices = data.get("choices") or []
    if not choices:
        return None, None
    msg = choices[0].get("message") or {}
    for img_item in msg.get("images") or []:
        url = None
        if isinstance(img_item, dict):
            iu = img_item.get("image_url")
            if isinstance(iu, dict):
                url = iu.get("url")
            elif isinstance(iu, str):
                url = iu
            elif isinstance(img_item.get("url"), str):
                url = img_item["url"]
        if url:
            return _decode_data_or_http_url(url)

    content = msg.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                iu = part.get("image_url")
                url = iu.get("url") if isinstance(iu, dict) else iu
                if url:
                    return _decode_data_or_http_url(url)
    if isinstance(content, str):
        m = re.search(r"(data:image/[a-zA-Z0-9+.-]+;base64,[A-Za-z0-9+/=]+)", content)
        if m:
            return _decode_data_or_http_url(m.group(1))
    return None, None


def _decode_data_or_http_url(url):
    if url.startswith("data:image/"):
        header, b64_data = url.split(",", 1)
        ext = "png"
        if "jpeg" in header or "jpg" in header:
            ext = "jpg"
        elif "webp" in header:
            ext = "webp"
        return base64.b64decode(b64_data), ext
    return _download_url_bytes(url)


def _download_url_bytes(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "HoudiPal/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        ct = resp.headers.get("Content-Type", "").lower()
    ext = "jpg" if "jpeg" in ct or "jpg" in ct else "png"
    return raw, ext
