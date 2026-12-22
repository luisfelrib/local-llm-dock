# AGENTS.md — Repository Guide for AI Coding Agents (`local-llm-dock`)

`local-llm-dock` is a lightweight, zero-pip, config-driven **GTK3 Glass Control Center & System Tray** for Ubuntu/GNOME that manages multiple local LLM server engines from one place (e.g. `strata-lab`, `qwen4-turing-lab`, `llama.cpp`, `vLLM`, or any custom OpenAI-compatible server).

## Core Constraints (Do Not Break)
- **Zero third-party pip dependencies:** pure Python 3 stdlib + system GTK3 + `AyatanaAppIndicator3` + optional system Pillow (no Electron, no PyQt, no `python3-gi-cairo`, no `pip` installs).
- **Engine-agnostic & config-driven:** never hardcode personal machine paths or lock the UI to a single engine. Profiles live in `~/.config/local-llm-dock/profiles.json` and can be imported from any sibling lab's `dock-profile.json` or created/edited in the built-in Settings dialog.
- **Exclusive GPU VRAM handoff:** starting Profile B must always cleanly terminate Profile A (process-group kill + brief VRAM release wait) before booting Profile B.
- **No `shell=True` execution:** render `start_cmd` and `web_companion_cmd` strictly as argv lists via `dock_config.render_command`.
- **Language:** keep all repository Markdown docs, commit messages, and `--screenshot` previews in **English** (auto-detecting `pt_*` locale only in the live GTK UI).
- **Privacy & Hygiene:** never commit personal paths, secrets, `.private-denylist`, model weights, or logs. Never bypass Git hooks (`--no-verify` is forbidden).

## Key Files
- `scripts/dock_config.py` — `EngineProfile` / `ProfilePreset` / `ProfileToggle` schema, `~/.config/local-llm-dock/profiles.json` persistence, `dock-profile.json` lab importer, argv placeholder rendering, shared model storage config (`~/.config/local-llm-lab/storage.json`), and OpenCode v2/v1 sync.
- `scripts/dock_engine.py` — exclusive process-group lifecycle manager, optional companion Web UI lifecycle, HTTP health/models prober, and live `nvidia-smi` / `/proc/meminfo` telemetry.
- `scripts/dock_app.py` — GTK3 Dark Glass Control Center, top-bar AppIndicator, in-app Profile & Storage Editor dialog, `--import-lab`, `--install-autostart`, and `--screenshot PATH`.
- `scripts/git_guard.py` & `.githooks/` — deterministic privacy & syntax guard.
- `tests/test_dock.py` — pure-stdlib unit test suite.

## Required Checks Before Commit / Push
1. `make test` (`py_compile` + `unittest`)
2. Whenever UI layout/styles change, regenerate `docs/assets/dock-glass-panel.png` via `make screenshot` and visually inspect it.
3. `make privacy-check` (and never `--no-verify`)
4. Keep executable permissions (`chmod +x`) on `scripts/*.py` and `.githooks/*`.
