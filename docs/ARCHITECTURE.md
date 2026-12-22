# Architecture — `local-llm-dock` & Home-Lab Ecosystem

`local-llm-dock` cleanly decouples **desktop control & UX** from **inference engines and model weights**, letting you run multiple specialized local LLM servers side-by-side without duplicating a tray app or fighting over GPU VRAM.

---

## 1. High-Level Home-Lab Topology

<p align="center">
  <img src="assets/architecture.svg" alt="Local LLM Home Lab high-level architecture showing local-llm-dock, OpenCode/Web/TUI clients, strata-lab, qwen4-turing-lab, custom engines, and shared XDG storage" width="880" />
</p>

---

## 2. Module & Config Organization (Mermaid)

```mermaid
flowchart TB
    subgraph UI["Desktop Control Plane (Zero Pip · GTK3)"]
        APP["scripts/dock_app.py<br/>AppIndicator + Glass Panel + Profile Editor"]
        CFG["scripts/dock_config.py<br/>Profile Schema + Lab Importer + OpenCode Sync"]
        ENG["scripts/dock_engine.py<br/>Process-Group Manager + GPU Exclusivity + Telemetry"]
    end

    subgraph USERCFG["User Configuration (Local Only)"]
        PROFS["~/.config/local-llm-dock/profiles.json"]
        STORE["~/.config/local-llm-lab/storage.json"]
        OC["~/.config/opencode/opencode.json"]
        LOGS["~/.cache/local-llm-dock/logs/*.log"]
    end

    subgraph LABS["Plug-and-Play Engine Labs (dock-profile.json)"]
        STRATA["strata-lab<br/>JetBrains Strata (:19238) + web_chat.py (:19239)"]
        QWEN4["qwen4-turing-lab<br/>llama.cpp / ik_llama.cpp (:19240)"]
        CUSTOM["Custom Server<br/>vLLM / llama-server / Docker (:port)"]
    end

    subgraph WEIGHTS["Zero-Duplication XDG Weights"]
        XDG["~/.local/share/llm-models/<br/>GGUFs · Hardlinked 10.73 GiB Engram · mmproj · LoRA"]
    end

    APP --> CFG
    APP --> ENG
    CFG <--> PROFS
    CFG <--> STORE
    CFG --> OC
    ENG --> LOGS
    ENG -->|"exclusive launch (argv, no shell=True)"| STRATA
    ENG -->|"exclusive launch (argv, no shell=True)"| QWEN4
    ENG -.->|"exclusive launch"| CUSTOM
    STRATA --> XDG
    QWEN4 --> XDG
    CUSTOM -.-> XDG
```

---

## 3. Exclusive GPU VRAM Handoff Sequence

Switching from `qwen4-turing-lab` (`llama.cpp` on `:19240`) to `strata-lab` (`Strata` on `:19238` + `web_chat.py` on `:19239`) never collides on a 12 GB GPU:

```mermaid
sequenceDiagram
    actor User
    participant Dock as local-llm-dock
    participant Old as Active Engine (llama.cpp :19240)
    participant GPU as NVIDIA GPU (nvidia-smi)
    participant New as Target Engine (Strata :19238)
    participant Web as web_chat.py (:19239)
    participant OC as ~/.config/opencode/opencode.json

    User->>Dock: Select "Qwen4 · Strata" and flip Master ON
    Dock->>Old: SIGTERM process group (os.killpg)
    Old-->>Dock: Exited cleanly
    loop Wait for VRAM release (up to 10s)
        Dock->>GPU: Poll memory.used
        GPU-->>Dock: VRAM dropped to desktop baseline (<2.2 GiB)
    end
    Dock->>New: Spawn argv (run_strata_safe.py --ctx 311296 --vision on)
    loop Readiness probe (tray icon animating)
        Dock->>New: GET /v1/models
        New-->>Dock: HTTP 200 (model id: qwen4-35b-a3b-ud-q3_k_xl)
    end
    Dock->>Web: Spawn optional web_companion_cmd (:19239)
    Dock->>OC: Sync baseURL (:19238/v1), model ID, context (311296), Vision input
    Dock-->>User: Tray switches to ON (cyan/emerald) + desktop notification
```

---

## 4. Safety & Design Invariants
- **No `shell=True`:** every `start_cmd` and `web_companion_cmd` is tokenized and executed directly as an `argv` array (`subprocess.Popen(..., start_new_session=True)`), eliminating shell-injection risks and guaranteeing clean process-group teardown (`os.killpg`).
- **Zero-VRAM standby:** when no engine is running, `local-llm-dock` stays at `~30 MB` RAM and `0 MB` VRAM.
- **External server awareness:** if you start a server manually in a terminal (`make server`), `local-llm-dock` detects it via HTTP health probes and displays `Online (external)` without trying to kill or hijack your terminal process.
