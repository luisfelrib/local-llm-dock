#!/usr/bin/env python3
"""Pure-stdlib unit tests for local-llm-dock config, manifest import, OpenCode sync, and git_guard."""

from __future__ import annotations

import http.server
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Dict, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dock_config as dc  # noqa: E402
import dock_engine as de  # noqa: E402
import git_guard  # noqa: E402


class TestLocalLLMDock(unittest.TestCase):
    def test_sample_profiles_and_store_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "profiles.json"
            store = dc.load_dock_store(cfg)
            self.assertGreaterEqual(len(store.profiles), 2)
            self.assertEqual(store.active_profile_id, "strata-qwen4")

            strata = store.get_profile("strata-qwen4")
            store.set_selected_ctx(strata.id, 512000)
            store.set_toggle_value(strata.id, "vision", False)
            dc.save_dock_store(store, cfg)

            reloaded = dc.load_dock_store(cfg)
            self.assertEqual(reloaded.get_selected_ctx(reloaded.get_profile("strata-qwen4")), 512000)
            self.assertFalse(reloaded.get_toggle_state(reloaded.get_profile("strata-qwen4"))["vision"])

    def test_render_command_expands_port_ctx_and_toggles(self) -> None:
        prof = dc.build_sample_profiles()[1]  # llama.cpp sample
        cmd = dc.render_command(prof.start_cmd, prof, ctx=262144, toggle_state={"vision": True, "cyber": False})
        self.assertEqual(
            cmd,
            [
                "python3", "scripts/run_safe.py", "--mode", "server",
                "--port", "19240", "--strict-port", "--ctx", "262144",
                "--vision", "auto", "--cyber-mode", "off",
            ],
        )

    def test_import_lab_manifest_sets_working_dir_and_dedupes_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lab_dir = Path(tmp) / "my-custom-lab"
            lab_dir.mkdir()
            (lab_dir / "dock-profile.json").write_text(
                json.dumps(
                    {
                        "id": "my-engine",
                        "name": "My Engine",
                        "port": 9001,
                        "start_cmd": ["python3", "serve.py", "--port", "{port}", "--ctx", "{ctx}"],
                        "presets": [{"label": "64K", "ctx": 65536, "speed_hint": "~100 t/s", "note": "Fast"}],
                    }
                ),
                encoding="utf-8",
            )
            p1 = dc.import_lab_manifest(lab_dir)
            self.assertEqual(p1.id, "my-engine")
            self.assertEqual(Path(p1.working_dir), lab_dir.resolve())
            self.assertEqual(p1.presets[0].speed_hint, "~100 t/s")

            p2 = dc.import_lab_manifest(lab_dir, existing_ids=["my-engine"])
            self.assertEqual(p2.id, "my-engine-2")

    def test_presets_and_toggles_text_roundtrip(self) -> None:
        prof = dc.build_sample_profiles()[1]
        p_txt = dc.presets_to_text(prof.presets)
        parsed_p = dc.parse_presets_text(p_txt)
        self.assertEqual(len(parsed_p), len(prof.presets))
        self.assertEqual(parsed_p[2].ctx, 262144)
        self.assertEqual(parsed_p[2].speed_hint, "~69-96 t/s")

        t_txt = dc.toggles_to_text(prof.toggles)
        parsed_t = dc.parse_toggles_text(t_txt)
        self.assertEqual(len(parsed_t), 2)
        self.assertEqual(parsed_t[0].key, "vision")
        self.assertTrue(parsed_t[0].sync_opencode_vision)
        self.assertEqual(parsed_t[0].on_value, "auto")

    def test_opencode_sync_switches_engine_port_model_ctx_and_vision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            oc = Path(tmp) / "opencode.json"
            oc.write_text(
                json.dumps(
                    {
                        "providers": {
                            "local-llm": {
                                "type": "openai-compatible",
                                "settings": {"baseURL": "http://127.0.0.1:19240/v1"},
                                "models": {
                                    "qwen4-35b-a3b": {
                                        "name": "Qwen4",
                                        "limit": {"context": 131072, "output": 32768},
                                        "capabilities": {"input": ["text"]},
                                    }
                                },
                            }
                        },
                        "model": "local-llm/qwen4-35b-a3b",
                    }
                ),
                encoding="utf-8",
            )
            strata = dc.build_sample_profiles()[0]
            changed = dc.sync_opencode_config(
                profile=strata,
                ctx_size=311296,
                live_model_id="qwen4-35b-a3b-ud-q3_k_xl",
                toggle_state={"vision": True},
                config_path=oc,
            )
            self.assertTrue(changed)
            data = json.loads(oc.read_text(encoding="utf-8"))
            self.assertEqual(data["providers"]["local-llm"]["settings"]["baseURL"], "http://127.0.0.1:19238/v1")
            self.assertEqual(data["model"], "local-llm/qwen4-35b-a3b-ud-q3_k_xl")
            m = data["providers"]["local-llm"]["models"]["qwen4-35b-a3b-ud-q3_k_xl"]
            self.assertEqual(m["limit"]["context"], 311296)
            self.assertEqual(m["capabilities"]["input"], ["text", "image"])

    def test_opencode_sync_updates_agents_and_commands_preserving_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            oc = Path(tmp) / "opencode.json"
            oc.write_text(
                json.dumps(
                    {
                        "providers": {
                            "local-llm": {
                                "type": "openai-compatible",
                                "settings": {"baseURL": "http://127.0.0.1:19238/v1"},
                                "models": {
                                    "qwen4-35b-a3b-ud-q3_k_xl": {
                                        "name": "Qwen4 · Strata",
                                        "limit": {"context": 262144, "output": 32768},
                                        "capabilities": {"input": ["text", "image"]},
                                    },
                                    "qwen4-35b-a3b": {
                                        "name": "Qwen4 · llama.cpp",
                                        "limit": {"context": 131072, "output": 32768},
                                        "capabilities": {"input": ["text"]},
                                    },
                                },
                            }
                        },
                        "model": "local-llm/qwen4-35b-a3b-ud-q3_k_xl",
                        "agents": {
                            "plan": {
                                "model": {
                                    "providerID": "local-llm",
                                    "model": "qwen4-35b-a3b-ud-q3_k_xl",
                                    "variant": "xhigh",
                                }
                            },
                            "build": {
                                "model": {
                                    "providerID": "local-llm",
                                    "model": "qwen4-35b-a3b-ud-q3_k_xl",
                                    "variant": "high",
                                }
                            },
                            "external": {
                                "model": {
                                    "providerID": "other-provider",
                                    "model": "keep-me",
                                    "variant": "high",
                                }
                            },
                        },
                        "commands": {
                            "big-picture": {
                                "template": "Plan $ARGUMENTS",
                                "agent": "plan",
                                "model": {
                                    "providerID": "local-llm",
                                    "model": "qwen4-35b-a3b-ud-q3_k_xl",
                                    "variant": "xhigh",
                                },
                            },
                            "legacy-cmd": {
                                "template": "Run $ARGUMENTS",
                                "model": "local-llm/qwen4-35b-a3b-ud-q3_k_xl#high",
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
            llama = dc.build_sample_profiles()[1]
            changed = dc.sync_opencode_config(
                profile=llama,
                ctx_size=131072,
                live_model_id="qwen4-35b-a3b",
                toggle_state={"vision": True},
                config_path=oc,
            )
            self.assertTrue(changed)
            data = json.loads(oc.read_text(encoding="utf-8"))
            self.assertEqual(data["model"], "local-llm/qwen4-35b-a3b")
            self.assertEqual(
                data["agents"]["plan"]["model"],
                {"providerID": "local-llm", "model": "qwen4-35b-a3b", "variant": "xhigh"},
            )
            self.assertEqual(
                data["agents"]["build"]["model"],
                {"providerID": "local-llm", "model": "qwen4-35b-a3b", "variant": "high"},
            )
            self.assertEqual(data["agents"]["external"]["model"]["model"], "keep-me")
            self.assertEqual(
                data["commands"]["big-picture"]["model"],
                {"providerID": "local-llm", "model": "qwen4-35b-a3b", "variant": "xhigh"},
            )
            self.assertEqual(data["commands"]["legacy-cmd"]["model"], "local-llm/qwen4-35b-a3b#high")
            self.assertEqual(
                data["providers"]["local-llm"]["models"]["qwen4-35b-a3b"]["capabilities"]["input"],
                ["text", "image"],
            )

    def test_shared_models_dir_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            st = Path(tmp) / "storage.json"
            target = Path(tmp) / "llm-models"
            dc.set_shared_models_dir(target, config_path=st)
            self.assertEqual(dc.get_shared_models_dir(config_path=st), target.resolve())
            dc.set_shared_models_dir(None, config_path=st)
            self.assertIsNone(dc.get_shared_models_dir(config_path=st))

    def test_git_guard_blocks_weights_and_personal_paths(self) -> None:
        self.assertTrue(git_guard.check_path("models/test.gguf"))
        sample_leak = "/" + "home" + "/alice/projects/a"
        self.assertTrue(git_guard.check_text_lines("x.json", sample_leak, []))
        self.assertEqual(git_guard.check_path("scripts/dock_app.py"), [])

    def test_engine_manager_stop_resets_state_cleanly_to_off(self) -> None:
        mgr = de.DockEngineManager()
        mgr.running_profile_id = "strata-qwen4"
        mgr.state = "on"
        stopped = mgr.stop_sync(wait_vram=False)
        self.assertTrue(stopped)
        self.assertEqual(mgr.state, "off")
        self.assertIsNone(mgr.running_profile_id)
        self.assertFalse(mgr.is_managed_running())
        # Stopping again when already off reports False
        self.assertFalse(mgr.stop_sync(wait_vram=False))

    def _run_stub_http_server(
        self, routes: Dict[str, Tuple[int, str, str]]
    ) -> Tuple[http.server.ThreadingHTTPServer, int]:
        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                code, ctype, body = routes.get(self.path, (404, "text/plain", "404 page not found\n"))
                payload = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, _fmt: str, *_args: object) -> None:
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = int(srv.server_address[1])
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, port

    def test_probe_profile_ignores_unrelated_http_servers(self) -> None:
        # 1. Go/generic server returning 404 on /health and /v1/models
        srv404, port404 = self._run_stub_http_server({})
        try:
            prof = dc.EngineProfile.from_dict(
                {
                    "id": "llama",
                    "name": "llama",
                    "port": port404,
                    "health_url": "http://127.0.0.1:{port}/health",
                    "models_url": "http://127.0.0.1:{port}/v1/models",
                }
            )
            self.assertEqual(de.probe_profile(prof, timeout_s=0.5), ("down", None))
            self.assertEqual(de.probe_profile(prof, timeout_s=0.5, allow_tcp_busy=True), ("down", None))
        finally:
            srv404.shutdown()
            srv404.server_close()

        # 2. Generic backend with 200 /health but 404 /v1/models
        srv_h, port_h = self._run_stub_http_server({"/health": (200, "application/json", '{"status":"ok"}')})
        try:
            prof = dc.EngineProfile.from_dict(
                {
                    "id": "llama",
                    "name": "llama",
                    "port": port_h,
                    "health_url": "http://127.0.0.1:{port}/health",
                    "models_url": "http://127.0.0.1:{port}/v1/models",
                }
            )
            self.assertEqual(de.probe_profile(prof, timeout_s=0.5), ("down", None))
        finally:
            srv_h.shutdown()
            srv_h.server_close()

        # 3. SPA returning 200 HTML on all paths
        srv_spa, port_spa = self._run_stub_http_server(
            {
                "/health": (200, "text/html", "<!doctype html><html><body>App</body></html>"),
                "/v1/models": (200, "text/html", "<!doctype html><html><body>App</body></html>"),
            }
        )
        try:
            prof = dc.EngineProfile.from_dict(
                {
                    "id": "strata",
                    "name": "strata",
                    "port": port_spa,
                    "health_url": "http://127.0.0.1:{port}/v1/models",
                    "models_url": "http://127.0.0.1:{port}/v1/models",
                }
            )
            self.assertEqual(de.probe_profile(prof, timeout_s=0.5), ("down", None))
        finally:
            srv_spa.shutdown()
            srv_spa.server_close()

        # 4. Generic reverse-proxy 503 HTML is NOT misclassified as LLM busy
        srv_503, port_503 = self._run_stub_http_server(
            {"/health": (503, "text/html", "<html>503 Service Temporarily Unavailable</html>")}
        )
        try:
            prof = dc.EngineProfile.from_dict(
                {
                    "id": "llama",
                    "name": "llama",
                    "port": port_503,
                    "health_url": "http://127.0.0.1:{port}/health",
                    "models_url": "http://127.0.0.1:{port}/v1/models",
                }
            )
            self.assertEqual(de.probe_profile(prof, timeout_s=0.5), ("down", None))
        finally:
            srv_503.shutdown()
            srv_503.server_close()

    def test_probe_profile_detects_real_llm_servers_and_busy_states(self) -> None:
        # 1. llama.cpp idle (/health + /v1/models)
        srv_ok, port_ok = self._run_stub_http_server(
            {
                "/health": (200, "application/json", '{"status":"ok"}'),
                "/v1/models": (200, "application/json", '{"object":"list","data":[{"id":"qwen4-35b-a3b"}]}'),
            }
        )
        try:
            prof = dc.EngineProfile.from_dict(
                {
                    "id": "llama",
                    "name": "llama",
                    "port": port_ok,
                    "health_url": "http://127.0.0.1:{port}/health",
                    "models_url": "http://127.0.0.1:{port}/v1/models",
                }
            )
            self.assertEqual(de.probe_profile(prof, timeout_s=0.5), ("idle", "qwen4-35b-a3b"))
        finally:
            srv_ok.shutdown()
            srv_ok.server_close()

        # 2. llama.cpp 503 loading / no slot available
        srv_busy, port_busy = self._run_stub_http_server(
            {
                "/health": (
                    503,
                    "application/json",
                    '{"error":{"code":503,"message":"Loading model","type":"unavailable_error"}}',
                )
            }
        )
        try:
            prof = dc.EngineProfile.from_dict(
                {
                    "id": "llama",
                    "name": "llama",
                    "port": port_busy,
                    "health_url": "http://127.0.0.1:{port}/health",
                    "models_url": "http://127.0.0.1:{port}/v1/models",
                }
            )
            self.assertEqual(de.probe_profile(prof, timeout_s=0.5), ("busy", None))
        finally:
            srv_busy.shutdown()
            srv_busy.server_close()

        # 3. Strata / OpenAI-compatible (/v1/models as both health & models)
        srv_st, port_st = self._run_stub_http_server(
            {"/v1/models": (200, "application/json", '{"object":"list","data":[{"id":"qwen4-35b-a3b-ud-q3_k_xl"}]}')}
        )
        try:
            prof = dc.EngineProfile.from_dict(
                {
                    "id": "strata",
                    "name": "strata",
                    "port": port_st,
                    "health_url": "http://127.0.0.1:{port}/v1/models",
                    "models_url": "http://127.0.0.1:{port}/v1/models",
                }
            )
            self.assertEqual(de.probe_profile(prof, timeout_s=0.5), ("idle", "qwen4-35b-a3b-ud-q3_k_xl"))
        finally:
            srv_st.shutdown()
            srv_st.server_close()

    def test_probe_profile_timeout_only_busy_for_managed_process(self) -> None:
        stop_ev = threading.Event()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(5)
        port = int(sock.getsockname()[1])

        def _stall_accept() -> None:
            sock.settimeout(0.1)
            conns = []
            while not stop_ev.is_set():
                try:
                    c, _ = sock.accept()
                    conns.append(c)
                except socket.timeout:
                    continue
                except OSError:
                    break
            for c in conns:
                try:
                    c.close()
                except OSError:
                    pass

        t = threading.Thread(target=_stall_accept, daemon=True)
        t.start()
        try:
            prof = dc.EngineProfile.from_dict(
                {
                    "id": "llama",
                    "name": "llama",
                    "port": port,
                    "health_url": "http://127.0.0.1:{port}/health",
                    "models_url": "http://127.0.0.1:{port}/v1/models",
                }
            )
            self.assertEqual(de.probe_profile(prof, timeout_s=0.2, allow_tcp_busy=False), ("down", None))
            self.assertEqual(de.probe_profile(prof, timeout_s=0.2, allow_tcp_busy=True), ("busy", None))
        finally:
            stop_ev.set()
            sock.close()
            t.join(timeout=1.0)

    def test_start_profile_fails_fast_when_port_is_occupied(self) -> None:
        srv, port = self._run_stub_http_server({})
        try:
            with tempfile.TemporaryDirectory() as tmp:
                prof = dc.EngineProfile.from_dict(
                    {
                        "id": "occupied-test",
                        "name": "Occupied Test",
                        "working_dir": tmp,
                        "port": port,
                        "start_cmd": [sys.executable, "-c", "import time; time.sleep(10)"],
                    }
                )
                mgr = de.DockEngineManager()
                ok, msg = mgr.start_profile_sync(prof, ctx=32768, toggle_state={})
                self.assertFalse(ok)
                self.assertIn(f"Port {port}", msg)
                self.assertEqual(mgr.state, "off")
                self.assertIsNone(mgr.running_profile_id)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_examples_profiles_includes_muse_glimmer_1_5(self) -> None:
        ex_path = REPO_ROOT / "examples" / "profiles.example.json"
        store = dc.load_dock_store(ex_path)
        muse = store.get_profile("muse-glimmer-1.5")
        self.assertEqual(muse.id, "muse-glimmer-1.5")
        self.assertEqual(muse.default_ctx, 131072)
        cmd = dc.render_command(muse.start_cmd, muse, ctx=131072, toggle_state={"reasoning": True})
        self.assertIn("--reasoning-effort high", " ".join(cmd))
        self.assertIn("--kv-profile", cmd)

    def test_examples_and_samples_include_strata_nemochonk(self) -> None:
        ex_path = REPO_ROOT / "examples" / "profiles.example.json"
        store = dc.load_dock_store(ex_path)
        nemo = store.get_profile("strata-nemochonk")
        self.assertEqual(nemo.id, "strata-nemochonk")
        self.assertEqual(nemo.port, 19242)
        self.assertEqual(nemo.default_ctx, 65536)
        cmd = dc.render_command(nemo.start_cmd, nemo, ctx=65536, toggle_state={"thinking_budget": True})
        self.assertEqual(
            cmd,
            [
                "python3",
                "scripts/run_nemochonk_safe.py",
                "--port",
                "19242",
                "--strict-port",
                "--ctx",
                "65536",
                "--reasoning-budget",
                "4096",
            ],
        )
        sample_ids = [p.id for p in dc.build_sample_profiles()]
        self.assertIn("strata-nemochonk", sample_ids)


if __name__ == "__main__":
    unittest.main()
