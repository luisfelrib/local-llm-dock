#!/usr/bin/env python3
"""
local-llm-dock — Multi-Engine Glass Control Center & System Tray (Ubuntu / GNOME)

Pure Python 3 stdlib + system GTK3 + AyatanaAppIndicator3 + optional Pillow (zero Electron, zero pip).
Manages multiple local LLM servers (JetBrains Strata, llama.cpp, ik_llama.cpp, vLLM, or any
custom OpenAI-compatible command) from a single configurable Dark Glass panel:

  - Custom supersampled Glass Dock emblem with animated loading (4-frame) & processing (2-frame) states
  - Gemini Glass hover illumination (radial violet-blue-cyan light tracking the pointer)
  - Middle-click (scroll wheel click) on tray icon toggles the panel; clicking outside or Esc closes it
  - Multi-profile switcher with automatic GPU VRAM exclusivity & companion Web UI lifecycle
  - 100% user-editable profiles (~/.config/local-llm-dock/profiles.json) + 1-click Import (`dock-profile.json`)
  - Automatic OpenCode v2/v1 sync (~/.config/opencode/opencode.json) + shared model storage visibility
  - Live GPU VRAM, GPU temperature, and system RAM telemetry

Prerequisite (Ubuntu / Debian):
  sudo apt install -y python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1
"""

from __future__ import annotations

import argparse
import fcntl
import json
import locale
import math
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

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
        "status_on": "● Online · {ctx} · 127.0.0.1:{port}/v1",
        "status_busy": "⚡ Processing · {ctx} · :{port}",
        "status_ext": "● Online (external) · :{port}",
        "status_starting": "Loading {name} ({ctx})…",
        "status_stopping": "Releasing GPU VRAM…",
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
        "notif_on_body": "Web Chat: {web} ({ctx}). OpenCode synced.",
        "notif_on_body_headless": "API ready on port {port} ({ctx}). OpenCode synced.",
        "notif_off": "Engine Offline",
        "notif_off_body": "GPU VRAM and RAM released.",
        "notif_fail": "Failed to start {name}",
        "notif_ext_title": "{name} is running externally",
        "notif_ext_body": "Not started by Local LLM Dock (port {port}). Stop it from the process/terminal that launched it.",
        "tooltip_ext": "Running externally on port {port} (not managed by Local LLM Dock)",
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
        "status_on": "● Online · {ctx} · 127.0.0.1:{port}/v1",
        "status_busy": "⚡ Processando · {ctx} · :{port}",
        "status_ext": "● Online (externo) · :{port}",
        "status_starting": "Carregando {name} ({ctx})…",
        "status_stopping": "Liberando VRAM da GPU…",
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
        "notif_on_body": "Web Chat: {web} ({ctx}). OpenCode sincronizado.",
        "notif_on_body_headless": "API pronta na porta {port} ({ctx}). OpenCode sincronizado.",
        "notif_off": "Motor Desligado",
        "notif_off_body": "VRAM e RAM liberadas.",
        "notif_fail": "Falha ao iniciar {name}",
        "notif_ext_title": "{name} rodando externamente",
        "notif_ext_body": "Não foi iniciado pelo Local LLM Dock (porta {port}). Pare-o pelo processo/terminal onde foi aberto.",
        "tooltip_ext": "Rodando externamente na porta {port} (não gerenciado pelo Local LLM Dock)",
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


def _draw_four_point_star(
    draw: Any, cx: float, cy: float, outer_r: float, inner_r: float, fill: tuple[int, int, int, int]
) -> None:
    pts: List[tuple[float, float]] = []
    steps = 14
    for q in range(4):
        a0 = q * (math.pi / 2.0) - (math.pi / 2.0)
        a1 = a0 + (math.pi / 2.0)
        p0 = (cx + math.cos(a0) * outer_r, cy + math.sin(a0) * outer_r)
        amid = (a0 + a1) / 2.0
        p1 = (cx + math.cos(amid) * inner_r, cy + math.sin(amid) * inner_r)
        p2 = (cx + math.cos(a1) * outer_r, cy + math.sin(a1) * outer_r)
        for i in range(steps):
            t = i / float(steps)
            u = 1.0 - t
            x = u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0]
            y = u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]
            pts.append((x, y))
    draw.polygon(pts, fill=fill)


def _draw_gradient_polygon(
    base_img: Any,
    pts: List[tuple[float, float]],
    c0: tuple[int, int, int, int],
    c1: tuple[int, int, int, int],
    vertical: bool = False,
) -> Any:
    """Composite a smooth linear-gradient polygon onto base_img (supersampled crisp edges)."""
    from PIL import Image, ImageDraw  # type: ignore

    w, h = base_img.size
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    grad = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    span = h if vertical else w
    for i in range(span):
        t = i / float(max(1, span - 1))
        col = (
            int(c0[0] + (c1[0] - c0[0]) * t),
            int(c0[1] + (c1[1] - c0[1]) * t),
            int(c0[2] + (c1[2] - c0[2]) * t),
            int(c0[3] + (c1[3] - c0[3]) * t),
        )
        if vertical:
            gdraw.line([(0, i), (w, i)], fill=col)
        else:
            gdraw.line([(i, 0), (i, h)], fill=col)
    grad.putalpha(mask)
    return Image.alpha_composite(base_img, grad)


def _render_dock_logo(state: str, frame: int = 0, size: int = 64) -> Any:
    """
    Render a bold, hi-tech geometric emblem inspired by iconic 22px tray marks (like AnyDesk):
      - Zero tiny cluttered details that blur away in the GNOME top bar
      - Interlocked twin cyber-prisms (front solid gradient diamond + rear offset chevron/prism)
        with a sharp negative-space core spark so the silhouette reads crisply at 16px, 22px, and 128px
      - State colors:
          * off      : clean metallic slate/silver
          * on       : vivid electric cyan -> indigo-violet -> emerald core
          * starting : 4-frame rotating amber-gold / cyan energy pulse
          * busy     : 2-frame electric cyan <-> neon violet core pulse
    """
    from PIL import Image, ImageDraw  # type: ignore

    S = 256
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    palettes: Dict[str, Dict[str, Any]] = {
        "off": {
            "front0": (148, 163, 184, 245),
            "front1": (100, 116, 139, 245),
            "back0": (203, 213, 225, 225),
            "back1": (148, 163, 184, 225),
            "core": (241, 245, 249, 240),
            "cut": (15, 23, 42, 0),
        },
        "starting": {
            "front0": (251, 191, 36, 255) if frame % 2 == 0 else (245, 158, 11, 255),
            "front1": (249, 115, 22, 255) if frame % 2 == 0 else (251, 191, 36, 255),
            "back0": (56, 189, 248, 255) if frame in (1, 2) else (253, 224, 71, 255),
            "back1": (245, 158, 11, 255),
            "core": (255, 251, 235, 255),
        },
        "on": {
            "front0": (34, 211, 238, 255),   # electric cyan
            "front1": (99, 102, 241, 255),   # vivid indigo-violet
            "back0": (16, 185, 129, 255),    # bright emerald
            "back1": (56, 189, 248, 255),    # sky cyan
            "core": (248, 250, 252, 255),    # crisp white spark
        },
        "busy": {
            "front0": (56, 189, 248, 255) if frame % 2 == 0 else (192, 132, 252, 255),
            "front1": (124, 58, 237, 255) if frame % 2 == 0 else (34, 211, 238, 255),
            "back0": (34, 211, 238, 255) if frame % 2 == 0 else (52, 211, 153, 255),
            "back1": (168, 85, 247, 255) if frame % 2 == 0 else (59, 130, 246, 255),
            "core": (255, 255, 255, 255),
        },
    }
    p = palettes.get(state, palettes["on"])

    # Geometric twin-prism mark (bold, high-contrast silhouette inspired by AnyDesk)
    # 1. Rear-right dynamic chevron (representing hot-swappable engine dock)
    shift = (0, 6, 12, 6)[frame % 4] if state == "starting" else (4 if (state == "busy" and frame % 2 == 1) else 0)
    rear_outer = [
        (146 + shift, 34),
        (238 + min(8, shift), 128),
        (146 + shift, 222),
        (114 + shift, 190),
        (174 + shift, 128),
        (114 + shift, 66),
    ]
    img = _draw_gradient_polygon(img, rear_outer, p["back0"], p["back1"], vertical=True)

    # 2. Front-left bold diamond prism (core AI compute node)
    front_diamond = [
        (106, 24),
        (194, 128),
        (106, 232),
        (18, 128),
    ]
    img = _draw_gradient_polygon(img, front_diamond, p["front0"], p["front1"], vertical=False)

    # 3. Sharp negative-space inner diamond cutout + luminous center spark (ultra legible at 22px!)
    draw = ImageDraw.Draw(img)
    inner_cut = [
        (106, 76),
        (150, 128),
        (106, 180),
        (62, 128),
    ]
    # Clear alpha inside the diamond cutout so dark/light panels show cleanly through
    cut_mask = Image.new("L", (S, S), 255)
    ImageDraw.Draw(cut_mask).polygon(inner_cut, fill=0)
    r_ch, g_ch, b_ch, a_ch = img.split()
    from PIL import ImageChops  # type: ignore
    a_ch = ImageChops.darker(a_ch, cut_mask)
    img = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch))
    draw = ImageDraw.Draw(img)

    # Crisp geometric core spark inside the negative-space cavity (rotates/pulses when loading/busy)
    spark_r = 26.0 if state in ("on", "busy") else (28.0 if (state == "starting" and frame % 2 == 0) else 22.0)
    if state == "starting":
        # Rotate mini diamond/star 45 deg every frame while loading
        rot = (frame % 2) * (math.pi / 4.0)
        pts = [
            (106 + math.cos(rot + k * math.pi / 2.0) * spark_r, 128 + math.sin(rot + k * math.pi / 2.0) * spark_r)
            for k in range(4)
        ]
        draw.polygon(pts, fill=p["core"])
    else:
        _draw_four_point_star(draw, 106.0, 128.0, outer_r=spark_r, inner_r=spark_r * 0.36, fill=p["core"])

    return img.resize((size, size), Image.Resampling.LANCZOS)


def generate_tray_icons() -> Dict[str, Any]:
    """Generate crisp multi-frame status PNGs (64px tray + 128px HD header/app icon)."""
    fallback = {
        "off": "media-playback-stop",
        "on": "emblem-default",
        "starting_frames": ["emblem-synchronizing"],
        "busy_frames": ["emblem-synchronizing"],
        "off_hd": "",
        "on_hd": "",
        "starting_hd": [],
        "busy_hd": [],
    }
    try:
        import PIL  # noqa: F401
    except Exception:
        return fallback

    ICON_DIR.mkdir(parents=True, exist_ok=True)
    out: Dict[str, Any] = {"starting_frames": [], "busy_frames": [], "starting_hd": [], "busy_hd": []}

    for st in ("off", "on"):
        p64 = ICON_DIR / f"dock-{st}.png"
        p128 = ICON_DIR / f"dock-{st}-hd.png"
        _render_dock_logo(st, 0, size=64).save(p64)
        _render_dock_logo(st, 0, size=128).save(p128)
        out[st] = str(p64)
        out[f"{st}_hd"] = str(p128)

    for fr in range(4):
        p64 = ICON_DIR / f"dock-starting-{fr}.png"
        p128 = ICON_DIR / f"dock-starting-{fr}-hd.png"
        _render_dock_logo("starting", fr, size=64).save(p64)
        _render_dock_logo("starting", fr, size=128).save(p128)
        out["starting_frames"].append(str(p64))
        out["starting_hd"].append(str(p128))

    for fr in range(2):
        p64 = ICON_DIR / f"dock-busy-{fr}.png"
        p128 = ICON_DIR / f"dock-busy-{fr}-hd.png"
        _render_dock_logo("busy", fr, size=64).save(p64)
        _render_dock_logo("busy", fr, size=128).save(p128)
        out["busy_frames"].append(str(p64))
        out["busy_hd"].append(str(p128))

    return out


def install_autostart(lang: str = "") -> int:
    lang_arg = f" --lang {lang}" if lang in ("en", "pt") else ""
    icons = generate_tray_icons()
    icon_dir = Path.home() / ".local" / "share" / "icons"
    icon_dir.mkdir(parents=True, exist_ok=True)
    icon_field = "utilities-terminal"
    src_hd = Path(str(icons.get("on_hd") or ""))
    if src_hd.is_file():
        dst_icon = icon_dir / "local-llm-dock.png"
        dst_icon.write_bytes(src_hd.read_bytes())
        icon_field = str(dst_icon)

    tr = I18N[detect_lang(lang)]
    autostart = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Local LLM Dock\n"
        f"Comment={tr['desktop_comment']}\n"
        f"Exec={sys.executable} {REPO_ROOT / 'scripts' / 'dock_app.py'}{lang_arg}\n"
        f"Path={REPO_ROOT}\n"
        f"Icon={icon_field}\n"
        "Terminal=false\n"
        "Categories=Development;Utility;\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    app_menu = autostart.replace(
        f"Exec={sys.executable} {REPO_ROOT / 'scripts' / 'dock_app.py'}{lang_arg}",
        f"Exec={sys.executable} {REPO_ROOT / 'scripts' / 'dock_app.py'} --show{lang_arg}",
    )
    AUTOSTART_DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    AUTOSTART_DESKTOP.write_text(autostart, encoding="utf-8")
    APP_MENU_DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    APP_MENU_DESKTOP.write_text(app_menu, encoding="utf-8")
    print(f"[OK] Installed autostart: {AUTOSTART_DESKTOP}")
    print(f"[OK] Installed app menu : {APP_MENU_DESKTOP}")
    print(f"[OK] Installed app icon : {icon_field}")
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
    background-image:
        radial-gradient(circle at 18% 6%, rgba(139, 92, 246, 0.24), transparent 50%),
        radial-gradient(circle at 86% 10%, rgba(56, 189, 248, 0.18), transparent 48%),
        linear-gradient(160deg, rgba(16, 22, 38, 0.94), rgba(11, 15, 28, 0.96));
    border-radius: 18px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.62), 0 0 28px rgba(99, 102, 241, 0.22);
    padding: 16px;
}
.glass-shell.is-on {
    border: 1px solid rgba(106, 166, 255, 0.48);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.62), 0 0 34px rgba(99, 102, 241, 0.34), 0 0 20px rgba(52, 211, 153, 0.18);
}
.glass-shell.is-starting {
    border: 1px solid rgba(251, 191, 36, 0.50);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.62), 0 0 30px rgba(245, 158, 11, 0.28);
}
.glass-shell.is-busy {
    border: 1px solid rgba(56, 189, 248, 0.56);
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.62), 0 0 34px rgba(34, 211, 238, 0.32);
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
.card-title { color: #f1f5f9; font-family: "Ubuntu", "Inter", "Sans"; font-size: 12.5px; font-weight: 700; }
.card-badge { color: #7dd3fc; font-family: "Ubuntu Mono", "Monospace"; font-size: 10.5px; font-weight: 700; }
.card-sub { color: #94a3b8; font-family: "Ubuntu", "Inter", "Sans"; font-size: 10.5px; }
.tab-label { color: #cbd5e1; font-family: "Ubuntu", "Inter", "Sans"; font-size: 11.5px; font-weight: 600; }
.tab-label.selected { color: #ffffff; }
.tab-label.running { color: #6ee7b7; }
.pill-label { color: #e2e8f0; font-family: "Ubuntu", "Inter", "Sans"; font-size: 11px; font-weight: 600; }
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
    min-width: 56px;
    min-height: 30px;
    border-radius: 999px;
    background-color: rgba(255, 255, 255, 0.10);
    background-image: none;
    border: 1px solid rgba(255, 255, 255, 0.22);
    color: transparent;
    font-size: 1px;
    transition: all 220ms ease;
}
switch.master-switch:hover {
    border: 1px solid rgba(167, 139, 250, 0.85);
    box-shadow: 0 0 16px rgba(139, 92, 246, 0.45), 0 0 24px rgba(59, 130, 246, 0.25);
}
switch.master-switch:checked {
    background-image: linear-gradient(135deg, #8b5cf6, #3b82f6 52%, #10b981);
    border: 1px solid rgba(110, 231, 183, 0.85);
    box-shadow: 0 0 16px rgba(59, 130, 246, 0.45), 0 0 24px rgba(16, 185, 129, 0.30);
}
switch.master-switch.starting {
    background-image: linear-gradient(135deg, #f59e0b, #fbbf24 55%, #38bdf8);
    border: 1px solid rgba(253, 224, 71, 0.85);
    box-shadow: 0 0 16px rgba(245, 158, 11, 0.48);
}
switch.master-switch slider {
    min-width: 22px;
    min-height: 22px;
    margin: 3px;
    border-radius: 999px;
    background-color: #f8fafc;
    background-image: none;
    border: none;
    box-shadow: 0 1px 5px rgba(0, 0, 0, 0.45);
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
    transition: all 200ms ease;
}
switch.opt-switch:checked {
    background-image: linear-gradient(135deg, #06b6d4, #3b82f6 55%, #8b5cf6);
    border: 1px solid rgba(103, 232, 249, 0.85);
    box-shadow: 0 0 12px rgba(34, 211, 238, 0.40);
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
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # type: ignore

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
    icons = generate_tray_icons()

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

    class GlowGlassCard(Gtk.EventBox):
        """Gemini Glass card/pill with live radial violet -> blue -> cyan pointer glow."""

        def __init__(
            self,
            child: Gtk.Widget,
            on_click: Optional[Callable[[], None]] = None,
            radius: int = 12,
            active: bool = False,
            emerald_ring: bool = False,
        ) -> None:
            super().__init__()
            self.on_click = on_click
            self.radius = radius
            self.active = active
            self.emerald_ring = emerald_ring
            self.hovered = False
            self._last_update = 0.0

            self.outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.inner.pack_start(child, True, True, 0)
            self.outer.pack_start(self.inner, True, True, 0)
            self.add(self.outer)

            self.outer_css = Gtk.CssProvider()
            self.inner_css = Gtk.CssProvider()
            self.outer.get_style_context().add_provider(self.outer_css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
            self.inner.get_style_context().add_provider(self.inner_css, Gtk.STYLE_PROVIDER_PRIORITY_USER)

            self.add_events(
                Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.ENTER_NOTIFY_MASK
                | Gdk.EventMask.LEAVE_NOTIFY_MASK
                | Gdk.EventMask.BUTTON_PRESS_MASK
            )
            self.connect("motion-notify-event", self._on_motion)
            self.connect("enter-notify-event", self._on_enter)
            self.connect("leave-notify-event", self._on_leave)
            self.connect("button-press-event", self._on_press)
            self._apply_idle()

        def _apply_idle(self) -> None:
            r = self.radius
            ri = max(4, r - 2)
            if self.emerald_ring:
                outer_css = (
                    f"box {{ border-radius: {r}px; padding: 1.5px; "
                    "background-image: linear-gradient(135deg, rgba(52, 211, 153, 0.90), "
                    "rgba(59, 130, 246, 0.85) 55%, rgba(167, 139, 250, 0.85)); "
                    "box-shadow: 0 0 14px rgba(16, 185, 129, 0.30); }"
                )
                inner_css = (
                    f"box {{ border-radius: {ri}px; background-color: rgba(16, 24, 42, 0.94); "
                    "background-image: linear-gradient(135deg, rgba(16, 185, 129, 0.18), rgba(59, 130, 246, 0.14)); }"
                )
            elif self.active:
                outer_css = (
                    f"box {{ border-radius: {r}px; padding: 1.5px; "
                    "background-image: linear-gradient(135deg, rgba(167, 139, 250, 0.88), "
                    "rgba(59, 130, 246, 0.82) 55%, rgba(34, 211, 238, 0.85)); "
                    "box-shadow: 0 0 14px rgba(139, 92, 246, 0.28); }"
                )
                inner_css = (
                    f"box {{ border-radius: {ri}px; background-color: rgba(17, 23, 42, 0.94); "
                    "background-image: linear-gradient(135deg, rgba(139, 92, 246, 0.18), rgba(59, 130, 246, 0.12)); }"
                )
            else:
                outer_css = (
                    f"box {{ border-radius: {r}px; padding: 1px; "
                    "background-color: rgba(255, 255, 255, 0.11); background-image: none; box-shadow: none; }"
                )
                inner_css = (
                    f"box {{ border-radius: {ri}px; background-color: rgba(15, 20, 35, 0.88); background-image: none; }}"
                )
            self.outer_css.load_from_data(outer_css.encode("utf-8"))
            self.inner_css.load_from_data(inner_css.encode("utf-8"))

        def _apply_hover(self, x: float, y: float) -> None:
            r = self.radius
            ri = max(4, r - 2)
            px, py = int(x), int(y)
            outer_css = (
                f"box {{ border-radius: {r}px; padding: 1.5px; "
                f"background-image: radial-gradient(circle at {px}px {py}px, "
                "rgba(196, 132, 252, 0.98), rgba(59, 130, 246, 0.92) 44%, "
                "rgba(34, 211, 238, 0.42) 76%, rgba(255, 255, 255, 0.12)); "
                "box-shadow: 0 0 16px rgba(139, 92, 246, 0.40), 0 0 24px rgba(59, 130, 246, 0.22); }"
            )
            inner_css = (
                f"box {{ border-radius: {ri}px; background-color: rgba(16, 22, 40, 0.92); "
                f"background-image: radial-gradient(circle at {px}px {py}px, "
                "rgba(139, 92, 246, 0.28), rgba(59, 130, 246, 0.16) 50%, transparent 84%); }"
            )
            self.outer_css.load_from_data(outer_css.encode("utf-8"))
            self.inner_css.load_from_data(inner_css.encode("utf-8"))

        def _on_enter(self, _w: Any, ev: Any) -> bool:
            self.hovered = True
            if self.on_click is not None:
                win = self.get_window()
                if win:
                    win.set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "pointer"))
            self._apply_hover(ev.x, ev.y)
            return False

        def _on_motion(self, _w: Any, ev: Any) -> bool:
            if not self.hovered:
                return False
            now = time.monotonic()
            if now - self._last_update < 0.025:
                return False
            self._last_update = now
            self._apply_hover(ev.x, ev.y)
            return False

        def _on_leave(self, *_args: Any) -> bool:
            self.hovered = False
            win = self.get_window()
            if win:
                win.set_cursor(None)
            self._apply_idle()
            return False

        def _on_press(self, _w: Any, ev: Any) -> bool:
            if ev.button == 1 and self.on_click is not None:
                self.on_click()
                return True
            return False

    class ProfileEditorDialog(Gtk.Dialog):
        def __init__(self, parent: Gtk.Window, store: DockStore, on_saved: Any, on_closed: Any) -> None:
            super().__init__(title=tr["editor_title"], transient_for=parent, flags=0)
            self.store = store
            self.on_saved = on_saved
            self.on_closed = on_closed
            self.set_default_size(760, 620)
            self.get_style_context().add_class("editor-dialog")
            self.current_id: str = store.active_profile_id
            self.connect("destroy", lambda _w: self.on_closed())

            box = self.get_content_area()
            box.set_border_width(12)
            box.set_spacing(10)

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
            self.e_port = _add_entry("API Port (e.g. 19238 or 19240)")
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
            dlg = Gtk.FileChooserDialog(title="Select Directory", parent=self, action=Gtk.FileChooserAction.SELECT_FOLDER)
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
                    "port": 19240 + idx,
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
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.ctrl = ctrl
            self._shown_at: float = 0.0
            self.set_title(tr["app_title"])
            self.set_decorated(False)
            self.set_resizable(False)
            self.set_keep_above(True)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.get_style_context().add_class("dock-window")
            screen = self.get_screen()
            visual = screen.get_rgba_visual()
            if visual is not None and screen.is_composited():
                self.set_visual(visual)
            self.set_app_paintable(True)
            self.set_size_request(424, -1)

            self.add_events(Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.FOCUS_CHANGE_MASK)
            self.connect("delete-event", lambda _w, _e: (self.hide(), True)[1])
            self.connect("key-press-event", lambda _w, e: (self.hide(), True)[1] if e.keyval == Gdk.KEY_Escape else False)
            self.connect("focus-out-event", self._on_focus_out)

            outer_pad = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            outer_pad.set_margin_top(10)
            outer_pad.set_margin_bottom(12)
            outer_pad.set_margin_start(12)
            outer_pad.set_margin_end(12)
            self.add(outer_pad)

            self.shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=11)
            self.shell.get_style_context().add_class("glass-shell")
            outer_pad.pack_start(self.shell, True, True, 0)

            # Header: Custom Emblem Logo + Title + Animated Spinner/Status + Master Switch
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            self.header_icon = Gtk.Image()
            self.set_header_logo("off", 0)
            hdr.pack_start(self.header_icon, False, False, 0)

            hdr_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            self.title_lbl = Gtk.Label(label=tr["app_title"], xalign=0)
            self.title_lbl.get_style_context().add_class("title-main")

            st_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
            self.spinner = Gtk.Spinner()
            self.spinner.set_size_request(13, 13)
            self.status_lbl = Gtk.Label(label="○ Offline", xalign=0)
            self.status_lbl.get_style_context().add_class("title-sub")
            st_row.pack_start(self.spinner, False, False, 0)
            st_row.pack_start(self.status_lbl, False, False, 0)

            hdr_left.pack_start(self.title_lbl, False, False, 0)
            hdr_left.pack_start(st_row, False, False, 0)
            hdr.pack_start(hdr_left, True, True, 0)

            self._ignore_master = False
            self.master_sw = Gtk.Switch()
            self.master_sw.get_style_context().add_class("master-switch")
            self.master_sw.set_valign(Gtk.Align.CENTER)
            self.master_sw.connect("state-set", self._on_master_state_set)
            hdr.pack_end(self.master_sw, False, False, 0)
            self.shell.pack_start(hdr, False, False, 0)

            # Engine Profiles Switcher (Gemini Glass pills)
            eng_lbl = Gtk.Label(label=tr["section_engines"], xalign=0)
            eng_lbl.get_style_context().add_class("section-label")
            self.shell.pack_start(eng_lbl, False, False, 0)
            self.profile_bar = Gtk.FlowBox()
            self.profile_bar.set_selection_mode(Gtk.SelectionMode.NONE)
            self.profile_bar.set_max_children_per_line(3)
            self.profile_bar.set_column_spacing(6)
            self.profile_bar.set_row_spacing(6)
            self.shell.pack_start(self.profile_bar, False, False, 0)

            # Context Presets Grid (2 columns, Gemini Glass hover cards)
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
            tel_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            tel_inner.set_margin_top(9)
            tel_inner.set_margin_bottom(9)
            tel_inner.set_margin_start(11)
            tel_inner.set_margin_end(11)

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
            tel_inner.pack_start(vrow, False, False, 0)
            tel_inner.pack_start(self.vram_bar, False, False, 0)

            rrow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            rl = Gtk.Label(label="RAM", xalign=0)
            rl.get_style_context().add_class("metric-label")
            self.ram_val = Gtk.Label(label="—", xalign=1)
            self.ram_val.get_style_context().add_class("metric-val")
            rrow.pack_start(rl, False, False, 0)
            rrow.pack_end(self.ram_val, False, False, 0)
            self.ram_bar = Gtk.ProgressBar()
            tel_inner.pack_start(rrow, False, False, 0)
            tel_inner.pack_start(self.ram_bar, False, False, 0)

            self.shared_lbl = Gtk.Label(label="", xalign=0)
            self.shared_lbl.get_style_context().add_class("card-sub")
            tel_inner.pack_start(self.shared_lbl, False, False, 0)
            self.shell.pack_start(GlowGlassCard(tel_inner, on_click=None, radius=13, active=False), False, False, 0)

            # Bottom Action Row (Gemini Glass hover pills)
            act = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            act.set_homogeneous(True)
            for lbl_txt, cb, primary in (
                (tr["btn_web"], lambda: self.ctrl.open_web(), True),
                (tr["btn_copy"], lambda: self.ctrl.copy_api(), False),
                (tr["btn_log"], lambda: self.ctrl.open_log(), False),
                (f"⚙ {tr['btn_settings']}", lambda: self.ctrl.open_settings(self), False),
                (tr["btn_close"], self.hide, False),
            ):
                pl = Gtk.Label(label=lbl_txt)
                pl.set_margin_top(7)
                pl.set_margin_bottom(7)
                pl.set_margin_start(4)
                pl.set_margin_end(4)
                pl.get_style_context().add_class("pill-label")
                act.pack_start(GlowGlassCard(pl, on_click=cb, radius=10, active=primary), True, True, 0)
            self.shell.pack_start(act, False, False, 0)

        def set_header_logo(self, state: str, frame: int = 0) -> None:
            path = ""
            if state in ("starting", "stopping") and icons.get("starting_hd"):
                arr = icons["starting_hd"]
                path = arr[frame % len(arr)]
            elif state == "busy" and icons.get("busy_hd"):
                arr = icons["busy_hd"]
                path = arr[frame % len(arr)]
            elif state == "on":
                path = str(icons.get("on_hd") or "")
            else:
                path = str(icons.get("off_hd") or "")
            if path and Path(path).is_file():
                try:
                    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 38, 38, True)
                    self.header_icon.set_from_pixbuf(pb)
                except Exception:
                    pass

        def _on_focus_out(self, *_args: Any) -> bool:
            if getattr(self.ctrl, "settings_open", False):
                return False
            if time.monotonic() - self._shown_at < 0.30:
                return False
            if self.get_visible():
                self.hide()
            return False

        def position_top_right(self) -> None:
            try:
                disp = Gdk.Display.get_default()
                mon = disp.get_primary_monitor() if disp is not None else None
                if mon is None and disp is not None and disp.get_n_monitors() > 0:
                    mon = disp.get_monitor(0)
                if mon is not None:
                    geo = mon.get_geometry()
                    _min_w, nat_w = self.get_preferred_width()
                    w = max(424, nat_w)
                    self.move(geo.x + geo.width - w - 12, geo.y + 38)
            except Exception:
                pass

        def _on_master_state_set(self, _sw: Any, desired: bool) -> bool:
            if self._ignore_master:
                return False
            if desired:
                self.ctrl.start_selected_async()
            else:
                self.ctrl.stop_async()
            return True

        def rebuild_profile_controls(self, store: DockStore, running_id: Optional[str]) -> None:
            active = store.get_profile()
            sel_ctx = store.get_selected_ctx(active)
            tstate = store.get_toggle_state(active)

            # 1. Profile Tabs (Gemini Glass)
            for ch in self.profile_bar.get_children():
                self.profile_bar.remove(ch)
            for p in store.profiles:
                is_run = p.id == running_id
                is_sel = p.id == active.id
                dot = "● " if is_run else ""
                lbl = Gtk.Label(label=f"{dot}{p.name}")
                lbl.set_margin_top(6)
                lbl.set_margin_bottom(6)
                lbl.set_margin_start(10)
                lbl.set_margin_end(10)
                lsc = lbl.get_style_context()
                lsc.add_class("tab-label")
                if is_sel:
                    lsc.add_class("selected")
                if is_run:
                    lsc.add_class("running")
                card = GlowGlassCard(
                    lbl,
                    on_click=lambda pid=p.id: self.ctrl.select_profile(pid),
                    radius=10,
                    active=is_sel,
                    emerald_ring=is_run,
                )
                self.profile_bar.add(card)
            self.profile_bar.show_all()

            # 2. Context Presets Grid (Gemini Glass)
            for ch in self.preset_grid.get_children():
                self.preset_grid.remove(ch)
            for idx, pr in enumerate(active.presets):
                vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                vb.set_margin_top(8)
                vb.set_margin_bottom(8)
                vb.set_margin_start(10)
                vb.set_margin_end(10)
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
                card = GlowGlassCard(
                    vb,
                    on_click=lambda c=pr.ctx: self.ctrl.select_ctx(c),
                    radius=12,
                    active=(pr.ctx == sel_ctx),
                )
                self.preset_grid.attach(card, idx % 2, idx // 2, 1, 1)
            self.preset_grid.show_all()

            # 3. Dynamic Toggles
            for ch in self.toggles_box.get_children():
                self.toggles_box.remove(ch)
            if active.toggles:
                self.toggles_lbl.show()
                self.toggles_box.show()
                for tog in active.toggles:
                    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    row.set_margin_top(8)
                    row.set_margin_bottom(8)
                    row.set_margin_start(11)
                    row.set_margin_end(11)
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
                    self.toggles_box.pack_start(GlowGlassCard(row, on_click=None, radius=12, active=False), False, False, 0)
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
            anim_frame: int = 0,
        ) -> None:
            ctx_s = format_ctx_short(ctx)
            is_this_managed = running_profile is not None and running_profile.id == profile.id
            is_this_running = (is_this_managed and state in ("on", "busy", "starting")) or external_online

            self.title_lbl.set_text(profile.name)
            st_sc = self.status_lbl.get_style_context()
            sh_sc = self.shell.get_style_context()
            sw_sc = self.master_sw.get_style_context()
            for cls in ("online", "busy", "starting"):
                st_sc.remove_class(cls)
            for cls in ("is-on", "is-starting", "is-busy"):
                sh_sc.remove_class(cls)
            sw_sc.remove_class("starting")

            logo_state = "off"
            spinning = False
            if state == "stopping":
                self.status_lbl.set_text(tr["status_stopping"])
                st_sc.add_class("starting")
                sh_sc.add_class("is-starting")
                sw_sc.add_class("starting")
                logo_state = "starting"
                spinning = True
            elif is_this_managed and state == "starting":
                self.status_lbl.set_text(tr["status_starting"].format(name=profile.name, ctx=ctx_s))
                st_sc.add_class("starting")
                sh_sc.add_class("is-starting")
                sw_sc.add_class("starting")
                logo_state = "starting"
                spinning = True
            elif is_this_managed and state == "busy":
                self.status_lbl.set_text(tr["status_busy"].format(ctx=ctx_s, port=profile.port))
                st_sc.add_class("busy")
                sh_sc.add_class("is-busy")
                logo_state = "busy"
            elif is_this_managed and state == "on":
                self.status_lbl.set_text(tr["status_on"].format(ctx=ctx_s, port=profile.port))
                st_sc.add_class("online")
                sh_sc.add_class("is-on")
                logo_state = "on"
            elif external_online:
                self.status_lbl.set_text(tr["status_ext"].format(port=profile.port))
                st_sc.add_class("online")
                sh_sc.add_class("is-on")
                logo_state = "on"
            elif running_profile is not None and state in ("on", "busy", "starting"):
                self.status_lbl.set_text(tr["status_other_on"].format(other=running_profile.name))
                logo_state = "off"
            else:
                self.status_lbl.set_text(tr["status_off"].format(ctx=ctx_s, port=profile.port))
                logo_state = "off"

            if spinning:
                self.spinner.show()
                self.spinner.start()
            else:
                self.spinner.stop()
                self.spinner.hide()

            self.set_header_logo(logo_state, anim_frame)

            self._ignore_master = True
            self.master_sw.set_active(is_this_running)
            self.master_sw.set_state(is_this_running)
            if state == "stopping":
                self.master_sw.set_sensitive(False)
                self.master_sw.set_tooltip_text(None)
            elif external_online and not is_this_managed:
                self.master_sw.set_sensitive(False)
                self.master_sw.set_tooltip_text(tr["tooltip_ext"].format(port=profile.port))
            else:
                self.master_sw.set_sensitive(True)
                self.master_sw.set_tooltip_text(None)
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
            if self.get_visible():
                self.hide()
            else:
                if hasattr(self.ctrl, "sync_visuals_now"):
                    self.ctrl.sync_visuals_now()
                self._shown_at = time.monotonic()
                self.show_all()
                # Re-hide spinner if not currently spinning
                if not self.spinner.get_property("active"):
                    self.spinner.hide()
                self.position_top_right()
                self.present()

    # Screenshot mode (English preview for docs)
    if screenshot_path:
        store = DockStore(active_profile_id="strata-qwen4", profiles=build_sample_profiles())
        if screenshot_profile and any(p.id == screenshot_profile for p in store.profiles):
            store.active_profile_id = screenshot_profile

        class _ShotCtrl:
            settings_open = False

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
        win.spinner.hide()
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
            self.external_online: Dict[str, bool] = {}
            self._poll_lock = threading.Lock()
            self._poll_pending: bool = False
            self.settings_open: bool = False
            self._anim_frame: int = 0
            self._last_anim_state: str = "off"
            self._last_icon_path: str = ""
            self._last_menu_sig: Any = None
            self._last_telemetry: tuple[
                Optional[float], Optional[float], Optional[int], Optional[float], Optional[float], Optional[float]
            ] = (None, None, None, None, None, None)
            self.panel = DockGlassWindow(self)
            self.panel.rebuild_profile_controls(self.store, running_id=None)

            self.indicator = None
            if AppIndicator is not None:
                self.indicator = AppIndicator.Indicator.new(
                    "local-llm-dock",
                    str(icons["off"]),
                    AppIndicator.IndicatorCategory.APPLICATION_STATUS,
                )
                self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
                self.indicator.set_title("Local LLM Dock")
                self._rebuild_menu()

            if show_on_start:
                self.panel.toggle_visibility()

            GLib.timeout_add(2000, self._poll_tick)
            GLib.timeout_add(340, self._anim_tick)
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
                is_this = self.mgr.running_profile_id == p.id
                ext = self.external_online.get(p.id, False)
                if is_this and self.mgr.state == "starting":
                    badge = "◐ Loading…"
                elif is_this and self.mgr.state == "stopping":
                    badge = "◐ Stopping…"
                elif is_this and self.mgr.state in ("on", "busy"):
                    badge = "● ON"
                elif ext:
                    badge = "● EXT"
                else:
                    badge = "○ OFF"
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
            self._menu = menu
            self.indicator.set_menu(menu)
            # Middle-click (scroll wheel click) on tray icon toggles Glass Panel open/closed!
            self.indicator.set_secondary_activate_target(it_open)

        def _set_tray_icon(self, icon_path: str, desc: str, force: bool = False) -> None:
            if self.indicator is None or not icon_path:
                return
            if (not force) and icon_path == self._last_icon_path:
                return
            self._last_icon_path = icon_path
            self.indicator.set_icon_full(icon_path, desc)

        def _confirm_settled_icon(self) -> bool:
            """Re-assert settled tray icon once after leaving an animated state (prevents GNOME Shell stale frames)."""
            st, _, _ = self.mgr.snapshot()
            if st in ("starting", "stopping", "busy"):
                return False
            if st == "on" or any(self.external_online.values()):
                self._set_tray_icon(str(icons["on"]), "on", force=True)
            else:
                self._set_tray_icon(str(icons["off"]), "off", force=True)
            return False

        def sync_visuals_now(self, force_icon: bool = False) -> None:
            vu, vt, tc, ru, ra, rt = self._last_telemetry
            self._apply_poll(vu, vt, tc, ru, ra, rt, force_icon=force_icon)

        def _anim_tick(self) -> bool:
            """Drives smooth multi-frame tray + header emblem animations during starting/stopping/busy."""
            st, _, _ = self.mgr.snapshot()
            prev = self._last_anim_state
            self._last_anim_state = st
            if st in ("starting", "stopping"):
                self._anim_frame = (self._anim_frame + 1) % 4
                frames = icons.get("starting_frames") or [icons["off"]]
                self._set_tray_icon(str(frames[self._anim_frame % len(frames)]), "starting")
                if self.panel.get_visible():
                    self.panel.set_header_logo("starting", self._anim_frame)
            elif st == "busy":
                # Pulse every ~680ms (every 2 ticks)
                self._anim_frame = (self._anim_frame + 1) % 4
                idx = (self._anim_frame // 2) % 2
                frames = icons.get("busy_frames") or [icons["on"]]
                self._set_tray_icon(str(frames[idx % len(frames)]), "busy")
                if self.panel.get_visible():
                    self.panel.set_header_logo("busy", idx)
            else:
                leaving_anim = prev in ("starting", "stopping", "busy")
                if leaving_anim:
                    self.sync_visuals_now(force_icon=True)
                    GLib.timeout_add(450, self._confirm_settled_icon)
                elif st == "on" or any(self.external_online.values()):
                    self._set_tray_icon(str(icons["on"]), "on")
                else:
                    self._set_tray_icon(str(icons["off"]), "off")
            return True

        def _menu_toggle_profile(self, pid: str) -> None:
            cur_state, cur_run_id, _ = self.mgr.snapshot()
            if cur_state == "stopping":
                return
            self.select_profile(pid)
            if cur_run_id == pid and cur_state in ("on", "busy", "starting"):
                self.stop_async()
            elif self.external_online.get(pid, False):
                prof = self.store.get_profile(pid)
                send_notification(
                    tr["notif_ext_title"].format(name=prof.name),
                    tr["notif_ext_body"].format(port=prof.port),
                )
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
                ok, msg = self.mgr.start_profile_sync(
                    prof, ctx, tstate, on_status=lambda _s: GLib.idle_add(self._on_lifecycle_change)
                )
                if ok:
                    web_url = prof.resolve_url(prof.web_url).strip() if prof.web_url else ""
                    if web_url:
                        body = tr["notif_on_body"].format(web=web_url, ctx=format_ctx_short(ctx))
                    else:
                        body = tr["notif_on_body_headless"].format(port=prof.port, ctx=format_ctx_short(ctx))
                    send_notification(tr["notif_on"].format(name=prof.name), body)
                elif msg != "Cancelled":
                    send_notification(tr["notif_fail"].format(name=prof.name), msg)
                GLib.idle_add(self._on_lifecycle_change)

            threading.Thread(target=_worker, daemon=True).start()

        def stop_async(self) -> None:
            def _worker() -> None:
                GLib.idle_add(self._on_lifecycle_change)
                stopped = self.mgr.stop_sync(wait_vram=False)
                if stopped:
                    send_notification(tr["notif_off"], tr["notif_off_body"])
                GLib.idle_add(self._on_lifecycle_change)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_lifecycle_change(self) -> bool:
            self.panel.rebuild_profile_controls(self.store, running_id=self.mgr.running_profile_id)
            self._rebuild_menu()
            self.sync_visuals_now(force_icon=True)
            st, _, _ = self.mgr.snapshot()
            if st not in ("starting", "stopping", "busy"):
                GLib.timeout_add(450, self._confirm_settled_icon)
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
            self.settings_open = True
            ProfileEditorDialog(
                parent,
                self.store,
                on_saved=self._on_lifecycle_change,
                on_closed=lambda: setattr(self, "settings_open", False),
            )

        def _poll_tick(self) -> bool:
            def _bg() -> None:
                if not self._poll_lock.acquire(blocking=False):
                    self._poll_pending = True
                    return
                try:
                    while True:
                        self._poll_pending = False
                        _, vu, vt, tc = get_gpu_telemetry()
                        ru, ra, rt = get_ram_telemetry()
                        ext_map: Dict[str, bool] = {}

                        # Reconcile if a managed server exited unexpectedly outside stop_sync
                        self.mgr.reconcile_exited()

                        for p in list(self.store.profiles):
                            cur_state, cur_run_id, managed_alive = self.mgr.snapshot()
                            if cur_run_id == p.id and cur_state in ("starting", "stopping"):
                                # Never misclassify our own booting/stopping server as an external server
                                ext_map[p.id] = False
                                continue
                            is_managed_target = cur_run_id == p.id and managed_alive
                            st, mid = probe_profile(p, timeout_s=0.6, allow_tcp_busy=is_managed_target)
                            post_state, post_run_id, post_alive = self.mgr.snapshot()
                            if post_run_id == p.id and (post_alive or post_state in ("starting", "stopping")):
                                if post_alive and post_state in ("on", "busy"):
                                    self.mgr.update_live_probe(p.id, st, mid)
                                ext_map[p.id] = False
                            else:
                                ext_map[p.id] = st in ("idle", "busy")
                        self.external_online = ext_map
                        GLib.idle_add(self._apply_poll, vu, vt, tc, ru, ra, rt)
                        if not self._poll_pending:
                            break
                finally:
                    self._poll_lock.release()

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
            force_icon: bool = False,
        ) -> bool:
            self._last_telemetry = (vu, vt, tc, ru, ra, rt)
            prof = self.store.get_profile()
            cur_state, cur_run_id, _ = self.mgr.snapshot()
            run_prof = next((p for p in self.store.profiles if p.id == cur_run_id), None)
            self.panel.update_telemetry_and_status(
                profile=prof,
                running_profile=run_prof,
                state=cur_state,
                ctx=self.store.get_selected_ctx(prof),
                external_online=self.external_online.get(prof.id, False),
                vram_used=vu,
                vram_tot=vt,
                temp_c=tc,
                ram_used=ru,
                ram_avail=ra,
                ram_tot=rt,
                anim_frame=self._anim_frame,
            )

            # Keep left-click indicator menu 100% synced whenever live state changes
            sig = (
                cur_state,
                cur_run_id,
                tuple((p.id, bool(self.external_online.get(p.id, False))) for p in self.store.profiles),
            )
            if sig != self._last_menu_sig:
                self._last_menu_sig = sig
                self._rebuild_menu()
                self.panel.rebuild_profile_controls(self.store, running_id=cur_run_id)

            if cur_state in ("starting", "stopping", "busy"):
                pass  # driven smoothly by _anim_tick
            elif cur_state == "on" or any(self.external_online.values()):
                self._set_tray_icon(str(icons["on"]), "on", force=force_icon)
            else:
                self._set_tray_icon(str(icons["off"]), "off", force=force_icon)
            return False

        def _refresh_ui(self) -> bool:
            self._poll_tick()
            return False

        def on_quit(self, _item: Any) -> None:
            if self.mgr.is_managed_running():
                self.mgr.stop_sync(wait_vram=False)
            try:
                if PID_PATH.is_file() and PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
                    PID_PATH.unlink(missing_ok=True)
            except Exception:
                pass
            Gtk.main_quit()

    app = LocalLLMDockApp()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, lambda: (app.panel.toggle_visibility(), True)[1])
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: (app.on_quit(None), False)[1])
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: (app.on_quit(None), False)[1])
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
