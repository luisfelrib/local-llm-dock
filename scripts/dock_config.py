#!/usr/bin/env python3
"""
local-llm-dock — Multi-Engine Profile Configuration, Lab Manifest Import & OpenCode Sync

Pure Python 3 stdlib only (zero third-party dependencies).
Stores user profiles in ~/.config/local-llm-dock/profiles.json and integrates cleanly
with shared model storage (~/.config/local-llm-lab/storage.json -> ~/.local/share/llm-models)
and OpenCode (~/.config/opencode/opencode.json).
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import re
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DOCK_CONFIG_DIR = Path.home() / ".config" / "local-llm-dock"
DOCK_PROFILES_PATH = DOCK_CONFIG_DIR / "profiles.json"
DOCK_LOG_DIR = Path.home() / ".cache" / "local-llm-dock" / "logs"
SHARED_STORAGE_CONFIG = Path.home() / ".config" / "local-llm-lab" / "storage.json"
DEFAULT_SHARED_MODELS_DIR = Path.home() / ".local" / "share" / "llm-models"
OPENCODE_CONFIG_PATH = Path.home() / ".config" / "opencode" / "opencode.json"


@dataclasses.dataclass
class ProfilePreset:
    id: str
    label: str
    ctx: int
    speed_hint: str = ""
    note: str = ""

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "ProfilePreset":
        ctx = int(raw.get("ctx", 32768) or 32768)
        label = str(raw.get("label") or f"{ctx // 1024}K").strip()
        pid = str(raw.get("id") or re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or str(ctx))
        return cls(
            id=pid,
            label=label,
            ctx=ctx,
            speed_hint=str(raw.get("speed_hint") or "").strip(),
            note=str(raw.get("note") or "").strip(),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "ctx": int(self.ctx),
            "speed_hint": self.speed_hint,
            "note": self.note,
        }


@dataclasses.dataclass
class ProfileToggle:
    key: str
    label: str
    description: str = ""
    default: bool = False
    on_value: str = "on"
    off_value: str = "off"
    sync_opencode_vision: bool = False

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "ProfileToggle":
        key = re.sub(r"[^a-zA-Z0-9_]+", "_", str(raw.get("key") or "opt").strip()).strip("_") or "opt"
        return cls(
            key=key,
            label=str(raw.get("label") or key.title()).strip(),
            description=str(raw.get("description") or "").strip(),
            default=bool(raw.get("default", False)),
            on_value=str(raw.get("on_value", "on")),
            off_value=str(raw.get("off_value", "off")),
            sync_opencode_vision=bool(raw.get("sync_opencode_vision", False)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "description": self.description,
            "default": bool(self.default),
            "on_value": self.on_value,
            "off_value": self.off_value,
            "sync_opencode_vision": bool(self.sync_opencode_vision),
        }


@dataclasses.dataclass
class OpenCodeSyncConfig:
    enabled: bool = True
    provider_key: str = "local-llm"
    model_id: str = "auto"
    fallback_model_id: str = "local-model"
    output_limit: int = 32768

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]]) -> "OpenCodeSyncConfig":
        if not isinstance(raw, dict):
            return cls(enabled=False)
        return cls(
            enabled=bool(raw.get("enabled", True)),
            provider_key=str(raw.get("provider_key") or "local-llm").strip(),
            model_id=str(raw.get("model_id") or "auto").strip(),
            fallback_model_id=str(raw.get("fallback_model_id") or "local-model").strip(),
            output_limit=int(raw.get("output_limit", 32768) or 32768),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "provider_key": self.provider_key,
            "model_id": self.model_id,
            "fallback_model_id": self.fallback_model_id,
            "output_limit": int(self.output_limit),
        }


@dataclasses.dataclass
class EngineProfile:
    id: str
    name: str
    subtitle: str = ""
    repo_url: str = ""
    accent: str = "#6aa6ff"
    working_dir: str = ""
    host: str = "127.0.0.1"
    port: int = 19240
    health_url: str = "http://127.0.0.1:{port}/v1/models"
    models_url: str = "http://127.0.0.1:{port}/v1/models"
    api_base_url: str = "http://127.0.0.1:{port}/v1"
    web_url: str = "http://127.0.0.1:{port}"
    start_cmd: List[str] = dataclasses.field(default_factory=list)
    web_companion_cmd: List[str] = dataclasses.field(default_factory=list)
    default_ctx: int = 131072
    presets: List[ProfilePreset] = dataclasses.field(default_factory=list)
    toggles: List[ProfileToggle] = dataclasses.field(default_factory=list)
    opencode: OpenCodeSyncConfig = dataclasses.field(default_factory=OpenCodeSyncConfig)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "EngineProfile":
        name = str(raw.get("name") or "Local LLM").strip()
        pid = str(raw.get("id") or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "local-llm")
        start_raw = raw.get("start_cmd") or []
        if isinstance(start_raw, str):
            start_cmd = shlex.split(start_raw)
        else:
            start_cmd = [str(x) for x in start_raw]
        comp_raw = raw.get("web_companion_cmd") or []
        if isinstance(comp_raw, str):
            web_companion_cmd = shlex.split(comp_raw) if comp_raw.strip() else []
        else:
            web_companion_cmd = [str(x) for x in comp_raw]
        presets = [ProfilePreset.from_dict(p) for p in (raw.get("presets") or []) if isinstance(p, dict)]
        if not presets:
            dctx = int(raw.get("default_ctx", 32768) or 32768)
            presets = [ProfilePreset(id="default", label=f"{dctx // 1024}K", ctx=dctx)]
        toggles = [ProfileToggle.from_dict(t) for t in (raw.get("toggles") or []) if isinstance(t, dict)]
        default_ctx = int(raw.get("default_ctx") or presets[0].ctx)
        port = int(raw.get("port", 19240) or 19240)
        return cls(
            id=pid,
            name=name,
            subtitle=str(raw.get("subtitle") or "").strip(),
            repo_url=str(raw.get("repo_url") or "").strip(),
            accent=str(raw.get("accent") or "#6aa6ff").strip(),
            working_dir=str(raw.get("working_dir") or "").strip(),
            host=str(raw.get("host") or "127.0.0.1").strip(),
            port=port,
            health_url=str(raw.get("health_url") or "http://127.0.0.1:{port}/v1/models").strip(),
            models_url=str(raw.get("models_url") or "http://127.0.0.1:{port}/v1/models").strip(),
            api_base_url=str(raw.get("api_base_url") or "http://127.0.0.1:{port}/v1").strip(),
            web_url=str(raw.get("web_url") or "http://127.0.0.1:{port}").strip(),
            start_cmd=start_cmd,
            web_companion_cmd=web_companion_cmd,
            default_ctx=default_ctx,
            presets=presets,
            toggles=toggles,
            opencode=OpenCodeSyncConfig.from_dict(raw.get("opencode")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "subtitle": self.subtitle,
            "repo_url": self.repo_url,
            "accent": self.accent,
            "working_dir": self.working_dir,
            "host": self.host,
            "port": int(self.port),
            "health_url": self.health_url,
            "models_url": self.models_url,
            "api_base_url": self.api_base_url,
            "web_url": self.web_url,
            "start_cmd": list(self.start_cmd),
            "web_companion_cmd": list(self.web_companion_cmd),
            "default_ctx": int(self.default_ctx),
            "presets": [p.to_dict() for p in self.presets],
            "toggles": [t.to_dict() for t in self.toggles],
            "opencode": self.opencode.to_dict(),
        }

    def resolve_url(self, template: str) -> str:
        return template.format(host=self.host, port=self.port)

    def default_toggle_state(self) -> Dict[str, bool]:
        return {t.key: bool(t.default) for t in self.toggles}


def render_command(
    template_argv: List[str],
    profile: EngineProfile,
    ctx: int,
    toggle_state: Optional[Dict[str, bool]] = None,
) -> List[str]:
    """Expand {host}, {port}, {ctx}, and {toggle_key} placeholders cleanly as argv tokens."""
    tvals: Dict[str, Any] = {
        "host": profile.host,
        "port": str(profile.port),
        "ctx": str(ctx),
    }
    state = toggle_state or {}
    for tog in profile.toggles:
        active = bool(state.get(tog.key, tog.default))
        tvals[tog.key] = tog.on_value if active else tog.off_value

    out: List[str] = []
    for tok in template_argv:
        try:
            out.append(tok.format(**tvals))
        except KeyError:
            out.append(tok)
    return out


def format_ctx_short(ctx: int) -> str:
    if ctx >= 500000:
        return "500K"
    if ctx % 1024 == 0:
        return f"{ctx // 1024}K"
    if ctx >= 1000:
        return f"{round(ctx / 1024)}K"
    return str(ctx)


def import_lab_manifest(lab_dir: Path, existing_ids: Optional[List[str]] = None) -> EngineProfile:
    """Import a `dock-profile.json` manifest from a sibling lab directory."""
    resolved = lab_dir.expanduser().resolve()
    manifest_path = resolved if resolved.is_file() else (resolved / "dock-profile.json")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"No dock-profile.json found in {resolved}")
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid manifest JSON in {manifest_path}")
    raw = dict(raw)
    raw["working_dir"] = str(manifest_path.parent)
    profile = EngineProfile.from_dict(raw)

    taken = set(existing_ids or [])
    if profile.id in taken:
        idx = 2
        while f"{profile.id}-{idx}" in taken:
            idx += 1
        profile.id = f"{profile.id}-{idx}"
    return profile


def build_sample_profiles() -> List[EngineProfile]:
    """Generic example profiles (used on first launch or --screenshot mode; zero personal paths)."""
    return [
        EngineProfile.from_dict(
            {
                "id": "strata-qwen4",
                "name": "Qwen4 · Strata",
                "subtitle": "JetBrains Strata + Slim DFlash2 (Fast RTX)",
                "repo_url": "https://github.com/luisfelrib/strata-lab",
                "accent": "#6aa6ff",
                "working_dir": "~/projects/strata-lab",
                "port": 19238,
                "health_url": "http://127.0.0.1:{port}/v1/models",
                "models_url": "http://127.0.0.1:{port}/v1/models",
                "api_base_url": "http://127.0.0.1:{port}/v1",
                "web_url": "http://127.0.0.1:19239",
                "web_companion_cmd": ["python3", "scripts/web_chat.py", "--api-port", "{port}", "--web-port", "19239"],
                "start_cmd": [
                    "python3", "scripts/run_strata_safe.py",
                    "--port", "{port}", "--strict-port", "--ctx", "{ctx}", "--vision", "{vision}",
                ],
                "default_ctx": 311296,
                "presets": [
                    {"id": "256k", "label": "256K", "ctx": 262144, "speed_hint": "~116-160 t/s", "note": "INT8 KV + DFlash2"},
                    {"id": "304k", "label": "304K", "ctx": 311296, "speed_hint": "~116-160 t/s", "note": "12 GB Preset · <20G RAM"},
                    {"id": "500k", "label": "500K", "ctx": 512000, "speed_hint": "~87-111 t/s", "note": "328K Filled + Vision"},
                ],
                "toggles": [
                    {
                        "key": "vision",
                        "label": "Vision (Images)",
                        "description": "Native Qwen4 mmproj-BF16.gguf (ON with DFlash2)",
                        "default": True,
                        "on_value": "on",
                        "off_value": "off",
                        "sync_opencode_vision": True,
                    }
                ],
                "opencode": {
                    "enabled": True,
                    "provider_key": "local-llm",
                    "model_id": "auto",
                    "fallback_model_id": "qwen4-35b-a3b-ud-q3_k_xl",
                    "output_limit": 32768,
                },
            }
        ),
        EngineProfile.from_dict(
            {
                "id": "qwen4-llamacpp",
                "name": "Qwen4 · llama.cpp",
                "subtitle": "Adaptive MTP + Sparse KV + Cybersec LoRA",
                "repo_url": "https://github.com/luisfelrib/qwen4-turing-lab",
                "accent": "#9b7bff",
                "working_dir": "~/projects/qwen4-turing-lab",
                "port": 19240,
                "health_url": "http://127.0.0.1:{port}/health",
                "models_url": "http://127.0.0.1:{port}/v1/models",
                "api_base_url": "http://127.0.0.1:{port}/v1",
                "web_url": "http://127.0.0.1:{port}",
                "start_cmd": [
                    "python3", "scripts/run_safe.py", "--mode", "server",
                    "--port", "{port}", "--strict-port", "--ctx", "{ctx}",
                    "--vision", "{vision}", "--cyber-mode", "{cyber}",
                ],
                "default_ctx": 131072,
                "presets": [
                    {"id": "32k", "label": "32K", "ctx": 32768, "speed_hint": "~62-85 t/s", "note": "F16 KV · Max LRU"},
                    {"id": "128k", "label": "128K", "ctx": 131072, "speed_hint": "~68-93 t/s", "note": "Q8 VRAM + MTP u32"},
                    {"id": "256k", "label": "256K", "ctx": 262144, "speed_hint": "~69-96 t/s", "note": "Q8 RAM Offload + MTP"},
                    {"id": "500k", "label": "500K", "ctx": 512000, "speed_hint": "~62-84 t/s", "note": "Q8 RAM · 328K Filled"},
                ],
                "toggles": [
                    {
                        "key": "vision",
                        "label": "Vision (Images)",
                        "description": "mmproj-BF16.gguf on GPU alongside MTP",
                        "default": False,
                        "on_value": "auto",
                        "off_value": "off",
                        "sync_opencode_vision": True,
                    },
                    {
                        "key": "cyber",
                        "label": "Cybersec Mode",
                        "description": "AppSec / Red-team (merged IQ4_XS or 71 MB LoRA)",
                        "default": False,
                        "on_value": "on",
                        "off_value": "off",
                        "sync_opencode_vision": False,
                    },
                ],
                "opencode": {
                    "enabled": True,
                    "provider_key": "local-llm",
                    "model_id": "qwen4-35b-a3b",
                    "fallback_model_id": "qwen4-35b-a3b",
                    "output_limit": 32768,
                },
            }
        ),
        EngineProfile.from_dict(
            {
                "id": "strata-nemochonk",
                "name": "NemoChonk · 95B",
                "subtitle": "Mistral 5 Nano 95B IQ2_XXS + DMTP-5 (8/8 Code)",
                "repo_url": "https://github.com/luisfelrib/strata-lab",
                "accent": "#f59e0b",
                "working_dir": "~/projects/strata-lab",
                "port": 19242,
                "health_url": "http://127.0.0.1:{port}/v1/models",
                "models_url": "http://127.0.0.1:{port}/v1/models",
                "api_base_url": "http://127.0.0.1:{port}/v1",
                "web_url": "http://127.0.0.1:{port}",
                "web_companion_cmd": [],
                "start_cmd": [
                    "python3", "scripts/run_nemochonk_safe.py",
                    "--port", "{port}", "--strict-port", "--ctx", "{ctx}",
                    "--reasoning-budget", "{thinking_budget}",
                ],
                "default_ctx": 65536,
                "presets": [
                    {"id": "32k", "label": "32K", "ctx": 32768, "speed_hint": "~58-65 t/s", "note": "Max VRAM Headroom · DMTP-5"},
                    {"id": "64k", "label": "64K", "ctx": 65536, "speed_hint": "~56-65 t/s", "note": "Default · 8/8 Code · >=1.1G Free VRAM"},
                    {"id": "128k", "label": "128K", "ctx": 131072, "speed_hint": "~50-60 t/s", "note": "Extended Context · 32G RAM"},
                ],
                "toggles": [
                    {
                        "key": "thinking_budget",
                        "label": "Cap Thinking (4K)",
                        "description": "ON = 4096-tok [THINK] cap (safe for OpenCode/1-shot) · OFF = uncapped",
                        "default": True,
                        "on_value": "4096",
                        "off_value": "0",
                        "sync_opencode_vision": False,
                    }
                ],
                "opencode": {
                    "enabled": True,
                    "provider_key": "local-llm",
                    "model_id": "auto",
                    "fallback_model_id": "nemochonk-nano-95b-a7b-gsq-rco-iq2_xxs",
                    "output_limit": 32768,
                },
            }
        ),
    ]


@dataclasses.dataclass
class DockStore:
    active_profile_id: str
    profiles: List[EngineProfile]
    selections: Dict[str, Dict[str, Any]] = dataclasses.field(default_factory=dict)

    def get_profile(self, profile_id: Optional[str] = None) -> EngineProfile:
        pid = profile_id or self.active_profile_id
        for p in self.profiles:
            if p.id == pid:
                return p
        return self.profiles[0]

    def get_selected_ctx(self, profile: EngineProfile) -> int:
        sel = self.selections.get(profile.id) or {}
        ctx = int(sel.get("ctx") or profile.default_ctx)
        return ctx

    def set_selected_ctx(self, profile_id: str, ctx: int) -> None:
        sel = self.selections.setdefault(profile_id, {})
        sel["ctx"] = int(ctx)

    def get_toggle_state(self, profile: EngineProfile) -> Dict[str, bool]:
        base = profile.default_toggle_state()
        saved = (self.selections.get(profile.id) or {}).get("toggles") or {}
        if isinstance(saved, dict):
            for k in base:
                if k in saved:
                    base[k] = bool(saved[k])
        return base

    def set_toggle_value(self, profile_id: str, key: str, value: bool) -> None:
        sel = self.selections.setdefault(profile_id, {})
        tmap = sel.setdefault("toggles", {})
        tmap[key] = bool(value)

    def upsert_profile(self, profile: EngineProfile, original_id: Optional[str] = None) -> None:
        target_id = original_id or profile.id
        for idx, existing in enumerate(self.profiles):
            if existing.id == target_id:
                self.profiles[idx] = profile
                if self.active_profile_id == target_id:
                    self.active_profile_id = profile.id
                if original_id and original_id != profile.id and original_id in self.selections:
                    self.selections[profile.id] = self.selections.pop(original_id)
                return
        self.profiles.append(profile)
        if not self.active_profile_id:
            self.active_profile_id = profile.id

    def delete_profile(self, profile_id: str) -> bool:
        if len(self.profiles) <= 1:
            return False
        self.profiles = [p for p in self.profiles if p.id != profile_id]
        self.selections.pop(profile_id, None)
        if self.active_profile_id == profile_id:
            self.active_profile_id = self.profiles[0].id
        return True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "active_profile_id": self.active_profile_id,
            "profiles": [p.to_dict() for p in self.profiles],
            "selections": self.selections,
        }


def load_dock_store(config_path: Path = DOCK_PROFILES_PATH) -> DockStore:
    if config_path.is_file():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            profiles = [EngineProfile.from_dict(p) for p in (raw.get("profiles") or []) if isinstance(p, dict)]
            if profiles:
                active = str(raw.get("active_profile_id") or profiles[0].id)
                if not any(p.id == active for p in profiles):
                    active = profiles[0].id
                selections = raw.get("selections") if isinstance(raw.get("selections"), dict) else {}
                return DockStore(active_profile_id=active, profiles=profiles, selections=selections)
        except Exception:
            pass
    samples = build_sample_profiles()
    return DockStore(active_profile_id=samples[0].id, profiles=samples, selections={})


def save_dock_store(store: DockStore, config_path: Path = DOCK_PROFILES_PATH) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(store.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def get_shared_models_dir(config_path: Path = SHARED_STORAGE_CONFIG) -> Optional[Path]:
    env_dir = os.environ.get("LLM_MODELS_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    if config_path.is_file():
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("mode") != "local" and data.get("models_dir"):
                return Path(str(data["models_dir"])).expanduser().resolve()
        except Exception:
            pass
    return None


def set_shared_models_dir(models_dir: Optional[Path], config_path: Path = SHARED_STORAGE_CONFIG) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = (
        {"mode": "local", "models_dir": ""}
        if models_dir is None
        else {"mode": "shared", "models_dir": str(models_dir.expanduser().resolve())}
    )
    config_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def sync_opencode_config(
    profile: EngineProfile,
    ctx_size: int,
    live_model_id: Optional[str] = None,
    toggle_state: Optional[Dict[str, bool]] = None,
    config_path: Path = OPENCODE_CONFIG_PATH,
) -> bool:
    """
    Sync ~/.config/opencode/opencode.json (v2 `providers` or v1 `provider`) when a profile starts.
    Updates baseURL, active model ID, limit.context, and capabilities.input (Vision ON/OFF)
    only for local providers (`127.0.0.1` / `localhost` or matching provider_key).
    """
    if not profile.opencode.enabled or not config_path.is_file():
        return False
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
    except Exception:
        return False

    desired_model = (
        live_model_id
        if (profile.opencode.model_id.lower() == "auto" and live_model_id)
        else (profile.opencode.model_id if profile.opencode.model_id.lower() != "auto" else profile.opencode.fallback_model_id)
    )
    target_url = profile.resolve_url(profile.api_base_url)

    vision_enabled: Optional[bool] = None
    state = toggle_state or {}
    for tog in profile.toggles:
        if tog.sync_opencode_vision:
            vision_enabled = bool(state.get(tog.key, tog.default))
            break
    desired_input = (["text", "image"] if vision_enabled else ["text"]) if vision_enabled is not None else None

    changed = False
    for root_key, cfg_key in (("providers", "settings"), ("provider", "options")):
        providers = data.get(root_key)
        if not isinstance(providers, dict):
            continue
        matched_prov_key: Optional[str] = None
        for pkey, prov in providers.items():
            if not isinstance(prov, dict):
                continue
            opts = prov.get(cfg_key) or prov.get("settings") or prov.get("options") or {}
            base = str(opts.get("baseURL", "")) if isinstance(opts, dict) else ""
            if pkey == profile.opencode.provider_key or "127.0.0.1" in base or "localhost" in base:
                matched_prov_key = pkey
                if isinstance(opts, dict) and opts.get("baseURL") != target_url:
                    opts["baseURL"] = target_url
                    changed = True
                models = prov.setdefault("models", {})
                if isinstance(models, dict):
                    # Preserve template options from existing model entry if model ID changed (e.g. llama.cpp -> Strata)
                    if desired_model not in models:
                        template = copy.deepcopy(next(iter(models.values()))) if models else {}
                        if not isinstance(template, dict):
                            template = {}
                        template["name"] = profile.name
                        models[desired_model] = template
                        changed = True
                    m = models[desired_model]
                    if isinstance(m, dict):
                        lim = m.setdefault("limit", {})
                        if isinstance(lim, dict):
                            if lim.get("context") != ctx_size:
                                lim["context"] = int(ctx_size)
                                changed = True
                            if "output" not in lim:
                                lim["output"] = int(profile.opencode.output_limit)
                                changed = True
                        if desired_input is not None:
                            caps = m.get("capabilities")
                            if isinstance(caps, dict):
                                if caps.get("input") != desired_input:
                                    caps["input"] = list(desired_input)
                                    changed = True
                            elif root_key == "providers":
                                m["capabilities"] = {"input": list(desired_input)}
                                changed = True
                break
        if matched_prov_key:
            desired_active = f"{matched_prov_key}/{desired_model}"
            if data.get("model") != desired_active:
                data["model"] = desired_active
                changed = True
            # Keep OpenCode v2/v1 per-agent and per-command model bindings in sync with the active local engine
            # while preserving each agent/command's reasoning variant (e.g. plan=xhigh, build=high, explore=low).
            prefix = f"{matched_prov_key}/"
            for section_key in ("agents", "agent", "commands", "command"):
                section = data.get(section_key)
                if not isinstance(section, dict):
                    continue
                for entry in section.values():
                    if not isinstance(entry, dict):
                        continue
                    mref = entry.get("model")
                    if isinstance(mref, dict):
                        if mref.get("providerID") == matched_prov_key and mref.get("model") != desired_model:
                            mref["model"] = desired_model
                            changed = True
                    elif isinstance(mref, str) and mref.startswith(prefix):
                        suffix = ""
                        rest = mref[len(prefix):]
                        if "#" in rest:
                            _, var = rest.split("#", 1)
                            suffix = f"#{var}"
                        updated_ref = f"{prefix}{desired_model}{suffix}"
                        if mref != updated_ref:
                            entry["model"] = updated_ref
                            changed = True

    if changed:
        config_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return changed


def presets_to_text(presets: List[ProfilePreset]) -> str:
    """Compact line format for Settings editor: label | ctx | speed_hint | note."""
    lines = []
    for p in presets:
        lines.append(f"{p.label} | {p.ctx} | {p.speed_hint} | {p.note}")
    return "\n".join(lines)


def parse_presets_text(text: str) -> List[ProfilePreset]:
    presets: List[ProfilePreset] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [c.strip() for c in line.split("|")]
        if len(parts) < 2:
            continue
        try:
            ctx = int(parts[1].replace(",", "").replace("_", ""))
        except ValueError:
            continue
        label = parts[0] or format_ctx_short(ctx)
        speed = parts[2] if len(parts) >= 3 else ""
        note = parts[3] if len(parts) >= 4 else ""
        pid = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or str(ctx)
        presets.append(ProfilePreset(id=pid, label=label, ctx=ctx, speed_hint=speed, note=note))
    return presets


def toggles_to_text(toggles: List[ProfileToggle]) -> str:
    """Compact line format: key | label | on_value | off_value | default(on/off) | description."""
    lines = []
    for t in toggles:
        d = "on" if t.default else "off"
        lines.append(f"{t.key} | {t.label} | {t.on_value} | {t.off_value} | {d} | {t.description}")
    return "\n".join(lines)


def parse_toggles_text(text: str) -> List[ProfileToggle]:
    toggles: List[ProfileToggle] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [c.strip() for c in line.split("|")]
        if len(parts) < 2:
            continue
        key = re.sub(r"[^a-zA-Z0-9_]+", "_", parts[0]).strip("_")
        if not key:
            continue
        label = parts[1] or key.title()
        on_v = parts[2] if len(parts) >= 3 and parts[2] else "on"
        off_v = parts[3] if len(parts) >= 4 and parts[3] else "off"
        default = (parts[4].lower() in ("on", "true", "1", "yes")) if len(parts) >= 5 else False
        desc = parts[5] if len(parts) >= 6 else ""
        toggles.append(
            ProfileToggle(
                key=key,
                label=label,
                description=desc,
                default=default,
                on_value=on_v,
                off_value=off_v,
                sync_opencode_vision=(key.lower() == "vision"),
            )
        )
    return toggles
