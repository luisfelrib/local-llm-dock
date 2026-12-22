#!/usr/bin/env python3
"""
local-llm-dock — Multi-Engine Glass Control Center & System Tray (Ubuntu / GNOME)

Pure Python 3 stdlib + system GTK3 + AyatanaAppIndicator3 (zero Electron, zero PyQt, zero pip).
Manages multiple local LLM servers (JetBrains Strata, llama.cpp, ik_llama.cpp, vLLM, or any
custom OpenAI-compatible command) from a single configurable Dark Glass panel:

  - Multi-profile switcher with automatic GPU VRAM exclusivity (switching engines stops the previous one cleanly)
  - 100% user-editable profiles (~/.config/local-llm-dock/profiles.json) + 1-click Import from `dock-profile.json`
  - Customizable context presets (label, ctx, measured tok/s, note) & per-profile toggles (Vision, Cybersec, etc.)
  - Companion Web UI lifecycle (e.g. automatically launches strata-lab's web_chat.py alongside Strata)
  - Automatic OpenCode v2/v1 sync (~/.config/opencode/opencode.json) + shared model storage visibility
  - Live GPU VRAM, GPU temperature, and system RAM telemetry

Prerequisite (Ubuntu / Debian):
  sudo apt install -y gir1.2-ayatanaappindicator3-0.1
"""

from __future__ import annotations

import argparse
import fcntl
import json
import locale
import os
import shlex
import signal
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dock_config import (  # noqa: E402
    DEFAULT_SHARED_MODELS_DIR,
    DOCK_PROFILES_PATH,
    DockStore,
    EngineProfile,
    OpenCodeSyncConfig,
    build_sample_profiles,
    format_ctx_short,
    get_shared_models_dir,
    import_lab_manifest,
    load_dock_store,
    parse_presets_text,
    parse_toggles_text,
    presets_to_text,
    save_dock_store,
    set_shared_models_dir,
    toggles_to_text,
)
from dock_engine import (  # noqa: E402
    DockEngineManager,
    get_gpu_telemetry,
    get_ram_telemetry,
    probe_profile,
)

LOCK_PATH = Path(f"/tmp/local-llm-dock-{os.getuid()}.lock")
PID_PATH = Path(f"/tmp/local-llm-dock-{os.getuid()}.pid")
ICON_DIR = Path(f"/tmp/local-llm-dock-icons-{os.getuid()}")
AUTOSTART_DESKTOP = Path.home() / ".config" / "autostart" / "local-llm-dock.desktop"
APP_MENU_DESKTOP = Path.home() / ".local" / "share" / "applications" / "local-llm-dock.desktop"

I18N: Dict[str, Dict[str, str]] = {
    "en": {
        "app_title": "Local LLM Dock",
        "section_engines": "ENGINES / PROFILES",
        "section_context": "CONTEXT PRESETS",
        "section_toggles": "ENGINE OPTIONS",
        "section_telemetry": "LIVE TELEMETRY",
        "btn_web": "Web Chat",
        "btn_copy": "Copy API",
        "btn_log": "Log",
        "btn_settings": "Profiles",
        "btn_close": "Close",
        "menu_panel": "✦ Open Local LLM Dock",
        "menu_profiles": "⚙ Configure Profiles…",
        "menu_web": "Open Web Chat",
        "menu_quit": "Quit Dock",
        "status_on": "● Online · {ctx} · :{port}",
        "status_busy": "⚡ Busy · {ctx} · :{port}",
        "status_ext": "● Online (external) · :{port}",
        "status_starting": "◐ Starting {name} ({ctx})…",
        "status_stopping": "◐ Releasing GPU VRAM…",
        "status_off": "○ Offline · {ctx} · Port {port}",
        "status_other_on": "○ Standby · ({other} active on GPU)",
        "shared_models_lbl": "Shared Models",
        "shared_local": "Repo-local (./models)",
        "editor_title": "Local LLM Dock — Profiles & Storage",
        "ed_import": "+ Import Lab",
        "ed_new": "+ New",
        "ed_dup": "Duplicate",
        "ed_del": "Delete",
        "ed_save": "Save Profile",
        "ed_close": "Done",
        "notif_on": "{name} Online",
        "notif_on_body": "Ready at {api} ({ctx}). OpenCode synced.",
        "notif_off": "Engine Offline",
        "notif_off_body": "GPU VRAM and RAM released.",
        "notif_fail": "Failed to start {name}",
        "notif_copied": "API URL copied",
        "desktop_comment": "Multi-engine Glass Control Center for local LLM labs",
    },
    "pt": {
        "app_title": "Local LLM Dock",
        "section_engines": "MOTORES / PERFIS",
        "section_context": "PRESETS DE CONTEXTO",
        "section_toggles": "OPÇÕES DO MOTOR",
        "section_telemetry": "TELEMETRIA AO VIVO",
        "btn_web": "Web Chat",
        "btn_copy": "Copiar API",
        "btn_log": "Log",
        "btn_settings": "Perfis",
        "btn_close": "Fechar",
        "menu_panel": "✦ Abrir Local LLM Dock",
        "menu_profiles": "⚙ Configurar Perfis…",
        "menu_web": "Abrir Web Chat",
        "menu_quit": "Sair do Dock",
        "status_on": "● Online · {ctx} · :{port}",
        "status_busy": "⚡ Processando · {ctx} · :{port}",
        "status_ext": "● Online (externo) · :{port}",
        "status_starting": "◐ Subindo {name} ({ctx})…",
        "status_stopping": "◐ Liberando VRAM da GPU…",
        "status_off": "○ Desligado · {ctx} · Porta {port}",
        "status_other_on": "○ Em espera · ({other} ativo na GPU)",
        "shared_models_lbl": "Modelos Compartilhados",
        "shared_local": "Local por repo (./models)",
        "editor_title": "Local LLM Dock — Perfis & Armazenamento",
        "ed_import": "+ Importar Lab",
        "ed_new": "+ Novo",
        "ed_dup": "Duplicar",
        "ed_del": "Remover",
        "ed_save": "Salvar Perfil",
        "ed_close": "Concluir",
        "notif_on": "{name} Online",
        "notif_on_body": "Pronto em {api} ({ctx}). OpenCode sincronizado.",
        "notif_off": "Motor Desligado",
        "notif_off_body": "VRAM e RAM liberadas.",
        "notif_fail": "Falha ao iniciar {name}",
        "notif_copied": "URL da API copiada",
        "desktop_comment": "Painel Glass multi-motor para seus labs de LLM local",
    },
}


def detect_lang(override: str = "") -> str:
    if override in ("en", "pt"):
        return override
    loc = (os.environ.get("LC_ALL") or os.environ.get("LANG") or locale.getdefaultlocale()[0] or "en").lower()
    return "pt" if loc.startswith("pt") else "en"


def send_notification(title: str, body: str) -> None:
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Local LLM Dock", "-i", "utilities-terminal", title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def generate_tray_icons() -> Dict[str, str]:
    """Generate crisp status PNG tray icons with optional Pillow (graceful stock fallback)."""
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    specs = {
        "off": ((148, 163, 184, 210), (30, 41, 59, 230)),
        "starting": ((251, 191, 36, 255), (45, 36, 18, 240)),
        "on": ((52, 211, 153, 255), (15, 42, 46, 240)),
        "busy": ((56, 189, 248, 255), (18, 34, 62, 240)),
    }
    paths: Dict[str, str] = {}
    try:
        from PIL import Image, ImageDraw  # type: ignore
    except Exception:
        return {k: "utilities-terminal" for k in specs}

    for state, (fg, bg) in specs.items():
        out = ICON_DIR / f"dock-{state}.png"
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((4, 4, 60, 60), fill=bg, outline=fg, width=4)
        # 4-point star emblem
        pts = [
            (32, 13), (37, 27), (51, 32), (37, 37),
            (32, 51), (27, 37), (13, 32), (27, 27),
        ]
        draw.polygon(pts, fill=fg)
        img.save(out, format="PNG")
        paths[state] = str(out)
    return paths


def install_autostart(lang: str = "") -> int:
    lang_arg = f" --lang {lang}" if lang in ("en", "pt") else ""
    exec_cmd = f"python3 {REPO_ROOT / 'scripts' / 'dock_app.py'}{lang_arg}"
    tr = I18N[detect_lang(lang)]
    desktop = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Local LLM Dock\n"
        f"Comment={tr['desktop_comment']}\n"
        f"Exec={exec_cmd}\n"
        f"Path={REPO_ROOT}\n"
        "Icon=utilities-terminal\n"
        "Terminal=false\n"
        "Categories=Development;Utility;\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    for dst in (AUTOSTART_DESKTOP, APP_MENU_DESKTOP):
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(desktop, encoding="utf-8")
    print(f"[OK] Installed autostart: {AUTOSTART_DESKTOP}")
    print(f"[OK] Installed app menu : {APP_MENU_DESKTOP}")
    return 0


def uninstall_autostart() -> int:
    for dst in (AUTOSTART_DESKTOP, APP_MENU_DESKTOP):
        dst.unlink(missing_ok=True)
        print(f"[OK] Removed: {dst}")
    return 0


GLASS_CSS = b"""
window.dock-window {
    background-color: transparent;
}
window.dock-window.shot-backdrop {
    background-image: linear-gradient(145deg, #070b14, #0f172a 55%, #161430);
}
.glass-shell {
    background-image: linear-gradient(160deg, rgba(16, 22, 38, 0.94), rgba(11, 15, 28, 0.96));
    border-radius: 18px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.62), 0 0 28px rgba(99, 102, 241, 0.22);
    padding: 16px;
}
.glass-shell.is-on {
    border: 1px solid rgba(106, 166, 255, 0.44);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.62), 0 0 32px rgba(99, 102, 241, 0.30), 0 0 18px rgba(52, 211, 153, 0.16);
}
.title-main {
    color: #f8fafc;
    font-family: "Ubuntu", "Inter", "Sans";
    font-size: 15.5px;
    font-weight: 700;
}
.title-sub {
    color: #94a3b8;
    font-family: "Ubuntu", "Inter", "Sans";
    font-size: 11px;
}
.title-sub.online { color: #6ee7b7; }
.title-sub.busy { color: #38bdf8; }
.title-sub.starting { color: #fcd34d; }
.section-label {
    color: #64748b;
    font-family: "Ubuntu", "Inter", "Sans";
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
}
.profile-tab {
    background-color: rgba(255, 255, 255, 0.04);
    background-image: none;
    color: #cbd5e1;
    border: 1px solid rgba(255, 255, 255, 0.11);
    border-radius: 10px;
    padding: 6px 10px;
    font-size: 11.5px;
    font-weight: 600;
    box-shadow: none;
}
.profile-tab:hover {
    border-color: rgba(106, 166, 255, 0.60);
    background-color: rgba(106, 166, 255, 0.12);
}
.profile-tab.selected {
    background-image: linear-gradient(135deg, rgba(106, 166, 255, 0.26), rgba(155, 123, 255, 0.24));
    border: 1px solid rgba(139, 178, 255, 0.78);
    color: #ffffff;
}
.profile-tab.running-engine {
    border-color: rgba(52, 211, 153, 0.78);
}
.preset-card {
    background-color: rgba(255, 255, 255, 0.045);
    background-image: none;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 12px;
    padding: 9px 11px;
    box-shadow: none;
}
.preset-card:hover {
    background-color: rgba(106, 166, 255, 0.12);
    border-color: rgba(106, 166, 255, 0.58);
}
.preset-card.selected {
    background-image: linear-gradient(135deg, rgba(106, 166, 255, 0.22), rgba(139, 92, 246, 0.22));
    border: 1px solid rgba(139, 178, 255, 0.85);
}
.card-title { color: #f1f5f9; font-size: 12.5px; font-weight: 700; }
.card-badge { color: #7dd3fc; font-family: "Ubuntu Mono", "Monospace"; font-size: 10.5px; font-weight: 700; }
.card-sub { color: #94a3b8; font-size: 10.5px; }
.glass-box {
    background-color: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 12px;
    padding: 9px 11px;
}
.metric-label { color: #cbd5e1; font-size: 11px; font-weight: 600; }
.metric-val { color: #94a3b8; font-family: "Ubuntu Mono", "Monospace"; font-size: 10.5px; }
.temp-pill {
    color: #67e8f9;
    background-color: rgba(34, 211, 238, 0.14);
    border: 1px solid rgba(34, 211, 238, 0.36);
    border-radius: 999px;
    padding: 1px 7px;
    font-family: "Ubuntu Mono", "Monospace";
    font-size: 10px;
    font-weight: 700;
}
.temp-pill.warm { color: #fbbf24; background-color: rgba(245, 158, 11, 0.18); border-color: rgba(251, 191, 36, 0.45); }
.temp-pill.hot { color: #fca5a5; background-color: rgba(239, 68, 68, 0.22); border-color: rgba(248, 113, 113, 0.65); }
progressbar trough {
    min-height: 6px;
    border-radius: 999px;
    background-color: rgba(255, 255, 255, 0.08);
    border: none;
}
progressbar progress {
    min-height: 6px;
    border-radius: 999px;
    background-image: linear-gradient(90deg, #8b5cf6, #3b82f6 55%, #10b981);
}
switch.master-switch {
    min-width: 54px;
    min-height: 28px;
    border-radius: 999px;
    background-color: rgba(255, 255, 255, 0.10);
    background-image: none;
    border: 1px solid rgba(255, 255, 255, 0.22);
    color: transparent;
    font-size: 1px;
}
switch.master-switch:checked {
    background-image: linear-gradient(135deg, #8b5cf6, #3b82f6 52%, #10b981);
    border: 1px solid rgba(110, 231, 183, 0.85);
}
switch.master-switch slider {
    min-width: 22px;
    min-height: 22px;
    margin: 2px;
    border-radius: 999px;
    background-color: #f8fafc;
    background-image: none;
    border: none;
}
switch.opt-switch {
    min-width: 44px;
    min-height: 22px;
    border-radius: 999px;
    background-color: rgba(255, 255, 255, 0.10);
    background-image: none;
    border: 1px solid rgba(255, 255, 255, 0.20);
    color: transparent;
    font-size: 1px;
}
switch.opt-switch:checked {
    background-image: linear-gradient(135deg, #06b6d4, #3b82f6 55%, #8b5cf6);
    border: 1px solid rgba(103, 232, 249, 0.85);
}
switch.opt-switch slider {
    min-width: 16px;
    min-height: 16px;
    margin: 2px;
    border-radius: 999px;
    background-color: #f8fafc;
    background-image: none;
    border: none;
}
.action-btn {
    background-color: rgba(255, 255, 255, 0.06);
    background-image: none;
    color: #e2e8f0;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 9px;
    padding: 6px 10px;
    font-size: 11px;
    font-weight: 600;
    box-shadow: none;
}
.action-btn:hover {
    background-color: rgba(106, 166, 255, 0.18);
    border-color: rgba(106, 166, 255, 0.65);
}
.action-btn.primary {
    background-image: linear-gradient(135deg, #6366f1, #3b82f6);
    border: none;
    color: #ffffff;
}
.editor-dialog {
    background-color: #0e1424;
    color: #e2e8f0;
}
.editor-dialog entry, .editor-dialog textview, .editor-dialog textview text {
    background-color: #161f36;
    color: #f1f5f9;
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 7px;
    padding: 5px 8px;
}
.editor-dialog label { color: #cbd5e1; font-size: 11.5px; }
"""


def run_dock(
    show_on_start: bool = False,
    lang_override: str = "",
    screenshot_path: str = "",
    screenshot_profile: str = "",
) -> int:
    try:
        import gi  # type: ignore

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk  # type: ignore

        AppIndicator = None
        if not screenshot_path:
            try:
                gi.require_version("AyatanaAppIndicator3", "0.1")
                from gi.repository import AyatanaAppIndicator3 as AppIndicator  # type: ignore
            except Exception:
                try:
                    gi.require_version("AppIndicator3", "0.1")
                    from gi.repository import AppIndicator3 as AppIndicator  # type: ignore
                except Exception:
                    AppIndicator = None
    except Exception as exc:
        print(f"[ERROR] GTK3 bindings unavailable: {exc}", file=sys.stderr)
        print("Install on Ubuntu/Debian: sudo apt install -y python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1", file=sys.stderr)
        return 1

    tr = I18N[detect_lang(lang_override)]

    # Single-instance check (skip in screenshot mode)
    lock_fh = None
    if not screenshot_path:
        lock_fh = LOCK_PATH.open("w", encoding="utf-8")
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                old_pid = int(PID_PATH.read_text(encoding="utf-8").strip())
                os.kill(old_pid, signal.SIGUSR1)
                print("[INFO] Local LLM Dock is already running — toggled Glass Panel.")
                return 0
            except Exception:
                pass
        PID_PATH.write_text(str(os.getpid()), encoding="utf-8")

    css_prov = Gtk.CssProvider()
    css_prov.load_from_data(GLASS_CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css_prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    class ProfileEditorDialog(Gtk.Dialog):
        def __init__(self, parent: Gtk.Window, store: DockStore, on_saved: Any) -> None:
            super().__init__(title=tr["editor_title"], transient_for=parent, flags=0)
            self.store = store
            self.on_saved = on_saved
            self.set_default_size(760, 620)
            self.get_style_context().add_class("editor-dialog")
            self.current_id: str = store.active_profile_id

            box = self.get_content_area()
            box.set_border_width(12)
            box.set_spacing(10)

            # Shared models storage bar
            st_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            st_lbl = Gtk.Label(label=f"{tr['shared_models_lbl']}:")
            self.shared_entry = Gtk.Entry()
            cur_shared = get_shared_models_dir()
            self.shared_entry.set_text(str(cur_shared) if cur_shared else str(DEFAULT_SHARED_MODELS_DIR))
            btn_browse_shared = Gtk.Button(label="Browse…")
            btn_browse_shared.get_style_context().add_class("action-btn")
            btn_browse_shared.connect("clicked", self._browse_shared)
            btn_save_shared = Gtk.Button(label="Save Path")
            btn_save_shared.get_style_context().add_class("action-btn")
            btn_save_shared.connect("clicked", self._save_shared)
            st_row.pack_start(st_lbl, False, False, 0)
            st_row.pack_start(self.shared_entry, True, True, 0)
            st_row.pack_start(btn_browse_shared, False, False, 0)
            st_row.pack_start(btn_save_shared, False, False, 0)
            box.pack_start(st_row, False, False, 0)

            paned = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            box.pack_start(paned, True, True, 0)

            # Left: profile list + buttons
            left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            left.set_size_request(195, -1)
            self.listbox = Gtk.ListBox()
            self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
            self.listbox.connect("row-selected", self._on_row_selected)
            lscroll = Gtk.ScrolledWindow()
            lscroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            lscroll.add(self.listbox)
            left.pack_start(lscroll, True, True, 0)

            for lbl, cb in (
                (tr["ed_import"], self._import_lab),
                (tr["ed_new"], self._new_profile),
                (tr["ed_dup"], self._dup_profile),
                (tr["ed_del"], self._del_profile),
            ):
                b = Gtk.Button(label=lbl)
                b.get_style_context().add_class("action-btn")
                b.connect("clicked", cb)
                left.pack_start(b, False, False, 0)
            paned.pack_start(left, False, False, 0)

            # Right: scrollable form
            rscroll = Gtk.ScrolledWindow()
            rscroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            form.set_border_width(4)
            rscroll.add(form)
            paned.pack_start(rscroll, True, True, 0)

            def _add_entry(label_txt: str, browse_dir: bool = False) -> Gtk.Entry:
                lbl = Gtk.Label(label=label_txt, xalign=0)
                form.pack_start(lbl, False, False, 0)
                ent = Gtk.Entry()
                if browse_dir:
                    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    row.pack_start(ent, True, True, 0)
                    bb = Gtk.Button(label="…")
                    bb.get_style_context().add_class("action-btn")
                    bb.connect("clicked", lambda _b: self._pick_dir_into(ent))
                    row.pack_start(bb, False, False, 0)
                    form.pack_start(row, False, False, 0)
                else:
                    form.pack_start(ent, False, False, 0)
                return ent

            def _add_textview(label_txt: str, height: int = 86) -> Gtk.TextBuffer:
                lbl = Gtk.Label(label=label_txt, xalign=0)
                form.pack_start(lbl, False, False, 0)
                tv = Gtk.TextView()
                tv.set_wrap_mode(Gtk.WrapMode.NONE)
                tv.set_size_request(-1, height)
                sw = Gtk.ScrolledWindow()
                sw.set_min_content_height(height)
                sw.add(tv)
                form.pack_start(sw, False, False, 0)
                return tv.get_buffer()

            self.e_name = _add_entry("Profile Name")
            self.e_sub = _add_entry("Subtitle")
            self.e_cwd = _add_entry("Working Directory (server repo folder)", browse_dir=True)
            self.e_port = _add_entry("API Port (e.g. 19238 or 8080)")
            self.e_web = _add_entry("Web Chat URL (e.g. http://127.0.0.1:19239 or http://127.0.0.1:{port})")
            self.e_health = _add_entry("Health URL (e.g. http://127.0.0.1:{port}/v1/models)")
            self.e_cmd = _add_entry("Start Command (placeholders: {port}, {ctx}, {vision}, {cyber}, ...)")
            self.e_comp = _add_entry("Optional Web UI Companion Command (leave blank if built-in)")
            self.b_presets = _add_textview("Context Presets — one per line: label | ctx | speed_hint | note", height=94)
            self.b_toggles = _add_textview("Toggles — one per line: key | label | on_val | off_val | on/off | description", height=72)
            self.e_oc_model = _add_entry("OpenCode Sync Model ID ('auto' queries /v1/models, or blank to disable sync)")

            foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_save = Gtk.Button(label=tr["ed_save"])
            btn_save.get_style_context().add_class("action-btn")
            btn_save.get_style_context().add_class("primary")
            btn_save.connect("clicked", self._save_current)
            btn_done = Gtk.Button(label=tr["ed_close"])
            btn_done.get_style_context().add_class("action-btn")
            btn_done.connect("clicked", lambda _b: self.destroy())
            foot.pack_end(btn_done, False, False, 0)
            foot.pack_end(btn_save, False, False, 0)
            box.pack_start(foot, False, False, 0)

            self._rebuild_list(select_id=self.current_id)
            self.show_all()

        def _pick_dir_into(self, entry: Gtk.Entry) -> None:
            dlg = Gtk.FileChooserDialog(
                title="Select Directory",
                parent=self,
                action=Gtk.FileChooserAction.SELECT_FOLDER,
            )
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
            if dlg.run() == Gtk.ResponseType.OK and dlg.get_filename():
                entry.set_text(dlg.get_filename())
            dlg.destroy()

        def _browse_shared(self, _btn: Any) -> None:
            self._pick_dir_into(self.shared_entry)

        def _save_shared(self, _btn: Any) -> None:
            raw = self.shared_entry.get_text().strip()
            set_shared_models_dir(Path(raw) if raw else None)
            self.on_saved()

        def _rebuild_list(self, select_id: Optional[str] = None) -> None:
            for child in self.listbox.get_children():
                self.listbox.remove(child)
            target_row = None
            for p in self.store.profiles:
                row = Gtk.ListBoxRow()
                row._profile_id = p.id  # type: ignore[attr-defined]
                lbl = Gtk.Label(label=f"{p.name} (:{p.port})", xalign=0)
                lbl.set_margin_start(8)
                lbl.set_margin_top(6)
                lbl.set_margin_bottom(6)
                row.add(lbl)
                self.listbox.add(row)
                if p.id == select_id:
                    target_row = row
            self.listbox.show_all()
            if target_row is None and self.listbox.get_children():
                target_row = self.listbox.get_children()[0]
            if target_row is not None:
                self.listbox.select_row(target_row)

        def _on_row_selected(self, _lb: Any, row: Any) -> None:
            if row is None:
                return
            pid = getattr(row, "_profile_id", None)
            if not pid:
                return
            self.current_id = pid
            p = self.store.get_profile(pid)
            self.e_name.set_text(p.name)
            self.e_sub.set_text(p.subtitle)
            self.e_cwd.set_text(p.working_dir)
            self.e_port.set_text(str(p.port))
            self.e_web.set_text(p.web_url)
            self.e_health.set_text(p.health_url)
            self.e_cmd.set_text(shlex.join(p.start_cmd))
            self.e_comp.set_text(shlex.join(p.web_companion_cmd) if p.web_companion_cmd else "")
            self.b_presets.set_text(presets_to_text(p.presets))
            self.b_toggles.set_text(toggles_to_text(p.toggles))
            self.e_oc_model.set_text(p.opencode.model_id if p.opencode.enabled else "")

        def _save_current(self, _btn: Any) -> None:
            old = self.store.get_profile(self.current_id)
            try:
                port = int(self.e_port.get_text().strip() or old.port)
            except ValueError:
                port = old.port
            start_cmd = shlex.split(self.e_cmd.get_text().strip()) if self.e_cmd.get_text().strip() else old.start_cmd
            comp_txt = self.e_comp.get_text().strip()
            comp_cmd = shlex.split(comp_txt) if comp_txt else []
            s_it, e_it = self.b_presets.get_bounds()
            presets = parse_presets_text(self.b_presets.get_text(s_it, e_it, True)) or old.presets
            ts_it, te_it = self.b_toggles.get_bounds()
            toggles = parse_toggles_text(self.b_toggles.get_text(ts_it, te_it, True))
            oc_mid = self.e_oc_model.get_text().strip()
            updated = EngineProfile(
                id=old.id,
                name=self.e_name.get_text().strip() or old.name,
                subtitle=self.e_sub.get_text().strip(),
                repo_url=old.repo_url,
                accent=old.accent,
                working_dir=self.e_cwd.get_text().strip(),
                host=old.host,
                port=port,
                health_url=self.e_health.get_text().strip() or "http://127.0.0.1:{port}/v1/models",
                models_url=old.models_url,
                api_base_url=old.api_base_url,
                web_url=self.e_web.get_text().strip() or "http://127.0.0.1:{port}",
                start_cmd=start_cmd,
                web_companion_cmd=comp_cmd,
                default_ctx=presets[0].ctx if presets else old.default_ctx,
                presets=presets,
                toggles=toggles,
                opencode=OpenCodeSyncConfig(
                    enabled=bool(oc_mid),
                    provider_key=old.opencode.provider_key,
                    model_id=oc_mid or "auto",
                    fallback_model_id=old.opencode.fallback_model_id,
                    output_limit=old.opencode.output_limit,
                ),
            )
            self.store.upsert_profile(updated, original_id=old.id)
            save_dock_store(self.store)
            self._rebuild_list(select_id=updated.id)
            self.on_saved()

        def _import_lab(self, _btn: Any) -> None:
            dlg = Gtk.FileChooserDialog(
                title="Select Lab Folder Containing dock-profile.json",
                parent=self,
                action=Gtk.FileChooserAction.SELECT_FOLDER,
            )
            dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
            if dlg.run() == Gtk.ResponseType.OK and dlg.get_filename():
                try:
                    prof = import_lab_manifest(Path(dlg.get_filename()), [p.id for p in self.store.profiles])
                    self.store.upsert_profile(prof)
                    save_dock_store(self.store)
                    self._rebuild_list(select_id=prof.id)
                    self.on_saved()
                except Exception as exc:
                    md = Gtk.MessageDialog(
                        transient_for=self,
                        flags=0,
                        message_type=Gtk.MessageType.ERROR,
                        buttons=Gtk.ButtonsType.OK,
                        text=f"Import failed: {exc}",
                    )
                    md.run()
                    md.destroy()
            dlg.destroy()

        def _new_profile(self, _btn: Any) -> None:
            idx = len(self.store.profiles) + 1
            prof = EngineProfile.from_dict(
                {
                    "id": f"custom-llm-{idx}",
                    "name": f"Custom LLM #{idx}",
                    "subtitle": "OpenAI-compatible local server",
                    "working_dir": str(Path.home()),
                    "port": 8080 + idx,
                    "start_cmd": ["llama-server", "-m", "model.gguf", "--port", "{port}", "-c", "{ctx}"],
                    "presets": [{"label": "32K", "ctx": 32768, "speed_hint": "", "note": "Default"}],
                }
            )
            self.store.upsert_profile(prof)
            save_dock_store(self.store)
            self._rebuild_list(select_id=prof.id)
            self.on_saved()

        def _dup_profile(self, _btn: Any) -> None:
            cur = self.store.get_profile(self.current_id)
            raw = cur.to_dict()
            raw["id"] = f"{cur.id}-copy"
            raw["name"] = f"{cur.name} (Copy)"
            prof = EngineProfile.from_dict(raw)
            self.store.upsert_profile(prof)
            save_dock_store(self.store)
            self._rebuild_list(select_id=prof.id)
            self.on_saved()

        def _del_profile(self, _btn: Any) -> None:
            if self.store.delete_profile(self.current_id):
                save_dock_store(self.store)
                self._rebuild_list(select_id=self.store.active_profile_id)
                self.on_saved()

    class DockGlassWindow(Gtk.Window):
        def __init__(self, ctrl: Any) -> None:
            super().__init__(title=tr["app_title"])
            self.ctrl = ctrl
            self.set_decorated(False)
            self.set_resizable(False)
            self.set_keep_above(True)
            self.set_skip_taskbar_hint(True)
            self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
            self.get_style_context().add_class("dock-window")
            screen = self.get_screen()
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                self.set_visual(visual)
            self.set_app_paintable(True)
            self.set_size_request(416, -1)

            self.shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=11)
            self.shell.get_style_context().add_class("glass-shell")
            self.shell.set_margin_top(6)
            self.shell.set_margin_bottom(6)
            self.shell.set_margin_start(6)
            self.shell.set_margin_end(6)
            self.add(self.shell)

            # Header: Title + Status + Master Switch
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            hdr_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            self.title_lbl = Gtk.Label(label=tr["app_title"], xalign=0)
            self.title_lbl.get_style_context().add_class("title-main")
            self.status_lbl = Gtk.Label(label="○ Offline", xalign=0)
            self.status_lbl.get_style_context().add_class("title-sub")
            hdr_left.pack_start(self.title_lbl, False, False, 0)
            hdr_left.pack_start(self.status_lbl, False, False, 0)
            hdr.pack_start(hdr_left, True, True, 0)

            self._ignore_master = False
            self.master_sw = Gtk.Switch()
            self.master_sw.get_style_context().add_class("master-switch")
            self.master_sw.set_valign(Gtk.Align.CENTER)
            self.master_sw.connect("notify::active", self._on_master_toggled)
            hdr.pack_end(self.master_sw, False, False, 0)
            self.shell.pack_start(hdr, False, False, 0)

            # Engine Profiles Switcher
            eng_lbl = Gtk.Label(label=tr["section_engines"], xalign=0)
            eng_lbl.get_style_context().add_class("section-label")
            self.shell.pack_start(eng_lbl, False, False, 0)
            self.profile_bar = Gtk.FlowBox()
            self.profile_bar.set_selection_mode(Gtk.SelectionMode.NONE)
            self.profile_bar.set_max_children_per_line(3)
            self.profile_bar.set_column_spacing(6)
            self.profile_bar.set_row_spacing(6)
            self.shell.pack_start(self.profile_bar, False, False, 0)

            # Context Presets Grid (2 columns)
            ctx_lbl = Gtk.Label(label=tr["section_context"], xalign=0)
            ctx_lbl.get_style_context().add_class("section-label")
            self.shell.pack_start(ctx_lbl, False, False, 0)
            self.preset_grid = Gtk.Grid()
            self.preset_grid.set_column_spacing(8)
            self.preset_grid.set_row_spacing(8)
            self.preset_grid.set_column_homogeneous(True)
            self.shell.pack_start(self.preset_grid, False, False, 0)

            # Dynamic Engine Toggles
            self.toggles_lbl = Gtk.Label(label=tr["section_toggles"], xalign=0)
            self.toggles_lbl.get_style_context().add_class("section-label")
            self.shell.pack_start(self.toggles_lbl, False, False, 0)
            self.toggles_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            self.shell.pack_start(self.toggles_box, False, False, 0)

            # Live Telemetry Card
            tel_lbl = Gtk.Label(label=tr["section_telemetry"], xalign=0)
            tel_lbl.get_style_context().add_class("section-label")
            self.shell.pack_start(tel_lbl, False, False, 0)
            tel_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            tel_card.get_style_context().add_class("glass-box")

            vrow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            vl = Gtk.Label(label="VRAM", xalign=0)
            vl.get_style_context().add_class("metric-label")
            self.vram_val = Gtk.Label(label="—", xalign=1)
            self.vram_val.get_style_context().add_class("metric-val")
            self.temp_pill = Gtk.Label(label="—°C")
            self.temp_pill.get_style_context().add_class("temp-pill")
            vrow.pack_start(vl, False, False, 0)
            vrow.pack_end(self.temp_pill, False, False, 0)
            vrow.pack_end(self.vram_val, False, False, 4)
            self.vram_bar = Gtk.ProgressBar()
            tel_card.pack_start(vrow, False, False, 0)
            tel_card.pack_start(self.vram_bar, False, False, 0)

            rrow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            rl = Gtk.Label(label="RAM", xalign=0)
            rl.get_style_context().add_class("metric-label")
            self.ram_val = Gtk.Label(label="—", xalign=1)
            self.ram_val.get_style_context().add_class("metric-val")
            rrow.pack_start(rl, False, False, 0)
            rrow.pack_end(self.ram_val, False, False, 0)
            self.ram_bar = Gtk.ProgressBar()
            tel_card.pack_start(rrow, False, False, 0)
            tel_card.pack_start(self.ram_bar, False, False, 0)

            self.shared_lbl = Gtk.Label(label="", xalign=0)
            self.shared_lbl.get_style_context().add_class("card-sub")
            tel_card.pack_start(self.shared_lbl, False, False, 0)
            self.shell.pack_start(tel_card, False, False, 0)

            # Bottom Action Row
            act = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            for lbl, cb, primary in (
                (tr["btn_web"], lambda _b: self.ctrl.open_web(), True),
                (tr["btn_copy"], lambda _b: self.ctrl.copy_api(), False),
                (tr["btn_log"], lambda _b: self.ctrl.open_log(), False),
                (f"⚙ {tr['btn_settings']}", lambda _b: self.ctrl.open_settings(self), False),
                (tr["btn_close"], lambda _b: self.hide(), False),
            ):
                b = Gtk.Button(label=lbl)
                b.get_style_context().add_class("action-btn")
                if primary:
                    b.get_style_context().add_class("primary")
                b.connect("clicked", cb)
                act.pack_start(b, True, True, 0)
            self.shell.pack_start(act, False, False, 0)

            self.connect("delete-event", lambda _w, _e: (self.hide(), True)[1])
            self.connect("key-press-event", lambda _w, e: (self.hide(), True)[1] if e.keyval == Gdk.KEY_Escape else False)

        def position_top_right(self) -> None:
            try:
                disp = Gdk.Display.get_default()
                mon = disp.get_primary_monitor() if disp is not None else None
                if mon is None and disp is not None and disp.get_n_monitors() > 0:
                    mon = disp.get_monitor(0)
                if mon is not None:
                    geo = mon.get_geometry()
                    alloc = self.get_allocation()
                    w = max(alloc.width, 428)
                    self.move(geo.x + geo.width - w - 18, geo.y + 42)
            except Exception:
                pass

        def _on_master_toggled(self, sw: Any, _pspec: Any) -> None:
            if self._ignore_master:
                return
            if sw.get_active():
                self.ctrl.start_selected_async()
            else:
                self.ctrl.stop_async()

        def rebuild_profile_controls(self, store: DockStore, running_id: Optional[str]) -> None:
            active = store.get_profile()
            sel_ctx = store.get_selected_ctx(active)
            tstate = store.get_toggle_state(active)

            # 1. Profile Tabs
            for ch in self.profile_bar.get_children():
                self.profile_bar.remove(ch)
            for p in store.profiles:
                dot = "● " if p.id == running_id else ""
                btn = Gtk.Button(label=f"{dot}{p.name}")
                sc = btn.get_style_context()
                sc.add_class("profile-tab")
                if p.id == active.id:
                    sc.add_class("selected")
                if p.id == running_id:
                    sc.add_class("running-engine")
                btn.connect("clicked", lambda _b, pid=p.id: self.ctrl.select_profile(pid))
                self.profile_bar.add(btn)
            self.profile_bar.show_all()

            # 2. Context Presets Grid
            for ch in self.preset_grid.get_children():
                self.preset_grid.remove(ch)
            for idx, pr in enumerate(active.presets):
                btn = Gtk.Button()
                sc = btn.get_style_context()
                sc.add_class("preset-card")
                if pr.ctx == sel_ctx:
                    sc.add_class("selected")
                vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                tl = Gtk.Label(label=pr.label, xalign=0)
                tl.get_style_context().add_class("card-title")
                top.pack_start(tl, True, True, 0)
                if pr.speed_hint:
                    sp = Gtk.Label(label=pr.speed_hint, xalign=1)
                    sp.get_style_context().add_class("card-badge")
                    top.pack_end(sp, False, False, 0)
                vb.pack_start(top, False, False, 0)
                if pr.note:
                    nl = Gtk.Label(label=pr.note, xalign=0)
                    nl.get_style_context().add_class("card-sub")
                    vb.pack_start(nl, False, False, 0)
                btn.add(vb)
                btn.connect("clicked", lambda _b, c=pr.ctx: self.ctrl.select_ctx(c))
                self.preset_grid.attach(btn, idx % 2, idx // 2, 1, 1)
            self.preset_grid.show_all()

            # 3. Dynamic Toggles
            for ch in self.toggles_box.get_children():
                self.toggles_box.remove(ch)
            if active.toggles:
                self.toggles_lbl.show()
                self.toggles_box.show()
                for tog in active.toggles:
                    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    row.get_style_context().add_class("glass-box")
                    tb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                    tl = Gtk.Label(label=tog.label, xalign=0)
                    tl.get_style_context().add_class("card-title")
                    tb.pack_start(tl, False, False, 0)
                    if tog.description:
                        dl = Gtk.Label(label=tog.description, xalign=0)
                        dl.get_style_context().add_class("card-sub")
                        tb.pack_start(dl, False, False, 0)
                    sw = Gtk.Switch()
                    sw.get_style_context().add_class("opt-switch")
                    sw.set_valign(Gtk.Align.CENTER)
                    sw.set_active(bool(tstate.get(tog.key, tog.default)))
                    sw.connect("notify::active", lambda s, _p, k=tog.key: self.ctrl.set_toggle(k, s.get_active()))
                    row.pack_start(tb, True, True, 0)
                    row.pack_end(sw, False, False, 0)
                    self.toggles_box.pack_start(row, False, False, 0)
                self.toggles_box.show_all()
            else:
                self.toggles_lbl.hide()
                self.toggles_box.hide()

        def update_telemetry_and_status(
            self,
            *,
            profile: EngineProfile,
            running_profile: Optional[EngineProfile],
            state: str,
            ctx: int,
            external_online: bool,
            vram_used: Optional[float],
            vram_tot: Optional[float],
            temp_c: Optional[int],
            ram_used: Optional[float],
            ram_avail: Optional[float],
            ram_tot: Optional[float],
        ) -> None:
            ctx_s = format_ctx_short(ctx)
            is_this_running = (running_profile is not None and running_profile.id == profile.id and state in ("on", "busy", "starting")) or external_online

            self.title_lbl.set_text(profile.name)
            st_sc = self.status_lbl.get_style_context()
            for cls in ("online", "busy", "starting"):
                st_sc.remove_class(cls)

            if state == "stopping":
                self.status_lbl.set_text(tr["status_stopping"])
                st_sc.add_class("starting")
            elif running_profile is not None and running_profile.id == profile.id and state == "starting":
                self.status_lbl.set_text(tr["status_starting"].format(name=profile.name, ctx=ctx_s))
                st_sc.add_class("starting")
            elif running_profile is not None and running_profile.id == profile.id and state == "busy":
                self.status_lbl.set_text(tr["status_busy"].format(ctx=ctx_s, port=profile.port))
                st_sc.add_class("busy")
            elif running_profile is not None and running_profile.id == profile.id and state == "on":
                self.status_lbl.set_text(tr["status_on"].format(ctx=ctx_s, port=profile.port))
                st_sc.add_class("online")
            elif external_online:
                self.status_lbl.set_text(tr["status_ext"].format(port=profile.port))
                st_sc.add_class("online")
            elif running_profile is not None and state in ("on", "busy", "starting"):
                self.status_lbl.set_text(tr["status_other_on"].format(other=running_profile.name))
            else:
                self.status_lbl.set_text(tr["status_off"].format(ctx=ctx_s, port=profile.port))

            sh_sc = self.shell.get_style_context()
            if is_this_running:
                sh_sc.add_class("is-on")
            else:
                sh_sc.remove_class("is-on")

            self._ignore_master = True
            self.master_sw.set_active(is_this_running)
            self._ignore_master = False

            if vram_used is not None and vram_tot:
                self.vram_val.set_text(f"{vram_used:.2f} / {vram_tot:.1f} GB")
                self.vram_bar.set_fraction(max(0.0, min(1.0, vram_used / vram_tot)))
            else:
                self.vram_val.set_text("—")
                self.vram_bar.set_fraction(0.0)

            tp_sc = self.temp_pill.get_style_context()
            tp_sc.remove_class("warm")
            tp_sc.remove_class("hot")
            if temp_c is not None:
                self.temp_pill.set_text(f"{temp_c}°C")
                if temp_c >= 78:
                    tp_sc.add_class("hot")
                elif temp_c >= 65:
                    tp_sc.add_class("warm")
            else:
                self.temp_pill.set_text("—°C")

            if ram_used is not None and ram_tot and ram_avail is not None:
                self.ram_val.set_text(f"{ram_used:.1f} / {ram_tot:.1f} GB ({ram_avail:.1f}G free)")
                self.ram_bar.set_fraction(max(0.0, min(1.0, ram_used / ram_tot)))
            else:
                self.ram_val.set_text("—")
                self.ram_bar.set_fraction(0.0)

            sh_dir = get_shared_models_dir()
            if sh_dir is not None:
                short = str(sh_dir).replace(str(Path.home()), "~")
                self.shared_lbl.set_text(f"{tr['shared_models_lbl']}: {short}")
            else:
                self.shared_lbl.set_text(f"{tr['shared_models_lbl']}: {tr['shared_local']}")

        def toggle_visibility(self) -> None:
            if self.is_visible():
                self.hide()
            else:
                self.show_all()
                self.position_top_right()
                self.present()

    # Screenshot mode (headless-safe English capture for docs)
    if screenshot_path:
        store = DockStore(active_profile_id="strata-qwen4", profiles=build_sample_profiles())
        if screenshot_profile and any(p.id == screenshot_profile for p in store.profiles):
            store.active_profile_id = screenshot_profile

        class _ShotCtrl:
            def select_profile(self, _pid: str) -> None:
                pass

            def select_ctx(self, _ctx: int) -> None:
                pass

            def set_toggle(self, _k: str, _v: bool) -> None:
                pass

            def start_selected_async(self) -> None:
                pass

            def stop_async(self) -> None:
                pass

            def open_web(self) -> None:
                pass

            def copy_api(self) -> None:
                pass

            def open_log(self) -> None:
                pass

            def open_settings(self, _p: Any) -> None:
                pass

        win = DockGlassWindow(_ShotCtrl())
        win.get_style_context().add_class("shot-backdrop")
        active = store.get_profile()
        win.rebuild_profile_controls(store, running_id=active.id)
        win.update_telemetry_and_status(
            profile=active,
            running_profile=active,
            state="on",
            ctx=store.get_selected_ctx(active),
            external_online=False,
            vram_used=10.63,
            vram_tot=12.0,
            temp_c=52,
            ram_used=19.4,
            ram_avail=11.8,
            ram_tot=31.2,
        )
        win.show_all()
        win.position_top_right()
        shot_rc = [1]

        def _snap() -> bool:
            try:
                gw = win.get_window()
                al = win.get_allocation()
                if gw is not None and al.width > 0 and al.height > 0:
                    pb = Gdk.pixbuf_get_from_window(gw, 0, 0, al.width, al.height)
                    if pb is not None:
                        out = Path(screenshot_path)
                        out.parent.mkdir(parents=True, exist_ok=True)
                        pb.savev(str(out), "png", [], [])
                        print(f"[OK] Saved Local LLM Dock screenshot: {out} ({al.width}x{al.height})")
                        shot_rc[0] = 0
            except Exception as exc:
                print(f"[ERROR] Screenshot failed: {exc}", file=sys.stderr)
            Gtk.main_quit()
            return False

        GLib.timeout_add(380, _snap)
        Gtk.main()
        return shot_rc[0]

    # Live Tray Application
    class LocalLLMDockApp:
        def __init__(self) -> None:
            self.store = load_dock_store()
            self.mgr = DockEngineManager()
            self.icons = generate_tray_icons()
            self.external_online: Dict[str, bool] = {}
            self.panel = DockGlassWindow(self)
            self.panel.rebuild_profile_controls(self.store, running_id=None)

            self.indicator = None
            if AppIndicator is not None:
                self.indicator = AppIndicator.Indicator.new(
                    "local-llm-dock",
                    self.icons["off"],
                    AppIndicator.IndicatorCategory.APPLICATION_STATUS,
                )
                self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
                self._rebuild_menu()

            if show_on_start:
                self.panel.show_all()
                self.panel.position_top_right()

            GLib.timeout_add(2000, self._poll_tick)
            self._poll_tick()

        def _rebuild_menu(self) -> None:
            if self.indicator is None:
                return
            menu = Gtk.Menu()
            it_open = Gtk.MenuItem(label=tr["menu_panel"])
            it_open.connect("activate", lambda _m: self.panel.toggle_visibility())
            menu.append(it_open)
            menu.append(Gtk.SeparatorMenuItem())

            for p in self.store.profiles:
                running = self.mgr.running_profile_id == p.id and self.mgr.state in ("on", "busy", "starting")
                ext = self.external_online.get(p.id, False)
                badge = "● ON" if (running or ext) else "○ OFF"
                it = Gtk.MenuItem(label=f"{p.name} · [{badge}] (:{p.port})")
                it.connect("activate", lambda _m, pid=p.id: self._menu_toggle_profile(pid))
                menu.append(it)

            menu.append(Gtk.SeparatorMenuItem())
            it_web = Gtk.MenuItem(label=tr["menu_web"])
            it_web.connect("activate", lambda _m: self.open_web())
            menu.append(it_web)
            it_cfg = Gtk.MenuItem(label=tr["menu_profiles"])
            it_cfg.connect("activate", lambda _m: self.open_settings(self.panel))
            menu.append(it_cfg)
            menu.append(Gtk.SeparatorMenuItem())
            it_quit = Gtk.MenuItem(label=tr["menu_quit"])
            it_quit.connect("activate", self.on_quit)
            menu.append(it_quit)
            menu.show_all()
            self.indicator.set_menu(menu)

        def _menu_toggle_profile(self, pid: str) -> None:
            self.select_profile(pid)
            if self.mgr.running_profile_id == pid and self.mgr.state in ("on", "busy", "starting"):
                self.stop_async()
            else:
                self.start_selected_async()

        def select_profile(self, pid: str) -> None:
            self.store.active_profile_id = pid
            save_dock_store(self.store)
            self.panel.rebuild_profile_controls(self.store, running_id=self.mgr.running_profile_id)
            self._refresh_ui()

        def select_ctx(self, ctx: int) -> None:
            prof = self.store.get_profile()
            self.store.set_selected_ctx(prof.id, ctx)
            save_dock_store(self.store)
            self.panel.rebuild_profile_controls(self.store, running_id=self.mgr.running_profile_id)
            if self.mgr.running_profile_id == prof.id and self.mgr.state in ("on", "busy"):
                self.start_selected_async()
            else:
                self._refresh_ui()

        def set_toggle(self, key: str, value: bool) -> None:
            prof = self.store.get_profile()
            self.store.set_toggle_value(prof.id, key, value)
            save_dock_store(self.store)
            if self.mgr.running_profile_id == prof.id and self.mgr.state in ("on", "busy"):
                self.start_selected_async()

        def start_selected_async(self) -> None:
            prof = self.store.get_profile()
            ctx = self.store.get_selected_ctx(prof)
            tstate = self.store.get_toggle_state(prof)

            def _worker() -> None:
                GLib.idle_add(self._refresh_ui)
                ok, msg = self.mgr.start_profile_sync(
                    prof, ctx, tstate, on_status=lambda _s: GLib.idle_add(self._refresh_ui)
                )
                if ok:
                    send_notification(
                        tr["notif_on"].format(name=prof.name),
                        tr["notif_on_body"].format(api=prof.resolve_url(prof.api_base_url), ctx=format_ctx_short(ctx)),
                    )
                elif msg != "Cancelled":
                    send_notification(tr["notif_fail"].format(name=prof.name), msg)
                GLib.idle_add(self._on_lifecycle_change)

            threading.Thread(target=_worker, daemon=True).start()

        def stop_async(self) -> None:
            def _worker() -> None:
                GLib.idle_add(self._refresh_ui)
                self.mgr.stop_sync(wait_vram=False)
                send_notification(tr["notif_off"], tr["notif_off_body"])
                GLib.idle_add(self._on_lifecycle_change)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_lifecycle_change(self) -> bool:
            self.panel.rebuild_profile_controls(self.store, running_id=self.mgr.running_profile_id)
            self._rebuild_menu()
            self._refresh_ui()
            return False

        def open_web(self) -> None:
            prof = self.store.get_profile()
            webbrowser.open(prof.resolve_url(prof.web_url))

        def copy_api(self) -> None:
            prof = self.store.get_profile()
            url = prof.resolve_url(prof.api_base_url)
            cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            cb.set_text(url, -1)
            cb.store()
            send_notification(tr["notif_copied"], url)

        def open_log(self) -> None:
            prof = self.store.get_profile()
            lp = self.mgr.log_path_for(prof.id)
            if not lp.exists():
                lp.write_text("[No logs yet — start the profile first]\n", encoding="utf-8")
            webbrowser.open(lp.as_uri())

        def open_settings(self, parent: Gtk.Window) -> None:
            ProfileEditorDialog(parent, self.store, on_saved=self._on_lifecycle_change)

        def _poll_tick(self) -> bool:
            def _bg() -> None:
                _, vu, vt, tc = get_gpu_telemetry()
                ru, ra, rt = get_ram_telemetry()
                ext_map: Dict[str, bool] = {}
                for p in self.store.profiles:
                    st, mid = probe_profile(p, timeout_s=0.6)
                    if self.mgr.running_profile_id == p.id and self.mgr.is_managed_running():
                        if st == "busy":
                            self.mgr.state = "busy"
                        elif st == "idle" and self.mgr.state in ("on", "busy"):
                            self.mgr.state = "on"
                        if mid:
                            self.mgr.running_model_id = mid
                    else:
                        ext_map[p.id] = st in ("idle", "busy")
                self.external_online = ext_map
                GLib.idle_add(self._apply_poll, vu, vt, tc, ru, ra, rt)

            threading.Thread(target=_bg, daemon=True).start()
            return True

        def _apply_poll(
            self,
            vu: Optional[float],
            vt: Optional[float],
            tc: Optional[int],
            ru: Optional[float],
            ra: Optional[float],
            rt: Optional[float],
        ) -> bool:
            prof = self.store.get_profile()
            run_prof = next((p for p in self.store.profiles if p.id == self.mgr.running_profile_id), None)
            self.panel.update_telemetry_and_status(
                profile=prof,
                running_profile=run_prof,
                state=self.mgr.state,
                ctx=self.store.get_selected_ctx(prof),
                external_online=self.external_online.get(prof.id, False),
                vram_used=vu,
                vram_tot=vt,
                temp_c=tc,
                ram_used=ru,
                ram_avail=ra,
                ram_tot=rt,
            )
            if self.indicator is not None:
                icon_key = "off"
                if self.mgr.state in ("starting", "stopping"):
                    icon_key = "starting"
                elif self.mgr.state == "busy":
                    icon_key = "busy"
                elif self.mgr.state == "on" or any(self.external_online.values()):
                    icon_key = "on"
                self.indicator.set_icon_full(self.icons[icon_key], icon_key)
            return False

        def _refresh_ui(self) -> bool:
            self._poll_tick()
            return False

        def on_quit(self, _item: Any) -> None:
            if self.mgr.is_managed_running():
                self.mgr.stop_sync(wait_vram=False)
            PID_PATH.unlink(missing_ok=True)
            Gtk.main_quit()

    app = LocalLLMDockApp()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, lambda: (app.panel.toggle_visibility(), True)[1])
    signal.signal(signal.SIGINT, lambda *_: app.on_quit(None))
    signal.signal(signal.SIGTERM, lambda *_: app.on_quit(None))
    Gtk.main()
    if lock_fh is not None:
        lock_fh.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="local-llm-dock — Multi-Engine Glass Control Center & Tray")
    ap.add_argument("--show", action="store_true", help="Open the floating Glass panel immediately")
    ap.add_argument("--lang", choices=["", "en", "pt"], default="", help="UI language override")
    ap.add_argument("--import-lab", default="", help="Import dock-profile.json from a lab folder into user config and exit")
    ap.add_argument("--screenshot", default="", help="Render the Glass Panel and save a PNG screenshot to PATH, then exit")
    ap.add_argument("--screenshot-profile", default="strata-qwen4", help="Profile ID to highlight in --screenshot mode")
    ap.add_argument("--install-autostart", action="store_true", help="Install login autostart & desktop menu entry")
    ap.add_argument("--uninstall-autostart", action="store_true", help="Remove login autostart & desktop menu entry")
    args = ap.parse_args()

    if args.import_lab:
        store = load_dock_store()
        # Replace matching profile ID cleanly if already imported from the same lab, else add
        raw_path = Path(args.import_lab).expanduser().resolve()
        manifest = raw_path if raw_path.is_file() else (raw_path / "dock-profile.json")
        raw_id = str(json.loads(manifest.read_text(encoding="utf-8")).get("id") or "")
        prof = import_lab_manifest(raw_path)
        if raw_id and any(p.id == raw_id for p in store.profiles):
            store.upsert_profile(prof, original_id=raw_id)
        else:
            store.upsert_profile(prof)
        save_dock_store(store)
        print(f"[OK] Imported '{prof.name}' (id={prof.id}, port={prof.port}) into {DOCK_PROFILES_PATH}")
        return 0

    if args.install_autostart:
        return install_autostart(lang=args.lang)
    if args.uninstall_autostart:
        return uninstall_autostart()

    return run_dock(
        show_on_start=args.show,
        lang_override=args.lang,
        screenshot_path=args.screenshot,
        screenshot_profile=args.screenshot_profile,
    )


if __name__ == "__main__":
    sys.exit(main())
