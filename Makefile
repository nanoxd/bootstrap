.PHONY: update bun bun-audit python python-audit install audit brew cli muse skills fish-plugins agent-config desktop-power macOS spotlight-exclusions rust git-signing repos t3-ops t3-fleet sim-janitor sim-janitor-uninstall test

BOOTSTRAP_PROFILE ?= server
# Intel Macs retain native Homebrew. Pass the same selection to nested makes.
ifeq ($(BOOTSTRAP_PROFILE),production)
ifeq ($(strip $(MAKECMDGOALS)),)
$(error Production requires an explicit read-only target)
endif
ifneq ($(filter-out plan mise-plan record-drift schedule-drift,$(MAKECMDGOALS)),)
$(error Production supports only plan, record-drift and schedule-drift)
endif
endif
HOST_PLATFORM := $(shell uname -s)-$(shell uname -m)
BOOTSTRAP_BACKEND ?= $(if $(filter Darwin-x86_64,$(HOST_PLATFORM)),native,mise)
PACKAGE_BACKEND ?= $(BOOTSTRAP_BACKEND)
AUDIT_BACKEND ?= $(BOOTSTRAP_BACKEND)
MACOS_BACKEND ?= $(BOOTSTRAP_BACKEND)
export BOOTSTRAP_BACKEND PACKAGE_BACKEND AUDIT_BACKEND MACOS_BACKEND
BACKENDS := $(BOOTSTRAP_BACKEND) $(PACKAGE_BACKEND) $(AUDIT_BACKEND) $(MACOS_BACKEND)
ifneq ($(words $(filter native mise,$(BACKENDS))),4)
$(error Each backend must be mise or native)
endif
CLI_STAGE ?= all
AGENT_CONFIG_DIR ?= $(HOME)/dev/agent-config
SKL_SYNC_FLAGS ?= $(if $(filter Linux,$(shell uname -s)),--locked)

ifeq ($(shell uname -s),Linux)
install:
	./omarchy install
ifeq ($(PACKAGE_BACKEND),mise)
	@$(MAKE) post-install-drift
endif

audit:
	@status=0; ./omarchy audit || status=1; $(MAKE) bun-audit || status=1; $(MAKE) python-audit || status=1; $(MAKE) dotfiles-audit || status=1; exit $$status
else
install:
	./setup
ifeq ($(PACKAGE_BACKEND),mise)
	@$(MAKE) post-install-drift
endif

audit:
	@status=0; /usr/bin/python3 -B audit "$(BOOTSTRAP_PROFILE)" || status=1; $(MAKE) bun-audit || status=1; $(MAKE) python-audit || status=1; $(MAKE) dotfiles-audit || status=1; exit $$status
endif

update:
	git pull --ff-only
	$(MAKE) install

.PHONY: opencode
opencode:
	/usr/bin/python3 -B mise_tools.py opencode
	/usr/bin/python3 -B mise_tools.py opencode --audit

bun:
	/usr/bin/python3 -B mise_tools.py bun
	$(MAKE) bun-audit

bun-audit:
	/usr/bin/python3 -B mise_tools.py bun --audit

python:
	/usr/bin/python3 -B python_runtime.py install

python-audit:
	/usr/bin/python3 -B python_runtime.py audit

brew:
ifeq ($(PACKAGE_BACKEND),mise)
	@test "$$(uname -s)" = Darwin || { echo "make brew requires macOS"; exit 1; }
	@command -v mise >/dev/null || brew install mise
	/usr/bin/python3 -B mise_packages.py install
else
	brew bundle --verbose --file=./Brewfile
	/usr/bin/python3 -B mise_tools.py yt-dlp
ifeq ($(BOOTSTRAP_PROFILE),personal)
	@# Personal apps shouldn't stop the bootstrap. mas fails when the App Store
	@# is signed out, and one broken cask shouldn't block fish, signing or Rust.
	brew bundle --verbose --file=./Brewfile.personal || \
		printf '\nSome personal apps failed to install. Sign in to the App Store if mas apps failed, then run make brew again.\n'
endif
endif
	$(MAKE) cli CLI_STAGE=apps || printf '\nRetry apps with BOOTSTRAP_PROFILE=$(BOOTSTRAP_PROFILE) make cli CLI_STAGE=apps.\n'

cli:
	/usr/bin/python3 -B cli_installs.py --profile "$(BOOTSTRAP_PROFILE)" --stage "$(CLI_STAGE)" $(if $(CLI_ITEM),--only "$(CLI_ITEM)")

muse:
	$(MAKE) cli BOOTSTRAP_PROFILE=personal CLI_ITEM=muse CLI_STAGE=apps

skills:
	@test -f "$(AGENT_CONFIG_DIR)/install.py" || { echo "Missing agent-config. Run make agent-config first." >&2; exit 1; }
	@command -v uv >/dev/null || { echo "Install uv to mirror agent skills." >&2; exit 1; }
	@help=$$(uv run "$(AGENT_CONFIG_DIR)/install.py" --help) && \
		printf '%s\n' "$$help" | grep -q -- '--skills-only' || \
		{ echo "Update agent-config to a version supporting --skills-only before syncing." >&2; exit 1; }
	@sync_status=0; mirror_status=0; \
		skl sync $(SKL_SYNC_FLAGS) || sync_status=$$?; \
		if [ "$$sync_status" -eq 0 ] || [ -d "$(HOME)/.agents/skills" ]; then \
			uv run "$(AGENT_CONFIG_DIR)/install.py" --skills-only --apply || mirror_status=$$?; \
		fi; \
		if [ "$$sync_status" -ne 0 ]; then exit "$$sync_status"; fi; \
		exit "$$mirror_status"
	skl doctor

fish-plugins:
	./fish-plugins

agent-config:
	./agent-config

desktop-power:
	/usr/bin/python3 -B desktop_power.py install

macOS:
	./macOS

spotlight-exclusions:
	./spotlight-exclusions

rust:
ifeq ($(BOOTSTRAP_BACKEND),mise)
	/usr/bin/python3 -B mise_tools.py rust
else
	./Cargofile
endif

.PHONY: runtimes
runtimes:
ifeq ($(PACKAGE_BACKEND),mise)
	/usr/bin/python3 -B mise_tools.py "omarchy-$${OMARCHY_PROFILE:-worker}"
else
	/usr/bin/python3 -B mise_tools.py "$${OMARCHY_PROFILE:-worker}"
endif

git-signing:
	./git-signing

repos:
	./repos

t3-fleet:
	/usr/bin/python3 -B t3-fleet

t3-ops:
	@if [ -x "$(HOME)/dev/t3-ops/install.sh" ]; then "$(HOME)/dev/t3-ops/install.sh"; \
	else echo "No ~/dev/t3-ops checkout. Run make repos first."; fi

sim-janitor:
	./sim-janitor-install

sim-janitor-uninstall:
	./sim-janitor-install uninstall

test:
	/usr/bin/python3 -m unittest discover -s tests

.PHONY: mise-plan mise-status mise-dry-run
mise-plan mise-status mise-dry-run:
	@/usr/bin/python3 -B mise_packages.py $(@:mise-%=%)

.PHONY: mise-macos-status mise-macos-dry-run
mise-macos-status:
	@./mise-bootstrap macos defaults status
mise-macos-dry-run:
	@./mise-bootstrap macos defaults apply --dry-run

.PHONY: dotfiles dotfiles-plan dotfiles-audit dotfiles-migrate dotfiles-restore
dotfiles dotfiles-plan dotfiles-audit dotfiles-migrate dotfiles-restore:
	@/usr/bin/python3 -B dotfiles.py $@

.PHONY: dotfiles-verify
dotfiles-verify:
	@BOOTSTRAP_PROFILE="$(BOOTSTRAP_PROFILE)" /usr/bin/python3 -B verify_dotfiles.py

.PHONY: plan apply verify
apply:
ifneq ($(BOOTSTRAP_BACKEND)-$(PACKAGE_BACKEND),mise-mise)
	@echo "make apply requires mise. Use make install for native recovery." >&2; exit 1
else
	@HOMEBREW_NO_AUTO_UPDATE=1 /usr/bin/python3 -B mise_packages.py apply
ifeq ($(shell uname -s),Darwin)
	@$(MAKE) rust
	@$(MAKE) cli CLI_STAGE=apps
else
	@$(MAKE) runtimes
	@command -v skl >/dev/null || /usr/bin/python3 -B mise_tools.py skl
endif
	@$(MAKE) record-drift
endif

plan: mise-plan
ifneq ($(BOOTSTRAP_PROFILE),production)
ifeq ($(BOOTSTRAP_BACKEND),mise)
	@/usr/bin/python3 -B mise_tools.py python --dry-run
ifeq ($(shell uname -s),Darwin)
	@/usr/bin/python3 -B mise_tools.py "$(BOOTSTRAP_PROFILE)" --dry-run
	@/usr/bin/python3 -B mise_tools.py rust --dry-run
	@if test "$(BOOTSTRAP_PROFILE)" = personal; then /usr/bin/python3 -B mise_tools.py mas --dry-run; fi
else
	@/usr/bin/python3 -B mise_tools.py "omarchy-$${OMARCHY_PROFILE:-worker}" --dry-run
	@command -v skl >/dev/null || /usr/bin/python3 -B mise_tools.py skl --dry-run
endif
endif
	@if test -f "$(HOME)/.bootstrap-dotfiles/active" || test -d "$(HOME)/.dotfiles"; then $(MAKE) dotfiles-plan; fi
ifeq ($(shell uname -s),Darwin)
	@if ./mise-bootstrap macos command-line-tools apply --help >/dev/null 2>&1; then ./mise-bootstrap macos command-line-tools apply --dry-run; fi
	@./mise-bootstrap firewall apply --dry-run
	@./mise-bootstrap user apply --dry-run
	@if test -e "$(HOME)/Library/LaunchAgents/dev.nanoxd.sim-janitor.plist"; then echo "Keeping native simulator janitor"; else ./mise-bootstrap macos launchd-agents apply --dry-run; fi
	@if test "$(BOOTSTRAP_PROFILE)" = personal; then BOOTSTRAP_BACKEND=mise ./repos plan; fi
else
	@systemctl is-active --quiet docker.service docker.socket || ./mise-bootstrap services apply --dry-run
endif
endif

# Keep offline audits and native recovery independent of the online plan.
.PHONY: record-drift
record-drift:
	@code=0; /usr/bin/python3 -B mise_packages.py drift --record >/dev/null || code=$$?; \
	case $$code in 0) echo "Bootstrap drift check clean" ;; \
	2) echo "Bootstrap changes pending. Run make mise-plan for details." ;; \
	*) echo "Bootstrap drift unknown. Check mise_packages.py drift." >&2; exit 1 ;; esac

verify: dotfiles-verify
ifeq ($(PACKAGE_BACKEND),mise)
	@$(MAKE) record-drift
endif

.PHONY: dotfiles-history
dotfiles-history:
	@test "$$(uname -s)" = Darwin && test -L "$(HOME)/.local/share/bootstrap/dot-history/config/config.toml" || { echo "Deploy personal Mac dotfiles first"; exit 1; }
	@"$(HOME)/.dotfiles/bin/dot-history" apply --yes
	@"$(HOME)/.dotfiles/bin/dot-history" services apply --yes mise-history

.PHONY: post-install-drift
post-install-drift: record-drift
	@if test -d "$$HOME/dev/bootstrap" && test "$$(pwd -P)" = "$$(cd "$$HOME/dev/bootstrap" && pwd -P)"; then \
	  BOOTSTRAP_PROFILE="$(BOOTSTRAP_PROFILE)" OMARCHY_PROFILE="$${OMARCHY_PROFILE:-worker}" $(MAKE) schedule-drift; \
	else echo "Skipping daily checks outside ~/dev/bootstrap"; fi

.PHONY: schedule-drift
schedule-drift:
	@test "$$(pwd -P)" = "$$(cd "$$HOME/dev/bootstrap" && pwd -P)" || { echo "Run in ~/dev/bootstrap" >&2; exit 1; }
	@set -e; profile=$$(/usr/bin/python3 -B -c 'import os, sys, profiles; name=os.getenv("OMARCHY_PROFILE" if sys.platform == "linux" else "BOOTSTRAP_PROFILE"); profiles.layers(sys.platform, name); print(name)'); \
	case "$$(uname -s)" in Darwin) set -- macos launchd-agents ;; Linux) set -- linux systemd-units ;; *) exit 1 ;; esac; \
	cd /; env -i HOME="$$HOME" PATH="$$PATH" XDG_RUNTIME_DIR="$$XDG_RUNTIME_DIR" DBUS_SESSION_BUS_ADDRESS="$$DBUS_SESSION_BUS_ADDRESS" \
	  MISE_CONFIG_DIR="$$HOME/dev/bootstrap/provisioning/drift" MISE_SYSTEM_CONFIG_DIR=/dev/null MISE_AUTO_ENV=false \
	  DRIFT_PROFILE="$$profile" mise bootstrap "$$@" apply --yes
