"""HoudiPal — Native PySide6 AI Co-Pilot for SideFX Houdini."""

import importlib

__version__ = "0.2.0"
APP_NAME = "HoudiPal"


def reload_modules():
    """Hot-reload all HoudiPal Python modules in dependency order."""
    import sys

    root_mod = sys.modules.get("houdipal")
    if root_mod is not None:
        importlib.reload(root_mod)

    module_names = (
        "houdipal.config",
        "houdipal.chat_history",
        "houdipal.api_client",
        "houdipal.prompts",
        "houdipal.context_hou",
        "houdipal.executor",
        "houdipal.fx_starters",
        "houdipal.ui_panel",
    )
    for name in module_names:
        mod = importlib.import_module(name)
        importlib.reload(mod)

    try:
        import hou  # type: ignore

        if hou.isUIAvailable():
            hou.ui.setStatusMessage(f"{APP_NAME} v{__version__} modules reloaded.")
    except Exception:
        pass


def open_floating_panel():
    """Open or focus the HoudiPal Python Panel in a floating Houdini pane."""
    try:
        import hou  # type: ignore

        if hou.isUIAvailable():
            desktop = hou.ui.curDesktop()
            # Check if a floating or docked PythonPanel already shows houdipal_panel
            for pane in desktop.paneTabs():
                if pane.type() == hou.paneTabType.PythonPanel:
                    try:
                        iface = pane.activeInterface()
                        if iface is not None and iface.name() == "houdipal_panel":
                            pane.setIsCurrentTab()
                            return pane
                    except Exception:
                        pass

            tab = desktop.createFloatingPaneTab(
                hou.paneTabType.PythonPanel,
                size=(520, 780),
            )
            if tab is not None:
                tab.showToolbar(False)
                tab.setActiveInterface(hou.pypanel.interfaceByName("houdipal_panel"))
                return tab
    except Exception:
        pass

    # Standalone Qt fallback if PythonPanel registration is unavailable
    from PySide6 import QtCore  # type: ignore
    from houdipal.ui_panel import HoudiPalPanel

    win = HoudiPalPanel()
    win.setWindowTitle(f"{APP_NAME} v{__version__}")
    win.setWindowFlags(win.windowFlags() | QtCore.Qt.Window)
    win.resize(520, 780)
    win.show()
    return win
