#!/usr/bin/env python3
"""
local-llm-dock — Process Lifecycle, GPU Exclusivity & Live Telemetry Manager

Pure Python 3 stdlib only. Handles:
  - Starting/stopping any configured EngineProfile cleanly (process-group termination)
  - Optional companion Web UI process (e.g., strata-lab's scripts/web_chat.py)
  - Automatic GPU exclusivity: starting Profile B cleanly stops Profile A and waits
    for VRAM release before booting Profile B
  - Non-blocking HTTP health/model probes + nvidia-smi & /proc/meminfo telemetry
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from dock_config import DOCK_LOG_DIR, EngineProfile, render_command, sync_opencode_config


def get_gpu_telemetry() -> Tuple[Optional[str], Optional[float], Optional[float], Optional[int]]:
    """Return (gpu_name, vram_used_gb, vram_total_gb, temp_c) via a single nvidia-smi call."""
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).decode("utf-8").strip()
        if not out:
            return None, None, None, None
        parts = [p.strip() for p in out.splitlines()[0].split(",")]
        name = parts[0] if len(parts) > 0 else None
        v_used = round(float(parts[1]) / 1024.0, 2) if len(parts) > 1 else None
        v_tot = round(float(parts[2]) / 1024.0, 1) if len(parts) > 2 else None
        temp = int(round(float(parts[3]))) if len(parts) > 3 and parts[3].replace(".", "", 1).isdigit() else None
        return name, v_used, v_tot, temp
    except Exception:
        return None, None, None, None


def get_ram_telemetry() -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Return (used_gb, avail_gb, total_gb) from /proc/meminfo."""
    try:
        mem: Dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                parts = v.strip().split()
                if parts and parts[0].isdigit():
                    mem[k.strip()] = int(parts[0])
        tot_kb = mem.get("MemTotal", 0)
        avail_kb = mem.get("MemAvailable", 0)
        if tot_kb <= 0:
            return None, None, None
        used = round(max(0, tot_kb - avail_kb) / (1024.0 * 1024.0), 1)
        avail = round(avail_kb / (1024.0 * 1024.0), 1)
        tot = round(tot_kb / (1024.0 * 1024.0), 1)
        return used, avail, tot
    except Exception:
        return None, None, None


def is_tcp_open(host: str, port: int, timeout_s: float = 0.25) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout_s)
            return s.connect_ex((host or "127.0.0.1", port)) == 0
    except OSError:
        return False


def _is_timeout_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError):
        return isinstance(exc.reason, (TimeoutError, socket.timeout))
    return False


def _is_llm_busy_http_error(err: urllib.error.HTTPError) -> bool:
    """Return True only when an HTTP 503 payload matches a known LLM server busy/loading response."""
    if getattr(err, "code", None) != 503:
        return False
    try:
        raw = err.read().decode("utf-8", errors="ignore").strip()
        if not raw:
            return False
        data = json.loads(raw)
        if not isinstance(data, dict):
            return False
        status_txt = str(data.get("status", "")).lower()
        err_obj = data.get("error")
        err_msg = str(err_obj.get("message", "")).lower() if isinstance(err_obj, dict) else str(err_obj or "").lower()
        err_type = str(err_obj.get("type", "")).lower() if isinstance(err_obj, dict) else ""
        combined = f"{status_txt} {err_msg} {err_type}"
        return any(tok in combined for tok in ("loading model", "no slot available", "unavailable_error"))
    except Exception:
        return False


def _parse_openai_models_response(raw: str) -> Tuple[bool, Optional[str]]:
    """
    Validate an OpenAI-compatible /v1/models JSON payload.
    Returns (is_valid_openai_models_payload, first_model_id).
    """
    try:
        data = json.loads(raw)
    except Exception:
        return False, None
    if not isinstance(data, dict):
        return False, None
    mdata = data.get("data")
    if isinstance(mdata, list):
        if mdata and isinstance(mdata[0], dict) and mdata[0].get("id"):
            return True, str(mdata[0]["id"])
        if str(data.get("object", "")).lower() == "list" or "models" in data or mdata == []:
            return True, None
    models = data.get("models")
    if isinstance(models, list) and models and isinstance(models[0], dict):
        mid = models[0].get("id") or models[0].get("name") or models[0].get("model")
        if mid:
            return True, str(mid)
    return False, None


def probe_profile(
    profile: EngineProfile,
    timeout_s: float = 0.9,
    *,
    allow_tcp_busy: bool = False,
) -> Tuple[str, Optional[str]]:
    """
    Probe a profile's health and models endpoints.
    Returns (status: 'idle' | 'busy' | 'down', live_model_id: Optional[str]).

    Strict validation prevents unrelated HTTP servers listening on the same port
    (e.g., a dev server on :8080 returning 404 or HTML) from being misclassified
    as an active LLM engine. `allow_tcp_busy` should ONLY be True when probing
    a process already owned and confirmed alive by DockEngineManager.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    health_url = profile.resolve_url(profile.health_url)
    models_url = profile.resolve_url(profile.models_url) if profile.models_url else ""
    status = "down"
    model_id: Optional[str] = None

    try:
        with opener.open(health_url, timeout=timeout_s) as resp:
            if resp.status != 200:
                return "down", None
            raw = resp.read().decode("utf-8", errors="ignore").strip()
            if models_url and models_url == health_url:
                valid_models, model_id = _parse_openai_models_response(raw)
                if not valid_models:
                    return "down", None
            status = "idle"
            if raw:
                try:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        st_txt = str(data.get("status", "")).lower()
                        if (
                            int(data.get("slots_processing", 0) or 0) > 0
                            or st_txt == "no slot available"
                            or "loading" in st_txt
                        ):
                            status = "busy"
                except Exception:
                    pass
    except urllib.error.HTTPError as err:
        if _is_llm_busy_http_error(err):
            return "busy", None
        return "down", None
    except Exception as exc:
        if allow_tcp_busy and _is_timeout_error(exc) and is_tcp_open(profile.host, profile.port):
            return "busy", None
        return "down", None

    if status != "down" and models_url and models_url != health_url:
        try:
            with opener.open(models_url, timeout=timeout_s) as resp:
                if resp.status != 200:
                    return "down", None
                mraw = resp.read().decode("utf-8", errors="ignore").strip()
                valid_models, model_id = _parse_openai_models_response(mraw)
                if not valid_models:
                    return "down", None
        except urllib.error.HTTPError as err:
            if _is_llm_busy_http_error(err):
                return "busy", None
            return "down", None
        except Exception as exc:
            if allow_tcp_busy and _is_timeout_error(exc) and is_tcp_open(profile.host, profile.port):
                return "busy", None
            return "down", None
    return status, model_id


def _terminate_process_group(proc: Optional[subprocess.Popen[Any]], wait_s: float = 12.0) -> None:
    if proc is None:
        return
    if proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.2)
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=3.0)
    except Exception:
        pass


class DockEngineManager:
    """Manages at most one active local LLM engine process (+ optional companion Web UI)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self.running_profile_id: Optional[str] = None
        self.running_port: int = 0
        self.running_host: str = "127.0.0.1"
        self.running_ctx: int = 0
        self.running_model_id: Optional[str] = None
        self.state: str = "off"  # 'off' | 'starting' | 'on' | 'busy' | 'stopping'
        self.last_error: str = ""
        self._proc: Optional[subprocess.Popen[Any]] = None
        self._log_fh: Optional[Any] = None
        self._companion_proc: Optional[subprocess.Popen[Any]] = None
        self._cancel_event = threading.Event()

    def log_path_for(self, profile_id: str) -> Path:
        DOCK_LOG_DIR.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in profile_id) or "engine"
        return DOCK_LOG_DIR / f"{safe}.log"

    def is_managed_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def snapshot(self) -> Tuple[str, Optional[str], bool]:
        """Atomically return (state, running_profile_id, managed_alive)."""
        with self._lock:
            alive = self._proc is not None and self._proc.poll() is None
            return self.state, self.running_profile_id, alive

    def reconcile_exited(self) -> bool:
        """Reset state to 'off' if a managed server exited unexpectedly outside stop_sync."""
        with self._lock:
            alive = self._proc is not None and self._proc.poll() is None
            if self.state in ("on", "busy") and not alive:
                self._proc = None
                self.running_profile_id = None
                self.running_port = 0
                self.running_model_id = None
                self.state = "off"
                return True
            return False

    def update_live_probe(self, profile_id: str, status: str, model_id: Optional[str]) -> None:
        """Apply a live probe result to a currently running managed engine."""
        with self._lock:
            alive = self._proc is not None and self._proc.poll() is None
            if not alive or self.running_profile_id != profile_id or self.state not in ("on", "busy"):
                return
            if status == "busy":
                self.state = "busy"
            elif status == "idle":
                self.state = "on"
            if model_id:
                self.running_model_id = model_id

    def _stop_inner(self, wait_vram: bool = True) -> None:
        with self._lock:
            self.state = "stopping"
            comp = self._companion_proc
            proc = self._proc
            lf = self._log_fh
            port = self.running_port
            host = self.running_host
        _terminate_process_group(comp, wait_s=4.0)
        _terminate_process_group(proc, wait_s=12.0)
        if lf is not None:
            try:
                lf.close()
            except Exception:
                pass
        # Wait briefly until the listening TCP port is completely released so poll never sees a stale socket
        if port > 0:
            for _ in range(25):
                if not is_tcp_open(host, port, timeout_s=0.15):
                    break
                time.sleep(0.2)
        if wait_vram:
            for _ in range(25):
                _, vu, vt, _ = get_gpu_telemetry()
                if vu is None or vt is None or vu < max(2.2, vt * 0.25):
                    break
                time.sleep(0.4)
        with self._lock:
            self._companion_proc = None
            self._proc = None
            self._log_fh = None
            self.running_profile_id = None
            self.running_port = 0
            self.running_ctx = 0
            self.running_model_id = None
            self.state = "off"

    def stop_sync(self, wait_vram: bool = True) -> bool:
        # Signal any in-progress startup loop to abort immediately, then serialize teardown
        self._cancel_event.set()
        with self._lock:
            was_active = (
                self.state in ("on", "busy", "starting")
                or (self._proc is not None and self._proc.poll() is None)
                or (self._companion_proc is not None and self._companion_proc.poll() is None)
            )
            if self.state in ("on", "busy", "starting"):
                self.state = "stopping"
        with self._lifecycle_lock:
            self._stop_inner(wait_vram=wait_vram)
        return was_active

    def start_profile_sync(
        self,
        profile: EngineProfile,
        ctx: int,
        toggle_state: Dict[str, bool],
        on_status: Optional[Callable[[str], None]] = None,
    ) -> Tuple[bool, str]:
        """Start `profile` exclusively (stopping any other managed profile first)."""
        self._cancel_event.set()
        with self._lifecycle_lock:
            if self.is_managed_running():
                if on_status:
                    on_status("Stopping previous engine…")
                self._stop_inner(wait_vram=True)

            self._cancel_event.clear()
            cwd_path = Path(profile.working_dir).expanduser().resolve() if profile.working_dir else Path.home()
            if not cwd_path.is_dir():
                msg = f"Working directory not found: {cwd_path}"
                self.last_error = msg
                return False, msg

            argv = render_command(profile.start_cmd, profile, ctx, toggle_state)
            if not argv:
                msg = f"Profile '{profile.name}' has an empty start command."
                self.last_error = msg
                return False, msg

            target_host = profile.host or "127.0.0.1"
            if is_tcp_open(target_host, profile.port, timeout_s=0.25):
                msg = f"Port {profile.port} is already in use by another process."
                self.last_error = msg
                return False, msg

            log_path = self.log_path_for(profile.id)
            lf = log_path.open("w", encoding="utf-8")
            lf.write(f"[local-llm-dock] cwd={cwd_path}\n[local-llm-dock] cmd={' '.join(argv)}\n\n")
            lf.flush()

            child_env = dict(os.environ)
            child_env["PYTHONUNBUFFERED"] = "1"

            with self._lock:
                self.running_profile_id = profile.id
                self.running_port = profile.port
                self.running_host = target_host
                self.running_ctx = ctx
                self.running_model_id = None
                self.state = "starting"
                self.last_error = ""
                self._log_fh = lf
                try:
                    self._proc = subprocess.Popen(
                        argv,
                        cwd=str(cwd_path),
                        stdout=lf,
                        stderr=subprocess.STDOUT,
                        env=child_env,
                        start_new_session=True,
                    )
                except Exception as exc:
                    lf.write(f"[local-llm-dock] failed to spawn: {exc}\n")
                    lf.close()
                    self._log_fh = None
                    self.running_profile_id = None
                    self.running_port = 0
                    self.state = "off"
                    self.last_error = str(exc)
                    return False, str(exc)

            if on_status:
                on_status(f"Starting {profile.name}…")

            ready_model: Optional[str] = None
            ready = False
            for _ in range(360):
                if self._cancel_event.is_set():
                    self._stop_inner(wait_vram=False)
                    return False, "Cancelled"
                proc = self._proc
                if proc is None or proc.poll() is not None:
                    rc = proc.returncode if proc is not None else -1
                    self._stop_inner(wait_vram=False)
                    msg = f"{profile.name} exited early (code {rc}). Check log: {log_path}"
                    self.last_error = msg
                    return False, msg
                st, mid = probe_profile(profile, timeout_s=0.8, allow_tcp_busy=False)
                if st == "idle":
                    ready_model = mid
                    ready = True
                    break
                time.sleep(0.5)

            if not ready or self._cancel_event.is_set():
                self._stop_inner(wait_vram=False)
                return False, ("Cancelled" if self._cancel_event.is_set() else f"Timeout waiting for {profile.name} on port {profile.port}")

            if profile.web_companion_cmd:
                comp_argv = render_command(profile.web_companion_cmd, profile, ctx, toggle_state)
                try:
                    self._companion_proc = subprocess.Popen(
                        comp_argv,
                        cwd=str(cwd_path),
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                except Exception:
                    self._companion_proc = None

            with self._lock:
                self.running_model_id = ready_model
                self.state = "on"

            sync_opencode_config(
                profile=profile,
                ctx_size=ctx,
                live_model_id=ready_model,
                toggle_state=toggle_state,
            )
            return True, f"Ready on port {profile.port}"
