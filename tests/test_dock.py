#!/usr/bin/env python3
"""Pure-stdlib unit tests for local-llm-dock config, manifest import, OpenCode sync, and git_guard."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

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
                "--port", "8080", "--strict-port", "--ctx", "262144",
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
                                "settings": {"baseURL": "http://127.0.0.1:8080/v1"},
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
        mgr.stop_sync(wait_vram=False)
        self.assertEqual(mgr.state, "off")
        self.assertIsNone(mgr.running_profile_id)
        self.assertFalse(mgr.is_managed_running())

    def test_examples_profiles_includes_muse_glimmer_1_5(self) -> None:
        ex_path = REPO_ROOT / "examples" / "profiles.example.json"
        store = dc.load_dock_store(ex_path)
        muse = store.get_profile("muse-glimmer-1.5")
        self.assertEqual(muse.id, "muse-glimmer-1.5")
        self.assertEqual(muse.default_ctx, 131072)
        cmd = dc.render_command(muse.start_cmd, muse, ctx=131072, toggle_state={"reasoning": True})
        self.assertIn("--reasoning-effort high", " ".join(cmd))
        self.assertIn("--kv-profile", cmd)


if __name__ == "__main__":
    unittest.main()
