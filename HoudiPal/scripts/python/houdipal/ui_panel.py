"""Native PySide6 Python Panel UI for HoudiPal (Houdini 20.5 - 22.0+)."""

from datetime import datetime
import html
import os
import re
import threading

from PySide6 import QtCore, QtGui, QtWidgets  # type: ignore

from houdipal import __version__
from houdipal.api_client import (
    CLI_MODELS_CATALOG,
    chat_completion_stream,
    fetch_antigravity_usage,
    fetch_models,
    fetch_openrouter_credits,
    is_cli_provider,
)
from houdipal.chat_history import (
    delete_chat,
    format_timestamp_short,
    get_chats_dir,
    list_chats,
    load_chat,
    new_chat,
    rename_chat,
    save_chat,
)
from houdipal.config import (
    PROVIDERS,
    PROVIDER_DEFAULTS,
    get_active_persona_tag,
    get_active_provider_settings,
    get_model_for_task,
    get_provider_models,
    load_config,
    save_config,
)
from houdipal.context_hou import (
    capture_viewport_png,
    collect_scene_context,
    get_selected_node_paths,
)
from houdipal.executor import execute_houdini_script
from houdipal.fx_starters import FX_STARTERS, run_fx_starter
from houdipal.prompts import (
    FX_IDEA_CATEGORIES,
    SCRIPT_HANDOFF_TOKEN,
    build_fx_ideas_messages,
    build_system_message,
    is_script_handoff,
    parse_fx_ideas,
)

# Semantic accents & subtle translucent tints (inherits Houdini's native Qt theme)
BG_CODE = "rgba(0, 0, 0, 0.30)"
CYAN = "#46DCEB"
AMBER = "#FF9636"
TEXT_PRIMARY = "#E6EDF3"
TEXT_SECONDARY = "#9BA7B4"
SUCCESS_FG = "#5CE0A0"
ERROR_FG = "#FF8B73"

_FENCE_LINE_RE = re.compile(r"^\s*```([A-Za-z0-9_+-]*)\s*$")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_HEADING_RE = re.compile(r"^\s*#{1,4}\s+(.+)$")
_HR_RE = re.compile(r"^\s*-{3,}\s*$")


def _ui_scale():
    """Return Houdini's global UI scale factor (clamped 1.0..3.0, fallback 1.0)."""
    try:
        import hou  # type: ignore

        if hasattr(hou, "ui") and hasattr(hou.ui, "globalScaleFactor"):
            val = float(hou.ui.globalScaleFactor())
            return max(1.0, min(3.0, val))
    except Exception:
        pass
    return 1.0


def _scaled_px(base_px):
    """Scale a pixel size by Houdini's global UI scale factor."""
    return max(8, int(round(float(base_px) * _ui_scale())))


def _markdown_to_html(text):
    """Convert basic markdown (headings, hr, **bold**, `code`, newlines) to escaped Qt RichText HTML."""
    out_lines = []
    for raw_line in (text or "").splitlines():
        if _HR_RE.match(raw_line):
            out_lines.append('<hr style="border:0;border-top:1px solid rgba(255,255,255,0.14);margin:6px 0;">')
            continue
        hm = _HEADING_RE.match(raw_line)
        if hm:
            h_esc = html.escape(hm.group(1).strip())
            h_esc = _INLINE_CODE_RE.sub(
                f'<code style="background-color:{BG_CODE};color:{CYAN};padding:1px 4px;border-radius:3px;">\\1</code>',
                h_esc,
            )
            h_esc = _BOLD_RE.sub(r"<b>\1</b>", h_esc)
            out_lines.append(f'<div style="color:{CYAN};font-weight:700;margin-top:4px;">{h_esc}</div>')
            continue
        escaped = html.escape(raw_line)
        escaped = _INLINE_CODE_RE.sub(
            f'<code style="background-color:{BG_CODE};color:{CYAN};padding:1px 4px;border-radius:3px;">\\1</code>',
            escaped,
        )
        escaped = _BOLD_RE.sub(r"<b>\1</b>", escaped)
        out_lines.append(escaped)
    return "<br>".join(out_lines)


def _fmt_bucket_label(prefix, frac, reset_str=""):
    """Format a 5h / Weekly quota bar label."""
    if not isinstance(frac, (int, float)) or frac < 0.0:
        return f"{prefix} —"
    pct = int(round(max(0.0, min(1.0, float(frac))) * 100))
    if reset_str:
        return f"{prefix} {pct}% ({reset_str})"
    return f"{prefix} {pct}%"


class QuotaBarWidget(QtWidgets.QWidget):
    """Dual visual progress bar (5h + Weekly) mirroring CinePal's Antigravity / OpenRouter meter."""

    def __init__(self, left_prefix="5h", right_prefix="Wk", parent=None):
        super().__init__(parent)
        self.left_prefix = left_prefix
        self.right_prefix = right_prefix
        self.left_frac = -1.0
        self.left_label = f"{left_prefix} —"
        self.right_frac = -1.0
        self.right_label = f"{right_prefix} —"
        self.setFixedHeight(_scaled_px(20))
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

    def set_values(self, f5, r5, fw, rw, left_prefix=None, right_prefix=None):
        lp = left_prefix or self.left_prefix
        rp = right_prefix or self.right_prefix
        self.left_frac = float(f5) if isinstance(f5, (int, float)) else -1.0
        self.left_label = _fmt_bucket_label(lp, self.left_frac, r5)
        self.right_frac = float(fw) if isinstance(fw, (int, float)) else -1.0
        self.right_label = _fmt_bucket_label(rp, self.right_frac, rw)
        self.update()

    def set_single_banner(self, text, frac=1.0):
        self.left_frac = float(frac) if isinstance(frac, (int, float)) else 1.0
        self.left_label = str(text or "—")
        self.right_frac = -1.0
        self.right_label = ""
        self.update()

    def clear_values(self, placeholder="—"):
        self.left_frac = -1.0
        self.left_label = placeholder
        self.right_frac = -1.0
        self.right_label = placeholder
        self.update()

    @staticmethod
    def _fill_color(frac):
        if frac < 0.12:
            return QtGui.QColor(184, 56, 56)
        if frac < 0.25:
            return QtGui.QColor(189, 122, 36)
        return QtGui.QColor(28, 107, 158)

    def _draw_segment(self, painter, rect, frac, label, font):
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(38, 38, 41))
        painter.drawRoundedRect(rect, 3, 3)

        if frac >= 0.0:
            clamped = max(0.0, min(1.0, float(frac)))
            fill_w = int(round((rect.width() - 2) * clamped))
            if fill_w > 0:
                fill_rect = QtCore.QRect(rect.x() + 1, rect.y() + 1, fill_w, rect.height() - 2)
                painter.setBrush(self._fill_color(clamped))
                painter.drawRoundedRect(fill_rect, 2, 2)

        painter.setPen(QtGui.QPen(QtGui.QColor(78, 78, 86), 1))
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0, 0, -1, -1), 3, 3)

        painter.setFont(font)
        painter.setPen(QtGui.QColor(244, 244, 247))
        painter.drawText(rect, QtCore.Qt.AlignCenter, label)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        font = QtGui.QFont(self.font())
        font.setPixelSize(_scaled_px(10))
        font.setBold(True)

        w = self.width()
        h = self.height()
        if self.right_label:
            gap = _scaled_px(4)
            half_w = max(20, (w - gap) // 2)
            left_rect = QtCore.QRect(0, 0, half_w, h)
            right_rect = QtCore.QRect(half_w + gap, 0, w - (half_w + gap), h)
            self._draw_segment(painter, left_rect, self.left_frac, self.left_label, font)
            self._draw_segment(painter, right_rect, self.right_frac, self.right_label, font)
        else:
            self._draw_segment(painter, QtCore.QRect(0, 0, w, h), self.left_frac, self.left_label, font)
        painter.end()


def _split_markdown_blocks(text):
    """Split markdown into [('text', str) | ('code', lang, str), ...]."""
    if not text:
        return []
    blocks = []
    in_code = False
    code_lang = ""
    buf = []

    def _flush():
        if not buf:
            return
        if in_code:
            code = "\n".join(buf).strip("\n")
            if code:
                blocks.append(("code", code_lang, code))
        else:
            txt = "\n".join(buf).strip()
            if txt:
                blocks.append(("text", txt))

    for line in str(text).splitlines():
        m = _FENCE_LINE_RE.match(line)
        if m:
            _flush()
            buf = []
            if not in_code:
                in_code = True
                code_lang = (m.group(1) or "").strip().lower()
            else:
                in_code = False
                code_lang = ""
            continue
        buf.append(line)

    _flush()
    return blocks


class _ChatSignals(QtCore.QObject):
    chunk_received = QtCore.Signal(str)
    finished = QtCore.Signal(str, str, str, str)  # full_text, role_label, model_name, route_mode
    error = QtCore.Signal(str)
    quota_loaded = QtCore.Signal(dict)


class _SettingsSignals(QtCore.QObject):
    models_loaded = QtCore.Signal(list, str)
    quota_loaded = QtCore.Signal(dict)


class _IdeasSignals(QtCore.QObject):
    ideas_loaded = QtCore.Signal(list, str)


class CodeBlockWidget(QtWidgets.QFrame):
    """Dark-slate code box with Copy and optional Run in Houdini button for Python blocks."""

    def __init__(self, code, on_run_cb=None, font_size=13, lang="python", parent=None):
        super().__init__(parent)
        self.code = code
        self.on_run_cb = on_run_cb
        lang_low = str(lang or "").strip().lower()
        if lang_low in ("python", "py"):
            badge_label = "PYTHON"
            is_runnable = True
        elif lang_low in ("vex", "c", "cpp", "vfl"):
            badge_label = "VEX"
            is_runnable = False
        elif not lang_low:
            is_runnable = ("import hou" in code) or ("hou." in code)
            badge_label = "PYTHON" if is_runnable else "CODE"
        else:
            badge_label = lang_low.upper()
            is_runnable = False

        self.setStyleSheet(
            f"CodeBlockWidget {{ background-color: {BG_CODE}; border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 4px; }}"
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)

        header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        lbl = QtWidgets.QLabel(badge_label)
        lbl.setStyleSheet(
            f"color: {CYAN}; font-size: {_scaled_px(10)}px; font-weight: 700; letter-spacing: 1px; background: transparent;"
        )
        header.addWidget(lbl)
        header.addStretch(1)

        copy_btn = QtWidgets.QPushButton("Copy")
        copy_btn.setFixedHeight(_scaled_px(22))
        copy_btn.clicked.connect(self._copy_code)
        header.addWidget(copy_btn)

        if on_run_cb is not None and is_runnable:
            run_btn = QtWidgets.QPushButton("Run in Houdini")
            run_btn.setObjectName("PrimaryBtn")
            run_btn.setFixedHeight(_scaled_px(22))
            run_btn.clicked.connect(lambda: self.on_run_cb(self.code))
            header.addWidget(run_btn)

        layout.addLayout(header)

        code_lbl = QtWidgets.QLabel(code)
        code_lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        code_lbl.setWordWrap(True)
        mono = QtGui.QFont("Consolas")
        mono.setPixelSize(_scaled_px(max(11, font_size - 1)))
        mono.setStyleHint(QtGui.QFont.Monospace)
        code_lbl.setFont(mono)
        code_lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; background: transparent;")
        layout.addWidget(code_lbl)

    def _copy_code(self):
        QtWidgets.QApplication.clipboard().setText(self.code)


class MessageCard(QtWidgets.QFrame):
    """Single chat message card (User, Assistant, or System/Execution banner)."""

    def __init__(self, sender_label, badge_color=CYAN, is_user=False, parent=None):
        super().__init__(parent)
        bg = "rgba(90, 170, 220, 0.10)" if is_user else "rgba(255, 255, 255, 0.04)"
        border = "rgba(90, 170, 220, 0.28)" if is_user else "rgba(255, 255, 255, 0.10)"
        self.setStyleSheet(
            f"MessageCard {{ background-color: {bg}; border: 1px solid {border}; border-radius: 5px; }}"
        )
        self.root_layout = QtWidgets.QVBoxLayout(self)
        self.root_layout.setContentsMargins(10, 8, 10, 8)
        self.root_layout.setSpacing(6)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        self.badge_lbl = QtWidgets.QLabel(sender_label)
        self.badge_lbl.setStyleSheet(
            f"color: {badge_color}; font-size: {_scaled_px(10)}px; font-weight: 700; letter-spacing: 0.6px; background: transparent;"
        )
        hdr.addWidget(self.badge_lbl)
        hdr.addStretch(1)

        self.copy_msg_btn = QtWidgets.QPushButton("Copy")
        self.copy_msg_btn.setFixedHeight(_scaled_px(20))
        self.copy_msg_btn.setStyleSheet(f"font-size: {_scaled_px(10)}px; padding: 1px 7px;")
        self.copy_msg_btn.clicked.connect(self._copy_all)
        hdr.addWidget(self.copy_msg_btn)

        self.root_layout.addLayout(hdr)
        self._raw_text = ""

    def _copy_all(self):
        if self._raw_text:
            QtWidgets.QApplication.clipboard().setText(self._raw_text)

    def set_content(self, text, on_run_cb=None, font_size=13):
        self._raw_text = text or ""
        # Clear existing content widgets after header
        while self.root_layout.count() > 1:
            item = self.root_layout.takeAt(1)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        blocks = _split_markdown_blocks(self._raw_text)
        if not blocks:
            blocks = [("text", self._raw_text)]

        for blk in blocks:
            if blk[0] == "code":
                self.root_layout.addWidget(
                    CodeBlockWidget(blk[2], on_run_cb=on_run_cb, font_size=font_size, lang=blk[1], parent=self)
                )
            else:
                lbl = QtWidgets.QLabel(_markdown_to_html(blk[1]))
                lbl.setTextFormat(QtCore.Qt.RichText)
                lbl.setWordWrap(True)
                lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
                lbl.setStyleSheet(
                    f"color: {TEXT_PRIMARY}; font-size: {_scaled_px(font_size)}px; line-height: 1.4; background: transparent;"
                )
                self.root_layout.addWidget(lbl)


class SettingsDialog(QtWidgets.QDialog):
    """Provider, API key, Chat/Vision/Script model routing, quotas, and UI preferences."""

    def __init__(self, cfg, cached_meter=None, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._cached_meter = cached_meter if isinstance(cached_meter, dict) else None
        self.updated_meter = None
        self.setWindowTitle("HoudiPal Settings")
        self.resize(520, 580)

        self._signals = _SettingsSignals()
        self._signals.models_loaded.connect(self._on_models_loaded)
        self._signals.quota_loaded.connect(self._on_quota_loaded)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        form = QtWidgets.QFormLayout()
        form.setSpacing(8)

        self.cmb_provider = QtWidgets.QComboBox()
        for key, label in PROVIDERS:
            self.cmb_provider.addItem(label, key)
        cur_prov = str(cfg.get("provider") or "OPENROUTER").upper()
        idx = self.cmb_provider.findData(cur_prov)
        if idx >= 0:
            self.cmb_provider.setCurrentIndex(idx)
        self.cmb_provider.currentIndexChanged.connect(self._on_provider_changed)
        form.addRow("Provider:", self.cmb_provider)

        self.txt_api_key = QtWidgets.QLineEdit()
        self.txt_api_key.setEchoMode(QtWidgets.QLineEdit.Password)
        form.addRow("API Key / CLI Path:", self.txt_api_key)

        self.txt_base_url = QtWidgets.QLineEdit()
        form.addRow("Base URL:", self.txt_base_url)

        fetch_row = QtWidgets.QHBoxLayout()
        self.btn_fetch = QtWidgets.QPushButton("Fetch Models")
        self.btn_fetch.clicked.connect(self._fetch_models)
        self.lbl_fetch_status = QtWidgets.QLabel("")
        self.lbl_fetch_status.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        fetch_row.addWidget(self.btn_fetch)
        fetch_row.addWidget(self.lbl_fetch_status, 1)
        form.addRow("", fetch_row)

        self.cmb_chat_model = QtWidgets.QComboBox()
        self.cmb_chat_model.setEditable(True)
        form.addRow("Chat Model:", self.cmb_chat_model)

        self.cmb_vision_model = QtWidgets.QComboBox()
        self.cmb_vision_model.setEditable(True)
        self.cmb_vision_model.lineEdit().setPlaceholderText("(Optional — fallback to Chat model)")
        form.addRow("Vision Model:", self.cmb_vision_model)

        self.cmb_code_model = QtWidgets.QComboBox()
        self.cmb_code_model.setEditable(True)
        self.cmb_code_model.lineEdit().setPlaceholderText("(Optional — enables Auto <HANDOFF:SCRIPT>)")
        form.addRow("Script Model:", self.cmb_code_model)

        self.cmb_style = QtWidgets.QComboBox()
        for s_key, s_lbl in (("concise", "Concise"), ("balanced", "Balanced"), ("detailed", "Detailed")):
            self.cmb_style.addItem(s_lbl, s_key)
        s_idx = self.cmb_style.findData(str(cfg.get("response_style") or "balanced").lower())
        if s_idx >= 0:
            self.cmb_style.setCurrentIndex(s_idx)
        form.addRow("Response Style:", self.cmb_style)

        self.cmb_font = QtWidgets.QComboBox()
        for fsz in (12, 14, 16, 18, 20):
            self.cmb_font.addItem(f"{fsz} px", fsz)
        f_idx = self.cmb_font.findData(int(cfg.get("chat_font_size") or 14))
        if f_idx >= 0:
            self.cmb_font.setCurrentIndex(f_idx)
        form.addRow("Chat Font Size:", self.cmb_font)

        self.txt_custom_instructions = QtWidgets.QLineEdit()
        self.txt_custom_instructions.setPlaceholderText(
            'Optional style, tone, or rules (e.g. Always reply in "Snoop Dogg" style.)'
        )
        self.txt_custom_instructions.setText(str(cfg.get("custom_instructions") or ""))
        form.addRow("Custom Instructions:", self.txt_custom_instructions)

        self.txt_persona_tag = QtWidgets.QLineEdit()
        self.txt_persona_tag.setPlaceholderText("Optional badge label (leave blank to auto-detect)")
        self.txt_persona_tag.setText(str(cfg.get("persona_tag") or ""))
        form.addRow("Chat Persona Tag:", self.txt_persona_tag)

        # Balance / Quota section (shown for ANTIGRAVITY_CLI and OPENROUTER)
        quota_hdr_row = QtWidgets.QHBoxLayout()
        self.btn_refresh_quota = QtWidgets.QPushButton("Refresh Quota")
        self.btn_refresh_quota.clicked.connect(self._refresh_quota_or_credits)
        self.lbl_quota_status = QtWidgets.QLabel("—")
        self.lbl_quota_status.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: {_scaled_px(11)}px;")
        quota_hdr_row.addWidget(self.btn_refresh_quota)
        quota_hdr_row.addWidget(self.lbl_quota_status, 1)
        self.lbl_quota_hdr_title = QtWidgets.QLabel("Balance / Quota:")
        form.addRow(self.lbl_quota_hdr_title, quota_hdr_row)

        self._gem_bar = QuotaBarWidget("5h", "Wk")
        self._lbl_gem_title = QtWidgets.QLabel("Gemini Quota:")
        form.addRow(self._lbl_gem_title, self._gem_bar)

        self._tp_bar = QuotaBarWidget("5h", "Wk")
        self._lbl_tp_title = QtWidgets.QLabel("Claude/GPT Quota:")
        form.addRow(self._lbl_tp_title, self._tp_bar)

        root.addLayout(form)
        root.addStretch(1)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QtWidgets.QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QtWidgets.QPushButton("Save Settings")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._save_and_accept)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_save)
        root.addLayout(btn_row)

        self._active_prov_key = cur_prov
        self._load_provider_fields(cur_prov)

    def _store_current_provider_fields(self):
        prov = self._active_prov_key
        entry = self.cfg.setdefault("providers", {}).setdefault(prov, {})
        entry["api_key"] = self.txt_api_key.text().strip()
        entry["base_url"] = self.txt_base_url.text().strip()
        chat_m = self.cmb_chat_model.currentText().strip()
        entry["chat_model"] = chat_m
        entry["model"] = chat_m
        entry["vision_model"] = self.cmb_vision_model.currentText().strip()
        entry["code_model"] = self.cmb_code_model.currentText().strip()

    def _load_provider_fields(self, prov_key):
        self._active_prov_key = prov_key
        entry = self.cfg.get("providers", {}).get(prov_key, {})
        defaults = PROVIDER_DEFAULTS.get(prov_key, {"base_url": "", "model": ""})

        self.txt_api_key.setText(str(entry.get("api_key") or ""))
        if is_cli_provider(prov_key):
            self.txt_api_key.setEchoMode(QtWidgets.QLineEdit.Normal)
            self.txt_api_key.setPlaceholderText("Optional custom CLI path (leave blank for auto-detect)")
            self.txt_base_url.setEnabled(False)
        else:
            self.txt_api_key.setEchoMode(QtWidgets.QLineEdit.Password)
            self.txt_api_key.setPlaceholderText("API Key")
            self.txt_base_url.setEnabled(True)

        self.txt_base_url.setText(str(entry.get("base_url") if entry.get("base_url") is not None else defaults["base_url"]))

        models = get_provider_models(self.cfg, prov_key)
        catalog = list(CLI_MODELS_CATALOG.get(prov_key, []))
        self._populate_model_combos(catalog, models["chat"], models["vision"], models["code"])
        self._update_quota_visibility(prov_key)

    def _update_quota_visibility(self, prov_key):
        is_agy = prov_key == "ANTIGRAVITY_CLI"
        is_or = prov_key == "OPENROUTER"
        show_any = is_agy or is_or
        for w in (self.lbl_quota_hdr_title, self.btn_refresh_quota, self.lbl_quota_status):
            w.setVisible(show_any)
        self._lbl_gem_title.setText("Gemini Quota:" if is_agy else "OpenRouter Credits:")
        self._lbl_gem_title.setVisible(show_any)
        self._gem_bar.setVisible(show_any)
        self._lbl_tp_title.setVisible(is_agy)
        self._tp_bar.setVisible(is_agy)

        if not show_any:
            return
        if self._cached_meter and self._cached_meter.get("provider") == prov_key and self._cached_meter.get("ok"):
            self._apply_meter_payload(self._cached_meter)
        else:
            self.lbl_quota_status.setText("Click Refresh Quota to check")
            self._gem_bar.clear_values("—")
            self._tp_bar.clear_values("—")

    def _apply_meter_payload(self, info):
        kind = info.get("kind")
        details = info.get("details") or {}
        if kind == "antigravity":
            self.lbl_quota_status.setText("Antigravity quota updated")
            self._gem_bar.set_values(
                details.get("gemini_5h", -1.0),
                details.get("gemini_5h_reset", ""),
                details.get("gemini_weekly", -1.0),
                details.get("gemini_weekly_reset", ""),
            )
            self._tp_bar.set_values(
                details.get("thirdparty_5h", -1.0),
                details.get("thirdparty_5h_reset", ""),
                details.get("thirdparty_weekly", -1.0),
                details.get("thirdparty_weekly_reset", ""),
            )
        elif kind == "openrouter":
            summary = info.get("summary") or "—"
            self.lbl_quota_status.setText(summary)
            rem = details.get("remaining")
            tot = details.get("total_credits")
            frac = (float(rem) / float(tot)) if (isinstance(rem, (int, float)) and isinstance(tot, (int, float)) and tot > 0) else 1.0
            self._gem_bar.set_single_banner(summary, frac)

    def _refresh_quota_or_credits(self):
        self._store_current_provider_fields()
        prov = self._active_prov_key
        if prov not in ("ANTIGRAVITY_CLI", "OPENROUTER"):
            return
        entry = self.cfg.get("providers", {}).get(prov, {})
        api_key = str(entry.get("api_key") or "")
        base_url = str(entry.get("base_url") or "")
        self.btn_refresh_quota.setEnabled(False)
        self.lbl_quota_status.setText("Checking...")

        def _worker():
            try:
                if prov == "ANTIGRAVITY_CLI":
                    ok, summary, details = fetch_antigravity_usage(api_key)
                    kind = "antigravity"
                else:
                    ok, summary, details = fetch_openrouter_credits(base_url, api_key)
                    kind = "openrouter"
                self._signals.quota_loaded.emit(
                    {"provider": prov, "kind": kind, "ok": ok, "summary": summary, "details": details or {}}
                )
            except Exception as exc:
                self._signals.quota_loaded.emit({"provider": prov, "ok": False, "summary": str(exc), "details": {}})

        threading.Thread(target=_worker, daemon=True).start()

    def _on_quota_loaded(self, info):
        self.btn_refresh_quota.setEnabled(True)
        if not info or info.get("provider") != self._active_prov_key:
            return
        if info.get("ok"):
            self.updated_meter = info
            self._cached_meter = info
            self._apply_meter_payload(info)
        else:
            self.lbl_quota_status.setText(info.get("summary") or "Could not fetch quota")

    def _populate_model_combos(self, catalog, chat_val, vision_val, code_val):
        for cmb, val in (
            (self.cmb_chat_model, chat_val),
            (self.cmb_vision_model, vision_val),
            (self.cmb_code_model, code_val),
        ):
            cmb.clear()
            if cmb is not self.cmb_chat_model:
                cmb.addItem("")
            for m in catalog:
                cmb.addItem(m)
            cmb.setCurrentText(val)

    def _on_provider_changed(self):
        self._store_current_provider_fields()
        new_prov = self.cmb_provider.currentData()
        self._load_provider_fields(new_prov)

    def _fetch_models(self):
        self._store_current_provider_fields()
        prov = self._active_prov_key
        entry = self.cfg["providers"][prov]
        self.btn_fetch.setEnabled(False)
        self.lbl_fetch_status.setText("Fetching...")

        def _worker():
            try:
                ok, msg, data = fetch_models(prov, entry.get("base_url", ""), entry.get("api_key", ""))
                if not ok:
                    self._signals.models_loaded.emit([], msg or "Failed to fetch models.")
                    return
                models = (data or {}).get("chat") or []
                self._signals.models_loaded.emit(models, "")
            except Exception as exc:
                self._signals.models_loaded.emit([], str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_models_loaded(self, models, err):
        self.btn_fetch.setEnabled(True)
        if err:
            self.lbl_fetch_status.setText(f"Error: {err[:60]}")
            return
        self.lbl_fetch_status.setText(f"Loaded {len(models)} models")
        chat_v = self.cmb_chat_model.currentText().strip()
        vis_v = self.cmb_vision_model.currentText().strip()
        code_v = self.cmb_code_model.currentText().strip()
        self._populate_model_combos(models, chat_v, vis_v, code_v)

    def _save_and_accept(self):
        self._store_current_provider_fields()
        self.cfg["provider"] = self.cmb_provider.currentData()
        self.cfg["response_style"] = self.cmb_style.currentData()
        self.cfg["chat_font_size"] = int(self.cmb_font.currentData() or 13)
        self.cfg["custom_instructions"] = self.txt_custom_instructions.text().strip()
        self.cfg["persona_tag"] = self.txt_persona_tag.text().strip()
        save_config(self.cfg)
        self.accept()


class FXIdeasDialog(QtWidgets.QDialog):
    """FX Idea Roller dialog that generates 3 actionable Houdini FX ideas."""

    def __init__(self, cfg, on_pick_idea_cb, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.on_pick_idea_cb = on_pick_idea_cb
        self.setWindowTitle("HoudiPal — FX Idea Roller")
        self.resize(520, 480)

        self._signals = _IdeasSignals()
        self._signals.ideas_loaded.connect(self._on_ideas_loaded)

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(8)

        ctrl = QtWidgets.QHBoxLayout()
        self.cmb_cat = QtWidgets.QComboBox()
        for k, lbl in FX_IDEA_CATEGORIES:
            self.cmb_cat.addItem(lbl, k)
        ctrl.addWidget(self.cmb_cat, 1)

        self.chk_focus_sel = QtWidgets.QCheckBox("Focus on selected node")
        sel_paths = get_selected_node_paths()
        self.chk_focus_sel.setChecked(bool(sel_paths))
        self.chk_focus_sel.setEnabled(bool(sel_paths))
        ctrl.addWidget(self.chk_focus_sel)
        root.addLayout(ctrl)

        seed_row = QtWidgets.QHBoxLayout()
        self.txt_seed = QtWidgets.QLineEdit()
        self.txt_seed.setPlaceholderText("Optional theme or seed (e.g. 'sci-fi portal', 'concrete pillar')...")
        seed_row.addWidget(self.txt_seed, 1)

        self.btn_roll = QtWidgets.QPushButton("Roll 3 Ideas")
        self.btn_roll.setObjectName("PrimaryBtn")
        self.btn_roll.clicked.connect(self._roll_ideas)
        seed_row.addWidget(self.btn_roll)
        root.addLayout(seed_row)

        self.lbl_status = QtWidgets.QLabel("Pick a category and click Roll 3 Ideas.")
        self.lbl_status.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        root.addWidget(self.lbl_status)

        self.cards_layout = QtWidgets.QVBoxLayout()
        self.cards_layout.setSpacing(8)
        root.addLayout(self.cards_layout)
        root.addStretch(1)

    def _roll_ideas(self):
        self.btn_roll.setEnabled(False)
        self.lbl_status.setText("Rolling FX ideas...")
        while self.cards_layout.count():
            w = self.cards_layout.takeAt(0).widget()
            if w is not None:
                w.deleteLater()

        cat_label = self.cmb_cat.currentText()
        seed = self.txt_seed.text().strip()
        focus_sel = self.chk_focus_sel.isChecked()
        sel_paths = get_selected_node_paths()
        scene_ctx = collect_scene_context()
        messages = build_fx_ideas_messages(
            category_label=cat_label,
            seed_text=seed,
            scene_context_text=scene_ctx,
            selected_nodes=sel_paths,
            focus_selected=focus_sel,
        )
        provider, base_url, api_key, model, _ = get_model_for_task(self.cfg, "chat")

        def _worker():
            latest = [""]
            try:
                res_text = chat_completion_stream(
                    provider=provider,
                    base_url=base_url,
                    api_key=api_key,
                    model=model,
                    messages=messages,
                    on_chunk=lambda c: latest.__setitem__(0, c),
                )
                ideas = parse_fx_ideas(res_text or latest[0])
                if not ideas:
                    self._signals.ideas_loaded.emit([], "Could not parse AI ideas JSON. Try again.")
                else:
                    self._signals.ideas_loaded.emit(ideas, "")
            except Exception as exc:
                self._signals.ideas_loaded.emit([], str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_ideas_loaded(self, ideas, err):
        self.btn_roll.setEnabled(True)
        if err:
            self.lbl_status.setText(f"Error: {err}")
            return
        self.lbl_status.setText(f"Generated {len(ideas)} ideas — click one to build it in chat:")
        for idea in ideas:
            card = QtWidgets.QFrame()
            card.setStyleSheet(
                "QFrame { background-color: rgba(255, 255, 255, 0.04); border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 5px; }"
            )
            cl = QtWidgets.QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(4)

            title = QtWidgets.QLabel(idea["title"])
            title.setStyleSheet(f"color: {CYAN}; font-weight: 700; font-size: 13px; border: none;")
            cl.addWidget(title)

            summary = QtWidgets.QLabel(idea["summary"])
            summary.setWordWrap(True)
            summary.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px; border: none;")
            cl.addWidget(summary)

            use_btn = QtWidgets.QPushButton("Send to HoudiPal")
            use_btn.setObjectName("PrimaryBtn")
            use_btn.clicked.connect(lambda _=False, p=idea["prompt"]: self._pick(p))
            cl.addWidget(use_btn, 0, QtCore.Qt.AlignRight)

            self.cards_layout.addWidget(card)

    def _pick(self, prompt):
        self.on_pick_idea_cb(prompt)
        self.accept()


class ChatHistoryDialog(QtWidgets.QDialog):
    """Local multi-chat history switcher with search, open, rename, delete, and + New Chat."""

    def __init__(self, active_chat_id="", parent=None):
        super().__init__(parent)
        self.active_chat_id = str(active_chat_id or "")
        self.selected_chat_id = ""
        self.start_new_chat = False
        self.deleted_active_chat = False
        self._items = []

        self.setWindowTitle("HoudiPal — Chat History")
        self.resize(_scaled_px(520), _scaled_px(480))

        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(8)

        top_row = QtWidgets.QHBoxLayout()
        self.txt_search = QtWidgets.QLineEdit()
        self.txt_search.setPlaceholderText("Search saved chats by title or message...")
        self.txt_search.textChanged.connect(self._refresh_list)
        top_row.addWidget(self.txt_search, 1)

        self.btn_new = QtWidgets.QPushButton("+ New Chat")
        self.btn_new.setObjectName("PrimaryBtn")
        self.btn_new.clicked.connect(self._on_new_chat)
        top_row.addWidget(self.btn_new)
        root.addLayout(top_row)

        self.list_widget = QtWidgets.QListWidget()
        self.list_widget.setAlternatingRowColors(False)
        self.list_widget.setSpacing(2)
        self.list_widget.itemSelectionChanged.connect(self._update_buttons)
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._on_open())
        root.addWidget(self.list_widget, 1)

        btn_row = QtWidgets.QHBoxLayout()
        self.btn_open = QtWidgets.QPushButton("Open")
        self.btn_open.setObjectName("PrimaryBtn")
        self.btn_open.clicked.connect(self._on_open)
        btn_row.addWidget(self.btn_open)

        self.btn_rename = QtWidgets.QPushButton("Rename")
        self.btn_rename.clicked.connect(self._on_rename)
        btn_row.addWidget(self.btn_rename)

        self.btn_delete = QtWidgets.QPushButton("Delete")
        self.btn_delete.clicked.connect(self._on_delete)
        btn_row.addWidget(self.btn_delete)

        btn_row.addStretch(1)

        btn_close = QtWidgets.QPushButton("Close")
        btn_close.clicked.connect(self.reject)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

        self.lbl_folder = QtWidgets.QLabel(f"Local folder: {get_chats_dir()}")
        self.lbl_folder.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: {_scaled_px(10)}px;")
        self.lbl_folder.setWordWrap(True)
        root.addWidget(self.lbl_folder)

        self._refresh_list()

    def _current_entry(self):
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def _update_buttons(self):
        has_sel = self._current_entry() is not None
        self.btn_open.setEnabled(has_sel)
        self.btn_rename.setEnabled(has_sel)
        self.btn_delete.setEnabled(has_sel)

    def _refresh_list(self, select_id=None):
        target_id = select_id if select_id is not None else (
            self._current_entry()["id"] if self._current_entry() else self.active_chat_id
        )
        query = self.txt_search.text().strip()
        self._items = list_chats(query=query)
        self.list_widget.clear()

        select_row = 0 if self._items else -1
        for idx, entry in enumerate(self._items):
            is_active = entry["id"] == self.active_chat_id
            active_tag = " [Active]" if is_active else ""
            ts_str = format_timestamp_short(entry.get("updated_at", ""))
            cnt = int(entry.get("message_count") or 0)
            preview = entry.get("preview") or ""
            line1 = f"{entry['title']}{active_tag}"
            line2 = f"{ts_str} · {cnt} msg{'s' if cnt != 1 else ''}"
            if preview:
                line2 += f" · {preview}"
            item = QtWidgets.QListWidgetItem(f"{line1}\n{line2}")
            item.setData(QtCore.Qt.UserRole, entry["id"])
            if is_active:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            self.list_widget.addItem(item)
            if entry["id"] == target_id:
                select_row = idx

        if select_row >= 0:
            self.list_widget.setCurrentRow(select_row)
        self._update_buttons()

    def _on_new_chat(self):
        self.start_new_chat = True
        self.accept()

    def _on_open(self):
        entry = self._current_entry()
        if not entry:
            return
        self.selected_chat_id = entry["id"]
        self.accept()

    def _on_rename(self):
        entry = self._current_entry()
        if not entry:
            return
        new_title, ok = QtWidgets.QInputDialog.getText(
            self,
            "Rename Chat",
            "Chat title:",
            QtWidgets.QLineEdit.Normal,
            entry["title"],
        )
        if ok and new_title.strip():
            rename_chat(entry["id"], new_title.strip())
            self._refresh_list(select_id=entry["id"])

    def _on_delete(self):
        entry = self._current_entry()
        if not entry:
            return
        ans = QtWidgets.QMessageBox.question(
            self,
            "Delete Chat",
            f"Delete saved chat \"{entry['title']}\"?",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if ans != QtWidgets.QMessageBox.Yes:
            return
        if delete_chat(entry["id"]):
            if entry["id"] == self.active_chat_id:
                self.deleted_active_chat = True
            self._refresh_list(select_id="")


class HoudiPalPanel(QtWidgets.QWidget):
    """Main dockable PySide6 AI Co-Pilot panel for SideFX Houdini."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = load_config()
        self._active_chat = new_chat()
        self._chat_persisted = False
        self.history = []  # [{"role": "user"|"assistant", "content": str, "meta": str, "kind": str, "timestamp": str}]
        self._busy = False
        self._stop_event = None
        self._stream_card = None
        self._stream_label = None
        self._stream_buffer = []
        self._cached_meter = None

        self._signals = _ChatSignals()
        self._signals.chunk_received.connect(self._on_stream_chunk)
        self._signals.finished.connect(self._on_stream_finished)
        self._signals.error.connect(self._on_stream_error)
        self._signals.quota_loaded.connect(self._on_quota_loaded)

        self._build_ui()
        self._restore_last_chat()
        self._refresh_header()
        self._refresh_quota()

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Header Bar
        hdr_frame = QtWidgets.QFrame()
        hdr_layout = QtWidgets.QVBoxLayout(hdr_frame)
        hdr_layout.setContentsMargins(8, 6, 8, 6)
        hdr_layout.setSpacing(5)

        top_row = QtWidgets.QHBoxLayout()
        title_lbl = QtWidgets.QLabel(f"HoudiPal v{__version__}")
        title_lbl.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-size: {_scaled_px(13)}px; font-weight: 700; background: transparent;"
        )
        top_row.addWidget(title_lbl)

        self.lbl_provider = QtWidgets.QLabel("")
        self.lbl_provider.setStyleSheet(f"color: {CYAN}; font-size: {_scaled_px(11)}px; background: transparent;")
        top_row.addWidget(self.lbl_provider, 1)
        hdr_layout.addLayout(top_row)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(5)

        self.btn_new_chat = QtWidgets.QPushButton("+ New")
        self.btn_new_chat.setToolTip("Start a new chat (current chat is saved in History)")
        self.btn_new_chat.clicked.connect(self._start_new_chat)
        btn_row.addWidget(self.btn_new_chat)

        self.btn_history = QtWidgets.QPushButton("History")
        self.btn_history.setToolTip("Browse, search, rename, or delete saved chats")
        self.btn_history.clicked.connect(self._open_history)
        btn_row.addWidget(self.btn_history)

        self.btn_starters = QtWidgets.QPushButton("FX Starters ▾")
        self.btn_starters.setObjectName("PrimaryBtn")
        starters_menu = QtWidgets.QMenu(self.btn_starters)
        for sid, sname, sdesc in FX_STARTERS:
            act = starters_menu.addAction(f"{sname} — {sdesc}")
            act.triggered.connect(lambda _=False, k=sid: self._run_starter(k))
        self.btn_starters.setMenu(starters_menu)
        btn_row.addWidget(self.btn_starters)

        self.btn_ideas = QtWidgets.QPushButton("FX Ideas")
        self.btn_ideas.clicked.connect(self._open_fx_ideas)
        btn_row.addWidget(self.btn_ideas)

        self.btn_settings = QtWidgets.QPushButton("Settings")
        self.btn_settings.clicked.connect(self._open_settings)
        btn_row.addWidget(self.btn_settings)

        btn_row.addStretch(1)
        hdr_layout.addLayout(btn_row)
        root.addWidget(hdr_frame)

        # Quota / Balance Bars (shown for Antigravity CLI or OpenRouter)
        self.quota_frame = QtWidgets.QFrame()
        ql = QtWidgets.QHBoxLayout(self.quota_frame)
        ql.setContentsMargins(0, 2, 0, 2)
        ql.setSpacing(6)
        bars_col = QtWidgets.QVBoxLayout()
        bars_col.setContentsMargins(0, 0, 0, 0)
        bars_col.setSpacing(4)
        self._chat_gem_bar = QuotaBarWidget("Gem 5h", "Wk")
        self._chat_tp_bar = QuotaBarWidget("3P 5h", "Wk")
        bars_col.addWidget(self._chat_gem_bar)
        bars_col.addWidget(self._chat_tp_bar)
        ql.addLayout(bars_col, 1)

        self.btn_quota_refresh = QtWidgets.QPushButton("↻")
        self.btn_quota_refresh.setToolTip("Refresh Usage / Quota")
        self.btn_quota_refresh.setFixedWidth(_scaled_px(26))
        self.btn_quota_refresh.clicked.connect(self._refresh_quota)
        ql.addWidget(self.btn_quota_refresh)

        self.quota_frame.setVisible(False)
        root.addWidget(self.quota_frame)

        # Scrollable Chat Feed
        self.scroll_area = QtWidgets.QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.feed_container = QtWidgets.QWidget()
        self.feed_layout = QtWidgets.QVBoxLayout(self.feed_container)
        self.feed_layout.setContentsMargins(2, 2, 2, 2)
        self.feed_layout.setSpacing(8)
        self.feed_layout.addStretch(1)
        self.scroll_area.setWidget(self.feed_container)
        root.addWidget(self.scroll_area, 1)

        # Composer Bar
        comp = QtWidgets.QFrame()
        comp.setObjectName("ComposerBar")
        cl = QtWidgets.QVBoxLayout(comp)
        cl.setContentsMargins(8, 6, 8, 6)
        cl.setSpacing(6)

        self.txt_input = QtWidgets.QPlainTextEdit()
        self.txt_input.setPlaceholderText("Ask HoudiPal about SOPs, Pyro, RBD, Vellum, VEX... (Ctrl+Enter to send)")
        self.txt_input.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.txt_input.setFixedHeight(_scaled_px(72))
        input_font_sz = _scaled_px(int(self.cfg.get("chat_font_size") or 14))
        self.txt_input.setStyleSheet(f"font-size: {input_font_sz}px;")
        self.txt_input.installEventFilter(self)
        self.txt_input.viewport().installEventFilter(self)
        cl.addWidget(self.txt_input)

        opt_row = QtWidgets.QHBoxLayout()
        opt_row.setSpacing(8)

        self.cmb_route = QtWidgets.QComboBox()
        for r_key, r_lbl in (("auto", "Auto"), ("chat", "Chat"), ("script", "Script")):
            self.cmb_route.addItem(r_lbl, r_key)
        r_idx = self.cmb_route.findData(str(self.cfg.get("route_mode") or "auto").lower())
        if r_idx >= 0:
            self.cmb_route.setCurrentIndex(r_idx)
        self.cmb_route.currentIndexChanged.connect(self._on_route_changed)
        opt_row.addWidget(self.cmb_route)

        self.chk_scene = QtWidgets.QCheckBox("Scene")
        self.chk_scene.setChecked(bool(self.cfg.get("attach_scene_context", True)))
        self.chk_scene.toggled.connect(self._on_toggle_opts)
        opt_row.addWidget(self.chk_scene)

        self.chk_vision = QtWidgets.QCheckBox("Vision")
        self.chk_vision.setChecked(bool(self.cfg.get("attach_viewport", False)))
        opt_row.addWidget(self.chk_vision)

        opt_row.addStretch(1)

        self.btn_send = QtWidgets.QPushButton("Send")
        self.btn_send.setObjectName("PrimaryBtn")
        self.btn_send.clicked.connect(self._on_send_or_stop)
        opt_row.addWidget(self.btn_send)

        cl.addLayout(opt_row)
        root.addWidget(comp)

    def eventFilter(self, obj, event):
        if obj in (self.txt_input, self.txt_input.viewport()) and event.type() == QtCore.QEvent.MouseButtonPress:
            self.txt_input.activateWindow()
            self.txt_input.setFocus(QtCore.Qt.MouseFocusReason)
            return False
        if obj is self.txt_input and event.type() == QtCore.QEvent.KeyPress:
            if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and (
                event.modifiers() & QtCore.Qt.ControlModifier
            ):
                self._on_send_or_stop()
                return True
        return super().eventFilter(obj, event)

    def shutdown(self):
        if self._stop_event is not None:
            self._stop_event.set()

    def _refresh_header(self):
        prov, _, _, chat_m = get_active_provider_settings(self.cfg)
        models = get_provider_models(self.cfg, prov)
        extras = []
        if models["code"]:
            extras.append("+Script")
        if models["vision"]:
            extras.append("+Vision")
        ext_txt = f" ({', '.join(extras)})" if extras else ""
        self.lbl_provider.setText(f"{prov} · {chat_m or '(no model)'}{ext_txt}")

    def _refresh_quota(self):
        prov, base_url, api_key, _ = get_active_provider_settings(self.cfg)
        if prov not in ("ANTIGRAVITY_CLI", "OPENROUTER"):
            self.quota_frame.setVisible(False)
            return

        def _worker():
            try:
                if prov == "ANTIGRAVITY_CLI":
                    ok, summary, details = fetch_antigravity_usage(api_key)
                    kind = "antigravity"
                else:
                    ok, summary, details = fetch_openrouter_credits(base_url, api_key)
                    kind = "openrouter"
                self._signals.quota_loaded.emit(
                    {"provider": prov, "kind": kind, "ok": ok, "summary": summary, "details": details or {}}
                )
            except Exception:
                self._signals.quota_loaded.emit({"provider": prov, "ok": False, "summary": "", "details": {}})

        threading.Thread(target=_worker, daemon=True).start()

    def _on_quota_loaded(self, info):
        if not info or not info.get("ok"):
            self.quota_frame.setVisible(False)
            return
        self._cached_meter = info
        kind = info.get("kind")
        details = info.get("details") or {}
        if kind == "antigravity":
            self._chat_gem_bar.set_values(
                details.get("gemini_5h", -1.0),
                details.get("gemini_5h_reset", ""),
                details.get("gemini_weekly", -1.0),
                details.get("gemini_weekly_reset", ""),
            )
            self._chat_tp_bar.set_values(
                details.get("thirdparty_5h", -1.0),
                details.get("thirdparty_5h_reset", ""),
                details.get("thirdparty_weekly", -1.0),
                details.get("thirdparty_weekly_reset", ""),
            )
            self._chat_gem_bar.setVisible(True)
            self._chat_tp_bar.setVisible(True)
            self.quota_frame.setVisible(True)
        elif kind == "openrouter":
            summary = info.get("summary") or "—"
            rem = details.get("remaining")
            tot = details.get("total_credits")
            frac = (float(rem) / float(tot)) if (isinstance(rem, (int, float)) and isinstance(tot, (int, float)) and tot > 0) else 1.0
            self._chat_gem_bar.set_single_banner(summary, frac)
            self._chat_gem_bar.setVisible(True)
            self._chat_tp_bar.setVisible(False)
            self.quota_frame.setVisible(True)
        else:
            self.quota_frame.setVisible(False)

    def _on_route_changed(self):
        self.cfg["route_mode"] = self.cmb_route.currentData()
        save_config(self.cfg)

    def _on_toggle_opts(self):
        self.cfg["attach_scene_context"] = self.chk_scene.isChecked()
        save_config(self.cfg)

    def _scroll_to_bottom(self):
        QtCore.QTimer.singleShot(
            30,
            lambda: self.scroll_area.verticalScrollBar().setValue(
                self.scroll_area.verticalScrollBar().maximum()
            ),
        )

    def _insert_card(self, widget):
        idx = max(0, self.feed_layout.count() - 1)
        self.feed_layout.insertWidget(idx, widget)
        self._scroll_to_bottom()

    def _add_info_banner(self, text, color=CYAN):
        card = MessageCard("HOUDIPAL • INFO", badge_color=color, is_user=False, parent=self.feed_container)
        card.set_content(text, font_size=int(self.cfg.get("chat_font_size") or 13))
        self._insert_card(card)

    def _clear_feed_widgets(self):
        while self.feed_layout.count() > 1:
            item = self.feed_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _restore_last_chat(self):
        last_id = str(self.cfg.get("last_chat_id") or "").strip()
        if last_id:
            loaded = load_chat(last_id)
            if loaded is not None:
                self._active_chat = loaded
                self._chat_persisted = True
                self.history = list(loaded.get("messages") or [])
                self._render_loaded_chat()
                return
        self._add_info_banner(
            "HoudiPal ready. Use FX Starters for instant Pyro/RBD/Vellum/VDB networks, or ask a question below.",
            CYAN,
        )

    def _render_loaded_chat(self):
        self._clear_feed_widgets()
        font_sz = int(self.cfg.get("chat_font_size") or 13)
        if not self.history:
            self._add_info_banner(
                "HoudiPal ready. Use FX Starters for instant Pyro/RBD/Vellum/VDB networks, or ask a question below.",
                CYAN,
            )
            return

        for msg in self.history:
            role = str(msg.get("role") or "assistant").lower()
            kind = str(msg.get("kind") or "message")
            content = str(msg.get("content") or "")
            meta = str(msg.get("meta") or "").strip()

            if role == "user":
                card = MessageCard("YOU", badge_color=AMBER, is_user=True, parent=self.feed_container)
                card.set_content(content, font_size=font_sz)
                self._insert_card(card)
            elif kind == "exec_ok":
                card = MessageCard("HOUDINI • EXECUTED", badge_color=SUCCESS_FG, parent=self.feed_container)
                card.setStyleSheet(
                    "MessageCard { background-color: rgba(40, 140, 80, 0.18); border: 1px solid rgba(92, 224, 160, 0.35); border-radius: 5px; }"
                )
                card.set_content(content, font_size=font_sz)
                self._insert_card(card)
            elif kind == "exec_err":
                card = MessageCard("HOUDINI • SCRIPT ERROR", badge_color=ERROR_FG, parent=self.feed_container)
                card.setStyleSheet(
                    "MessageCard { background-color: rgba(190, 60, 50, 0.20); border: 1px solid rgba(255, 139, 115, 0.35); border-radius: 5px; }"
                )
                card.set_content(content, font_size=font_sz)
                self._insert_card(card)
            elif kind == "info":
                self._add_info_banner(content, color=CYAN)
            else:
                persona = str(msg.get("persona") or "").strip()
                badge = self._assistant_badge(meta=meta, persona=persona)
                card = MessageCard(badge, badge_color=CYAN, is_user=False, parent=self.feed_container)
                card.set_content(content, on_run_cb=self._run_script, font_size=font_sz)
                self._insert_card(card)
        self._scroll_to_bottom()

    @staticmethod
    def _assistant_badge(meta="", persona=""):
        base = f"HOUDIPAL ({persona})" if persona else "HOUDIPAL"
        return f"{base} • {meta}" if meta else base

    def _persist_active_chat(self):
        self._active_chat["messages"] = list(self.history)
        save_chat(self._active_chat)
        self._chat_persisted = True
        if self.cfg.get("last_chat_id") != self._active_chat["id"]:
            self.cfg["last_chat_id"] = self._active_chat["id"]
            save_config(self.cfg)

    def _start_new_chat(self, banner_text="Started a new chat. Previous conversations are saved in History."):
        if self._busy:
            return
        if self.history:
            self._persist_active_chat()
        self._active_chat = new_chat()
        self._chat_persisted = False
        self.history.clear()
        if self.cfg.get("last_chat_id"):
            self.cfg["last_chat_id"] = ""
            save_config(self.cfg)
        self._clear_feed_widgets()
        self._add_info_banner(banner_text)

    def _open_history(self):
        if self._busy:
            return
        if self.history:
            self._persist_active_chat()
        dlg = ChatHistoryDialog(active_chat_id=self._active_chat.get("id", ""), parent=self)
        res = dlg.exec()
        if dlg.start_new_chat:
            self._start_new_chat()
            return
        if res == QtWidgets.QDialog.Accepted and dlg.selected_chat_id:
            loaded = load_chat(dlg.selected_chat_id)
            if loaded is not None:
                self._active_chat = loaded
                self._chat_persisted = True
                self.history = list(loaded.get("messages") or [])
                self.cfg["last_chat_id"] = loaded["id"]
                save_config(self.cfg)
                self._render_loaded_chat()
                return
        if dlg.deleted_active_chat:
            self._active_chat = new_chat()
            self._chat_persisted = False
            self.history.clear()
            self.cfg["last_chat_id"] = ""
            save_config(self.cfg)
            self._clear_feed_widgets()
            self._add_info_banner("Active chat was deleted. Started a new chat.")

    def _open_settings(self):
        dlg = SettingsDialog(self.cfg, cached_meter=self._cached_meter, parent=self)
        if dlg.exec() == QtWidgets.QDialog.Accepted:
            self.cfg = load_config()
            input_font_sz = _scaled_px(int(self.cfg.get("chat_font_size") or 14))
            self.txt_input.setStyleSheet(f"font-size: {input_font_sz}px;")
            self._refresh_header()
            cur_prov = str(self.cfg.get("provider") or "").upper()
            if isinstance(dlg.updated_meter, dict) and dlg.updated_meter.get("provider") == cur_prov:
                self._on_quota_loaded(dlg.updated_meter)
            else:
                self._refresh_quota()

    def _open_fx_ideas(self):
        dlg = FXIdeasDialog(self.cfg, on_pick_idea_cb=self._send_prompt_text, parent=self)
        dlg.exec()

    def _run_starter(self, starter_id):
        ok, msg, _ = run_fx_starter(starter_id)
        self._add_info_banner(msg, color=SUCCESS_FG if ok else ERROR_FG)

    def _run_script(self, code):
        ok, out_txt, tb_txt = execute_houdini_script(code)
        font_sz = int(self.cfg.get("chat_font_size") or 13)
        now_ts = datetime.now().isoformat(timespec="seconds")
        if ok:
            msg = out_txt if out_txt else "Script executed successfully in Houdini."
            card = MessageCard("HOUDINI • EXECUTED", badge_color=SUCCESS_FG, parent=self.feed_container)
            card.setStyleSheet(
                "MessageCard { background-color: rgba(40, 140, 80, 0.18); border: 1px solid rgba(92, 224, 160, 0.35); border-radius: 5px; }"
            )
            card.set_content(msg, font_size=font_sz)
            self._insert_card(card)
            self.history.append({"role": "assistant", "content": msg, "meta": "Executed", "kind": "exec_ok", "timestamp": now_ts})
        else:
            card = MessageCard("HOUDINI • SCRIPT ERROR", badge_color=ERROR_FG, parent=self.feed_container)
            card.setStyleSheet(
                "MessageCard { background-color: rgba(190, 60, 50, 0.20); border: 1px solid rgba(255, 139, 115, 0.35); border-radius: 5px; }"
            )
            err_body = tb_txt or out_txt or "Unknown execution error."
            card.set_content(err_body, font_size=font_sz)
            fix_btn = QtWidgets.QPushButton("Ask AI to Fix")
            fix_btn.setObjectName("StopBtn")
            fix_btn.clicked.connect(lambda _=False, c=code, tb=err_body: self._ask_ai_to_fix(c, tb))
            card.root_layout.addWidget(fix_btn, 0, QtCore.Qt.AlignRight)
            self._insert_card(card)
            self.history.append({"role": "assistant", "content": err_body, "meta": "Script Error", "kind": "exec_err", "timestamp": now_ts})
        if self._chat_persisted or self.history:
            self._persist_active_chat()

    def _ask_ai_to_fix(self, code, tb_text):
        prompt = (
            "The Houdini Python script failed with this traceback. Please fix it and return one complete runnable script.\n\n"
            f"Traceback:\n{tb_text[-1500:]}\n\nScript:\n```python\n{code}\n```"
        )
        self._send_prompt_text(prompt, force_route="script")

    def _on_send_or_stop(self):
        if self._busy:
            if self._stop_event is not None:
                self._stop_event.set()
            return
        text = self.txt_input.toPlainText().strip()
        if not text:
            return
        self.txt_input.clear()
        self._send_prompt_text(text)

    def _send_prompt_text(self, user_text, force_route=None):
        if self._busy or not user_text:
            return

        font_sz = int(self.cfg.get("chat_font_size") or 13)
        user_card = MessageCard("YOU", badge_color=AMBER, is_user=True, parent=self.feed_container)
        user_card.set_content(user_text, font_size=font_sz)
        self._insert_card(user_card)

        self.history.append({
            "role": "user",
            "content": user_text,
            "meta": "",
            "kind": "message",
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        })
        self._persist_active_chat()

        use_vision = self.chk_vision.isChecked()
        if use_vision:
            self.chk_vision.setChecked(False)  # one-shot auto-untick

        img_path = ""
        if use_vision:
            img_path, cap_err = capture_viewport_png()
            if cap_err:
                self._add_info_banner(f"Viewport capture skipped: {cap_err}", color=AMBER)

        scene_ctx = collect_scene_context() if self.chk_scene.isChecked() else ""
        route_mode = force_route or str(self.cmb_route.currentData() or "auto").lower()

        prov, _, _, _ = get_active_provider_settings(self.cfg)
        models = get_provider_models(self.cfg, prov)
        has_distinct_code = bool(models["code"] and models["code"] != models["chat"])

        if use_vision:
            task = "vision"
            allow_handoff = False
        elif route_mode == "script":
            task = "code"
            allow_handoff = False
        elif route_mode == "chat":
            task = "chat"
            allow_handoff = False
        else:
            task = "chat"
            allow_handoff = has_distinct_code

        self._set_busy(True)
        persona = get_active_persona_tag(self.cfg)
        self._start_stream_card(self._assistant_badge("THINKING...", persona=persona))
        self._dispatch_request(task, route_mode, allow_handoff, scene_ctx, img_path)

    def _set_busy(self, busy):
        self._busy = busy
        self.btn_new_chat.setEnabled(not busy)
        self.btn_history.setEnabled(not busy)
        if busy:
            self._stop_event = threading.Event()
            self.btn_send.setText("Stop")
            self.btn_send.setObjectName("StopBtn")
        else:
            self.btn_send.setText("Send")
            self.btn_send.setObjectName("PrimaryBtn")
        self.btn_send.style().unpolish(self.btn_send)
        self.btn_send.style().polish(self.btn_send)

    def _start_stream_card(self, label_text):
        self._stream_buffer = []
        self._stream_card = MessageCard(label_text, badge_color=CYAN, parent=self.feed_container)
        self._stream_label = QtWidgets.QLabel("...")
        self._stream_label.setWordWrap(True)
        self._stream_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        font_sz = _scaled_px(int(self.cfg.get("chat_font_size") or 14))
        self._stream_label.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-size: {font_sz}px; line-height: 1.4; background: transparent;"
        )
        self._stream_card.root_layout.addWidget(self._stream_label)
        self._insert_card(self._stream_card)

    def _dispatch_request(self, task, route_mode, allow_handoff, scene_ctx, img_path):
        provider, base_url, api_key, model, role_label = get_model_for_task(self.cfg, task)
        custom_inst = str(self.cfg.get("custom_instructions") or "").strip()
        sys_msg = build_system_message(
            scene_context_text=scene_ctx,
            response_style=self.cfg.get("response_style", "balanced"),
            route_mode=route_mode,
            allow_handoff=allow_handoff,
            custom_instructions=custom_inst,
        )

        messages = [{"role": "system", "content": sys_msg}]
        chat_turns = [
            {"role": item["role"], "content": item["content"]}
            for item in self.history
            if item.get("role") in ("user", "assistant") and item.get("kind", "message") == "message"
        ]
        for item in chat_turns[-12:]:
            messages.append(item)
        if img_path and os.path.isfile(img_path) and messages[-1]["role"] == "user":
            messages[-1] = {
                "role": "user",
                "content": messages[-1]["content"],
                "images": [img_path],
            }

        stop_ev = self._stop_event

        def _worker():
            latest_text = [""]
            try:
                def _on_chunk(accumulated):
                    latest_text[0] = accumulated or ""
                    self._signals.chunk_received.emit(latest_text[0])

                ret_text = chat_completion_stream(
                    provider=provider,
                    base_url=base_url,
                    api_key=api_key,
                    model=model,
                    messages=messages,
                    on_chunk=_on_chunk,
                    cancel_event=stop_ev,
                )
                full_text = (ret_text or latest_text[0]).strip()
                if allow_handoff and is_script_handoff(full_text):
                    # Seamless second-hop to Script model
                    s_prov, s_url, s_key, s_model, s_role = get_model_for_task(self.cfg, "code")
                    s_sys = build_system_message(
                        scene_context_text=scene_ctx,
                        response_style=self.cfg.get("response_style", "balanced"),
                        route_mode="script",
                        allow_handoff=False,
                        custom_instructions=custom_inst,
                    )
                    s_msgs = [{"role": "system", "content": s_sys}] + messages[1:]
                    s_latest = [""]
                    self._signals.chunk_received.emit("\x00RESET\x00")
                    s_ret = chat_completion_stream(
                        provider=s_prov,
                        base_url=s_url,
                        api_key=s_key,
                        model=s_model,
                        messages=s_msgs,
                        on_chunk=lambda acc: (s_latest.__setitem__(0, acc or ""), self._signals.chunk_received.emit(acc or "")),
                        cancel_event=stop_ev,
                    )
                    full_text = (s_ret or s_latest[0]).strip()
                    self._signals.finished.emit(full_text, s_role, s_model, "script")
                else:
                    self._signals.finished.emit(full_text, role_label, model, route_mode)
            except Exception as exc:
                self._signals.error.emit(str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_stream_chunk(self, accumulated_text):
        if accumulated_text == "\x00RESET\x00":
            if self._stream_label is not None:
                self._stream_label.setText("Routing to Script model...")
            return
        text = accumulated_text or ""
        stripped = text.lstrip()
        # Suppress <HANDOFF:SCRIPT> token while streaming so it never flickers
        if SCRIPT_HANDOFF_TOKEN.startswith(stripped.upper()) or stripped.upper().startswith(SCRIPT_HANDOFF_TOKEN):
            return
        if self._stream_label is not None:
            self._stream_label.setText(text)
            self._scroll_to_bottom()

    def _on_stream_finished(self, full_text, role_label, model_name, _route_mode):
        self._set_busy(False)
        persona = get_active_persona_tag(self.cfg)
        meta_str = f"{role_label} · {model_name}"
        if self._stream_card is not None:
            self._stream_card.badge_lbl.setText(self._assistant_badge(meta_str, persona=persona))
            font_sz = int(self.cfg.get("chat_font_size") or 13)
            self._stream_card.set_content(full_text or "(empty response)", on_run_cb=self._run_script, font_size=font_sz)
        if full_text:
            self.history.append({
                "role": "assistant",
                "content": full_text,
                "meta": meta_str,
                "persona": persona,
                "kind": "message",
                "timestamp": datetime.now().isoformat(timespec="seconds"),
            })
            self._persist_active_chat()
        self._stream_card = None
        self._stream_label = None
        self._scroll_to_bottom()
        self._refresh_quota()

    def _on_stream_error(self, err_msg):
        self._set_busy(False)
        if self._stream_card is not None:
            self._stream_card.badge_lbl.setText("HOUDIPAL • ERROR")
            self._stream_card.badge_lbl.setStyleSheet(
                f"color: {ERROR_FG}; font-size: 10px; font-weight: 700; background: transparent;"
            )
            self._stream_card.set_content(err_msg, font_size=int(self.cfg.get("chat_font_size") or 13))
        self._stream_card = None
        self._stream_label = None
        self._scroll_to_bottom()
