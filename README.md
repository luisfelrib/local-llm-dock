<div align="center">

<img src="docs/assets/banner.svg" alt="local-llm-dock — Multi-Engine Dark Glass Control Center" width="880" />

<br/><br/>

[![License: MIT](https://img.shields.io/badge/License-MIT-34d399?style=for-the-badge)](LICENSE)
[![GTK3 + Stdlib](https://img.shields.io/badge/GTK3_Native-Zero_Pip_Deps-6366f1?style=for-the-badge&logo=python&logoColor=white)](scripts/dock_app.py)
[![Desktop](https://img.shields.io/badge/Ubuntu_%2F_GNOME-System_Tray-3b82f6?style=for-the-badge&logo=ubuntu&logoColor=white)](scripts/dock_app.py)
[![OpenCode Sync](https://img.shields.io/badge/OpenCode_v2-Auto_Sync-10b981?style=for-the-badge)](scripts/dock_config.py)

<p>
  <strong>A lightweight, zero-pip, multi-engine Dark Glass Control Center &amp; System Tray for your local LLM home lab on Linux.</strong><br/>
  Plug in <strong>JetBrains Strata</strong>, <strong><code>llama.cpp</code></strong>, <strong><code>ik_llama.cpp</code></strong>, <strong>vLLM</strong>, or any custom server — switch engines in 1 click with automatic GPU VRAM handoff &amp; OpenCode sync.
</p>

<p>
  <a href="#companion-inference-labs-plug--play">Companion Labs</a> ·
  <a href="#high-level-architecture">Architecture</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#what-it-does">Features</a> ·
  <a href="#key-make-commands">Commands</a>
</p>

</div>

---

Instead of hardcoding a desktop tray into every inference repository, `local-llm-dock` acts as your single configurable dock in the top bar: edit each engine's working directory, start command, context presets, measured `tok/s` badges, and toggles right inside the UI, and switch between them cleanly without ever fighting over GPU VRAM.

<p align="center">
  <img src="docs/assets/dock-glass-panel.png" alt="local-llm-dock Glass Control Center showing multi-engine profile switcher, context presets with measured tok/s, Vision toggle, live GPU VRAM/temp & RAM telemetry, and shared models directory" width="430" />
</p>

---

## Companion Inference Labs (Plug & Play)

`local-llm-dock` doesn't bundle inference binaries or model weights — it orchestrates the server labs you install alongside it. Both sibling labs below ship a ready-to-import `dock-profile.json` manifest and share the same `~/.local/share/llm-models` weights folder with **zero file duplication**:

| Companion Lab | Engine & Strength | Verified Speed (`RTX 3060 12 GB`) | Plug into Dock |
| :--- | :--- | :--- | :--- |
| **[strata-lab](https://github.com/luisfelrib/strata-lab)** *(Qwen4)* | **JetBrains Strata + Slim DFlash2** (`SM >= 8.0` RTX, 12–32 GB VRAM, 304K–500K + Vision ON, Dark-Glass Web Chat) | **`116–177 tok/s`** decode · **`1,664–2,318 tok/s`** prefill · **`101 tok/s` @ `328.7K` filled** | `make import-lab LAB=../strata-lab` |
| **[strata-lab](https://github.com/luisfelrib/strata-lab)** *(NemoChonk 95B)* | **Upstream Strata `0.1.94` + DMTP-5** (`ISTA-DASLab GSQ-RCO IQ2_XXS`, `8/8` coding, OpenCode `tool_calls`, built-in Web UI) | **`56–65 tok/s`** (`64K`, `83–86%` VRAM hit, `>= 1.1 GiB` free VRAM) | `make import-lab LAB=../strata-lab/dock-profile-nemochonk.json` |
| **[qwen4-turing-lab](https://github.com/luisfelrib/qwen4-turing-lab)** | **Mainline `llama.cpp` + `ik_llama.cpp`** (6 GB GTX Turing `SM 7.5` to 24 GB RTX & macOS, generic GGUFs, `<100 ms` Cybersec LoRA toggle) | **`68–101 tok/s`** (`12 GB`) · **`38–42 tok/s`** (`6 GB Turing`) | `make import-lab LAB=../qwen4-turing-lab` |
| **Any Custom Server** | `vLLM`, `ollama`, `llama-server`, custom Python/Docker command | Whatever your server delivers | Click **`⚙ Profiles → + New`** in the Glass Panel |

---

## High-Level Architecture

<p align="center">
  <img src="docs/assets/architecture.svg" alt="Local LLM Home Lab high-level architecture diagram" width="880" />
</p>

Full module organization and exclusive GPU handoff sequence diagrams (Mermaid): **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

---

## Quick Start

**Prerequisite (Ubuntu / Debian):**
```bash
sudo apt install -y python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1
```

**Install & plug in your labs:**
```bash
git clone https://github.com/luisfelrib/local-llm-dock.git
cd local-llm-dock
make install-hooks                       # activate deterministic Git privacy & syntax guard
make import-lab LAB=../strata-lab                              # imports Qwen4 · Strata (1 click)
make import-lab LAB=../strata-lab/dock-profile-nemochonk.json  # imports NemoChonk · 95B (1 click)
make import-lab LAB=../qwen4-turing-lab                        # imports Qwen4 · llama.cpp (1 click)
make dock-show                           # launches top-bar icon + opens Glass Control Center
```

Want it to start quietly next to Wi-Fi on login (0 MB VRAM until flipped ON)?
```bash
make install   # creates ~/.config/autostart/local-llm-dock.desktop + app menu launcher
```

---

## What It Does

1. **Multi-Profile Switcher with Automatic GPU Exclusivity:**
   - Every profile lives in `~/.config/local-llm-dock/profiles.json` (see [examples/profiles.example.json](examples/profiles.example.json)).
   - Flipping **ON** `Qwen4 · Strata` while `Qwen4 · llama.cpp` is running automatically terminates the previous server process group, waits cleanly for GPU VRAM to drop, boots the new engine, and spawns its optional Web UI companion (`scripts/web_chat.py` on `:19239` for headless Strata!).
2. **100% Configurable Right Inside the Panel (`⚙ Profiles`):**
   - Edit **Profile Name**, **Working Directory**, **Port**, **Web Chat URL**, **Health URL**, **Start Command** (`{port}`, `{ctx}`, `{vision}`, `{cyber}`, or any custom toggle placeholder), **Context Presets** (`label | ctx | speed_hint | note`), and **Toggles** (`key | label | on | off | default | description`).
   - Add new labs in one click via **`+ Import Lab`** (reads any folder's `dock-profile.json`), duplicate an existing profile (e.g. a second `llama.cpp` profile for a lightweight 9B GGUF), or edit `~/.config/local-llm-dock/profiles.json` directly.
3. **Automatic OpenCode v2 / v1 Sync:**
   - Whenever you switch engines, contexts (`128K` ↔ `304K` ↔ `500K`), or Vision (`ON` ↔ `OFF`), `local-llm-dock` updates `~/.config/opencode/opencode.json` (`baseURL`, live `/v1/models` ID, `limit.context`, and `capabilities.input`) so your coding agent tracks the active engine automatically.
4. **Shared Model Storage Visibility (`~/.local/share/llm-models`):**
   - Reads and edits `~/.config/local-llm-lab/storage.json` — the shared XDG model folder convention used by `strata-lab` and `qwen4-turing-lab` so GGUF weights, the `10.73 GiB` Engram shard (hardlinked), and `mmproj-BF16.gguf` are stored **once** on disk.
5. **Zero Bloat & Privacy First:**
   - Pure Python 3 stdlib + native GTK3 (`~25 MB` RAM idle, `0 MB` VRAM idle — no Electron, no PyQt, no `pip`).
   - Ships with `scripts/git_guard.py` + `.githooks/` blocking personal paths, secrets, and model binaries.

---

## Writing a `dock-profile.json` for Your Own Lab

Drop a `dock-profile.json` in the root of any local inference repo so `local-llm-dock` can import it with `make import-lab LAB=...` or **`⚙ Profiles → + Import Lab`**:

```json
{
  "schema_version": 1,
  "id": "my-local-model",
  "name": "Qwen3.5 · 9B",
  "subtitle": "Fast daily coding model (llama.cpp)",
  "port": 19242,
  "health_url": "http://127.0.0.1:{port}/health",
  "api_base_url": "http://127.0.0.1:{port}/v1",
  "web_url": "http://127.0.0.1:{port}",
  "start_cmd": ["llama-server", "-m", "models/Qwen3.5-9B-Q4_K_M.gguf", "--port", "{port}", "-c", "{ctx}", "-ngl", "99"],
  "default_ctx": 32768,
  "presets": [
    {"label": "16K", "ctx": 16384, "speed_hint": "~110 t/s", "note": "Compact"},
    {"label": "32K", "ctx": 32768, "speed_hint": "~105 t/s", "note": "Daily coding"}
  ],
  "toggles": [],
  "opencode": {"enabled": true, "provider_key": "local-llm", "model_id": "auto"}
}
```

---

## Key Make Commands

| Command | Purpose |
| :--- | :--- |
| `make dock` / `make dock-show` | Start top-bar tray · start and open the floating Glass Panel immediately |
| `make import-lab LAB=../strata-lab` | Import a sibling lab's `dock-profile.json` into `~/.config/local-llm-dock/profiles.json` |
| `make install` / `make uninstall` | Install or remove login autostart (`~/.config/autostart/`) and app menu shortcut |
| `make screenshot` | Regenerate `docs/assets/dock-glass-panel.png` in English |
| `make test` | Run pure-stdlib unit tests + `py_compile` |
| `make install-hooks` / `make privacy-check` | Activate Git privacy/syntax hooks · audit `HEAD` with `scripts/git_guard.py` |

---

## License

MIT ([LICENSE](LICENSE)) — built to pair with **[strata-lab](https://github.com/luisfelrib/strata-lab)** and **[qwen4-turing-lab](https://github.com/luisfelrib/qwen4-turing-lab)**.
