PYTHON ?= python3
LAB ?=
LANG_UI ?=

.PHONY: help dock dock-show install uninstall import-lab screenshot test install-hooks privacy-check clean

help:
	@echo ""
	@echo "  local-llm-dock — Multi-Engine Glass Control Center for Local LLM Home Labs"
	@echo "  --------------------------------------------------------------------------"
	@echo "  make dock              Start top-bar tray icon (zero VRAM until flipped ON)"
	@echo "  make dock-show         Start tray and open the floating Glass Panel immediately"
	@echo "  make install           Install login autostart + desktop app menu shortcut"
	@echo "  make uninstall         Remove login autostart + desktop app menu shortcut"
	@echo "  make import-lab LAB=.. Import a sibling lab's dock-profile.json (e.g. ../strata-lab)"
	@echo "  make screenshot        Regenerate docs/assets/dock-glass-panel.png in English"
	@echo "  make test              Run pure-stdlib unit tests + py_compile"
	@echo "  make install-hooks     Activate deterministic Git privacy & syntax hooks (.githooks/)"
	@echo "  make privacy-check     Audit HEAD with scripts/git_guard.py"
	@echo ""

dock:
	@$(PYTHON) scripts/dock_app.py $(if $(LANG_UI),--lang "$(LANG_UI)",)

dock-show:
	@$(PYTHON) scripts/dock_app.py --show $(if $(LANG_UI),--lang "$(LANG_UI)",)

install:
	@$(PYTHON) scripts/dock_app.py --install-autostart $(if $(LANG_UI),--lang "$(LANG_UI)",)

uninstall:
	@$(PYTHON) scripts/dock_app.py --uninstall-autostart

import-lab:
	@test -n "$(LAB)" || { echo "Usage: make import-lab LAB=/path/to/strata-lab"; exit 1; }
	@$(PYTHON) scripts/dock_app.py --import-lab "$(LAB)"

screenshot:
	@$(PYTHON) scripts/dock_app.py --lang en --screenshot docs/assets/dock-glass-panel.png

test:
	@$(PYTHON) -m py_compile scripts/*.py tests/*.py
	@$(PYTHON) -m unittest discover -s tests -v

install-hooks:
	@chmod +x .githooks/pre-commit .githooks/commit-msg .githooks/pre-push scripts/*.py
	@git config core.hooksPath .githooks
	@echo "[hooks] Activated .githooks/pre-commit, .githooks/commit-msg, and .githooks/pre-push"

privacy-check:
	@$(PYTHON) scripts/git_guard.py --head

clean:
	@rm -rf scripts/__pycache__ tests/__pycache__
