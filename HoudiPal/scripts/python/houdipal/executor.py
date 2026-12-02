"""Safe, undoable Python script executor for HoudiPal inside Houdini."""

import contextlib
import io
import re
import traceback

_PYTHON_FENCE_RE = re.compile(
    r"```(?:python|py)\s*\n(.*?)```",
    re.DOTALL | re.IGNORECASE,
)


def extract_all_python_blocks(markdown_text):
    """Return a list of all fenced ```python ... ``` code blocks from an AI response."""
    if not markdown_text:
        return []
    return [m.strip() for m in _PYTHON_FENCE_RE.findall(markdown_text) if m.strip()]


def extract_last_python_block(markdown_text):
    """Return the last fenced ```python ... ``` code block from an AI response, or ''."""
    blocks = extract_all_python_blocks(markdown_text)
    return blocks[-1] if blocks else ""


def _resolve_pwd(hou):
    """Return the active Network Editor path node, or /obj."""
    try:
        if hou.isUIAvailable():
            desktop = hou.ui.curDesktop()
            net = desktop.paneTabOfType(hou.paneTabType.NetworkEditor)
            if net is not None:
                pwd = net.pwd()
                if pwd is not None:
                    return pwd
    except Exception:
        pass
    return hou.node("/obj")


def execute_houdini_script(code):
    """Execute a Python snippet in Houdini with hou.undos.group() and stdout/traceback capture.

    Must be called on Houdini's main thread.

    Returns:
        (ok: bool, output_text: str, traceback_text: str)
    """
    if not code or not code.strip():
        return False, "", "No Python code to execute."

    try:
        import hou  # type: ignore
    except ImportError:
        hou = None

    exec_globals = {
        "__name__": "__main__",
        "__builtins__": __builtins__,
    }
    if hou is not None:
        exec_globals["hou"] = hou
        try:
            exec_globals["sel"] = hou.selectedNodes()
        except Exception:
            exec_globals["sel"] = ()
        try:
            exec_globals["pwd"] = _resolve_pwd(hou)
        except Exception:
            exec_globals["pwd"] = None

    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()

    ok = True
    tb_text = ""
    try:
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            compiled = compile(code, "<houdipal_ai_script>", "exec")
            if hou is not None and hasattr(hou, "undos"):
                with hou.undos.group("HoudiPal AI Script"):
                    exec(compiled, exec_globals, exec_globals)
            else:
                exec(compiled, exec_globals, exec_globals)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:
        ok = False
        tb_text = traceback.format_exc()

    out_parts = []
    if stdout_buf.getvalue().strip():
        out_parts.append(stdout_buf.getvalue().strip())
    if stderr_buf.getvalue().strip():
        out_parts.append("[stderr]\n" + stderr_buf.getvalue().strip())

    return ok, "\n".join(out_parts), tb_text
