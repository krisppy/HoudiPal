"""Read-only Houdini scene context collector and Scene Viewer screenshot helper."""

import os
import tempfile


def get_selected_node_paths():
    """Return a list of paths for currently selected Houdini nodes."""
    try:
        import hou  # type: ignore

        return [n.path() for n in hou.selectedNodes()]
    except Exception:
        return []


def collect_scene_context(max_nodes=40):
    """Collect a compact, safe text summary of the open Houdini scene."""
    try:
        import hou  # type: ignore
    except ImportError:
        return "Houdini (`hou`) module is not available."

    lines = []
    try:
        ver = hou.applicationVersionString()
        lic = hou.licenseCategory().name()
        hip_path = hou.hipFile.basename()
        fps = hou.fps()
        f_start, f_end = hou.playbar.frameRange()
        cur_frame = hou.frame()
        lines.append(
            f"Houdini {ver} ({lic}) | HIP: {hip_path} | FPS: {fps:g} | "
            f"Range: {int(f_start)}-{int(f_end)} (Current: {cur_frame:g})"
        )
    except Exception:
        pass

    try:
        obj = hou.node("/obj")
        if obj is not None:
            children = obj.children()
            lines.append(f"/obj nodes ({len(children)} total):")
            for child in children[:max_nodes]:
                tname = child.type().name()
                sub_count = len(child.children())
                lines.append(f"  - {child.path()} [{tname}, {sub_count} children]")
            if len(children) > max_nodes:
                lines.append(f"  ... (+{len(children) - max_nodes} more)")
    except Exception:
        pass

    try:
        sel = hou.selectedNodes()
        if sel:
            lines.append(f"Selected nodes ({len(sel)}):")
            for node in sel[:15]:
                info = f"  * {node.path()} [{node.type().name()}]"
                try:
                    if node.type().category().name() == "Sop":
                        geo = node.geometry()
                        if geo is not None:
                            pts = len(geo.points())
                            prims = len(geo.prims())
                            vols = sum(1 for p in geo.prims() if p.type() in (hou.primType.Volume, hou.primType.VDB))
                            extra = f", {vols} vols" if vols else ""
                            info += f" ({pts} pts, {prims} prims{extra})"
                except Exception:
                    pass
                lines.append(info)
        else:
            lines.append("Selected nodes: (none)")
    except Exception:
        pass

    return "\n".join(lines)


def capture_viewport_png():
    """Capture the active Houdini Scene Viewer to a temporary PNG file.

    Returns:
        (png_path: str, error_msg: str)
    """
    try:
        import hou  # type: ignore

        if not hou.isUIAvailable():
            return "", "Houdini UI is not available."

        desktop = hou.ui.curDesktop()
        viewer = desktop.paneTabOfType(hou.paneTabType.SceneViewer)
        if viewer is None:
            return "", "No active Scene Viewer pane found."

        out_path = os.path.join(tempfile.gettempdir(), "houdipal_viewport.png")
        try:
            settings = viewer.flipbookSettings().stash()
            cur_frame = int(hou.frame())
            settings.frameRange((cur_frame, cur_frame))
            settings.output(out_path)
            settings.outputToMPlay(False)
            settings.useResolution(True)
            settings.resolution((1280, 720))
            viewer.flipbook(viewer.curViewport(), settings)
            if os.path.isfile(out_path):
                return out_path, ""
        except Exception as flip_err:
            # Fallback to Qt screen grab of the main Houdini window
            try:
                from PySide6 import QtWidgets  # type: ignore

                main_win = hou.qt.mainWindow()
                if main_win is not None:
                    pixmap = main_win.grab()
                    if pixmap.save(out_path, "PNG") and os.path.isfile(out_path):
                        return out_path, ""
            except Exception:
                pass
            return "", f"Viewport capture failed: {flip_err}"

        return "", "Viewport capture produced no output file."
    except Exception as exc:
        return "", str(exc)
