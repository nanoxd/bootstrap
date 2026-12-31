.PHONY: update bun bun-audit python python-audit install audit brew cli muse skills fish-plugins agent-config desktop-power macOS spotlight-exclusions rust git-signing repos t3-ops t3-fleet sim-janitor sim-janitor-uninstall test

HOST_OS := $(shell uname -s)
PROFILE_FILE := $(HOME)/.local/state/bootstrap/profile
ifneq ($(wildcard $(PROFILE_FILE)),)
SAVED_PROFILE := $(shell /bin/cat "$(PROFILE_FILE)")
ifeq ($(HOST_OS),Linux)
OMARCHY_PROFILE ?= $(SAVED_PROFILE)
else
BOOTSTRAP_PROFILE ?= $(SAVED_PROFILE)
endif
endif
OMARCHY_PROFILE ?= worker
BOOTSTRAP_PROFILE ?= server
export BOOTSTRAP_PROFILE OMARCHY_PROFILE
ifneq ($(words $(BOOTSTRAP_PROFILE) $(OMARCHY_PROFILE)),2)
$(error Invalid profile selection)
endif
ifeq ($(filter server personal production,$(BOOTSTRAP_PROFILE)),)
$(error Invalid BOOTSTRAP_PROFILE)
endif
ifeq ($(filter worker workstation,$(OMARCHY_PROFILE)),)
$(error Invalid OMARCHY_PROFILE)
endif
ifeq ($(BOOTSTRAP_PROFILE),production)
ifeq ($(strip $(MAKECMDGOALS)),)
$(error Production requires an explicit read-only target)
endif
ifneq ($(filter-out plan mise-plan record-drift schedule-drift,$(MAKECMDGOALS)),)
$(error Production supports only plan, record-drift and schedule-drift)
endif
endif
# Intel Macs retain native Homebrew. Pass the same selection to nested makes.
HOST_PLATFORM := $(HOST_OS)-$(shell uname -m)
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
SKL_SYNC_FLAGS ?= $(if $(filter Linux,$(HOST_OS)),--locked)

ifeq ($(HOST_OS),Linux)
INSTALL_COMMAND := ./omarchy install
AUDIT_COMMAND := ./omarchy audit
else
INSTALL_COMMAND := ./setup
AUDIT_COMMAND := /usr/bin/python3 -B audit "$(BOOTSTRAP_PROFILE)"
endif

install:
	$(INSTALL_COMMAND)
	@$(MAKE) remember-profile
ifeq ($(PACKAGE_BACKEND),mise)
	@$(MAKE) post-install-drift
endif

.PHONY: remember-profile
remember-profile:
	@/usr/bin/python3 -B profiles.py remember

.PHONY: audit-software
audit audit-software:
	@status=0; $(AUDIT_COMMAND) || status=1; \
	for check in bun-audit python-audit signers-audit github-access-audit $(if $(filter audit,$@),dotfiles-audit); do $(MAKE) $$check || status=1; done; \
	exit $$status

update:
ifneq ($(BOOTSTRAP_BACKEND)-$(PACKAGE_BACKEND),mise-mise)
	@echo "Routine updates require mise. Use make install for native recovery." >&2; exit 1
else
	/usr/bin/python3 -B repositories.py
	$(MAKE) apply-resources
	$(MAKE) check
endif

# Name diverged, off-main or edited setup checkouts before a rollout. Set
# PREFLIGHT_FLAGS=--cached to compare with the last fetched origin/main.
.PHONY: preflight
preflight:
	@/usr/bin/python3 -B repositories.py preflight $(PREFLIGHT_FLAGS)

.PHONY: signers signers-audit
signers:
	/usr/bin/python3 -B allowed_signers.py install

signers-audit:
	/usr/bin/python3 -B allowed_signers.py audit

.PHONY: github-access github-access-plan github-access-audit github-access-check
github-access:
	/usr/bin/python3 -B github_access.py install

# Read-only and offline.
github-access-plan github-access-audit:
	@/usr/bin/python3 -B github_access.py $(@:github-access-%=%)

# Clones GITHUB_REPO, or a private repository gh can see, over HTTPS and SSH.
github-access-check:
	@/usr/bin/python3 -B github_access.py check $(GITHUB_REPO)

.PHONY: opencode opencode-token-pass
opencode-token-pass: opencode
	/usr/bin/python3 -B opencode_token_pass.py

opencode bun:
	/usr/bin/python3 -B mise_tools.py $@
	/usr/bin/python3 -B mise_tools.py $@ --audit

bun-audit:
	/usr/bin/python3 -B mise_tools.py bun --audit

python:
	/usr/bin/python3 -B python_runtime.py install

python-audit:
	/usr/bin/python3 -B python_runtime.py audit

.PHONY: brew-setup
brew brew-setup:
ifeq ($(PACKAGE_BACKEND),mise)
	@test "$$(uname -s)" = Darwin || { echo "make brew requires macOS"; exit 1; }
	@command -v mise >/dev/null || brew install mise
	/usr/bin/python3 -B mise_packages.py $(if $(filter brew-setup,$@),setup,install)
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
	@AGENT_CONFIG_DIR="$(AGENT_CONFIG_DIR)" ./agent-config --prepare-skills
	@sync_status=0; mirror_status=0; \
		skl sync $(SKL_SYNC_FLAGS) || sync_status=$$?; \
		if [ "$$sync_status" -eq 0 ] || [ -d "$(HOME)/.agents/skills" ]; then \
			"$(AGENT_CONFIG_DIR)/agent-config" --skills-only --apply || mirror_status=$$?; \
		fi; \
		if [ "$$sync_status" -ne 0 ]; then exit "$$sync_status"; fi; \
		exit "$$mirror_status"
	skl doctor

fish-plugins agent-config macOS spotlight-exclusions git-signing repos:
	./$@

desktop-power:
	/usr/bin/python3 -B desktop_power.py install

rust:
ifeq ($(BOOTSTRAP_BACKEND),mise)
	/usr/bin/python3 -B mise_tools.py rust
else
	./Cargofile
endif

.PHONY: runtimes
runtimes:
	/usr/bin/python3 -B mise_tools.py "$(if $(filter mise,$(PACKAGE_BACKEND)),omarchy-)$${OMARCHY_PROFILE:-worker}"

t3-fleet:
	/usr/bin/python3 -B t3-fleet

t3-ops:
	@if [ -x "$(HOME)/dev/t3-ops/install.sh" ]; then "$(HOME)/dev/t3-ops/install.sh"; \
	else echo "No ~/dev/t3-ops checkout. Run make repos first."; fi

sim-janitor:
	./sim-janitor-install

sim-janitor-uninstall:
	./sim-janitor-install uninstall

.PHONY: sim-janitor-build sim-janitor-intel sim-janitor-check sim-janitor-test
sim-janitor-build:
	./janitor/build.sh

sim-janitor-intel:
	./janitor/build.sh intel

sim-janitor-check:
	./janitor/build.sh check

sim-janitor-test: sim-janitor-check
	/usr/bin/python3 -B -m unittest discover -s tests -p 'test_sim_janitor*.py'

test: sim-janitor-check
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

.PHONY: plan apply verify check
apply: apply-resources
	@$(MAKE) record-drift

.PHONY: apply-resources
apply-resources:
ifneq ($(BOOTSTRAP_BACKEND)-$(PACKAGE_BACKEND),mise-mise)
	@echo "make apply requires mise. Use make install for native recovery." >&2; exit 1
else
	@HOMEBREW_NO_AUTO_UPDATE=1 /usr/bin/python3 -B mise_packages.py apply
	@$(MAKE) signers
	@$(MAKE) github-access
ifeq ($(HOST_OS),Darwin)
	@$(MAKE) cli CLI_STAGE=apps
endif
endif

.PHONY: plan-full
plan plan-full:
	@/usr/bin/python3 -B mise_packages.py plan --scope $(if $(filter plan,$@),routine,full)
ifeq ($(HOST_OS),Darwin)
	@if test "$@" = plan-full; then $(MAKE) plan-macos-setup; fi
endif

.PHONY: plan-macos-setup
plan-macos-setup:
	@if ./mise-bootstrap macos command-line-tools apply --help >/dev/null 2>&1; then ./mise-bootstrap macos command-line-tools apply --dry-run; fi
	@./mise-bootstrap user apply --dry-run
	@if test -e "$(HOME)/Library/LaunchAgents/dev.nanoxd.sim-janitor.plist"; then echo "Keeping native simulator janitor"; else ./mise-bootstrap macos launchd-agents apply --dry-run; fi
	@if test "$(BOOTSTRAP_PROFILE)" = personal; then BOOTSTRAP_BACKEND=mise ./repos plan; fi

# Keep offline audits and native recovery independent of the online plan.
.PHONY: record-drift
record-drift:
	@code=0; /usr/bin/python3 -B mise_packages.py drift --record >/dev/null || code=$$?; \
	case $$code in 0) echo "Bootstrap drift check clean" ;; \
	2) echo "Bootstrap changes pending. Run make plan-full for details." ;; \
	*) echo "Bootstrap drift unknown. Check mise_packages.py drift." >&2; exit 1 ;; esac

# Only reuse successful checks within this invocation.
check:
	@failed=0; reuse=; $(MAKE) audit-software && reuse=--after-audit || failed=1; \
	BOOTSTRAP_PROFILE="$(BOOTSTRAP_PROFILE)" /usr/bin/python3 -B verify_dotfiles.py $$reuse || failed=1; \
	if test "$(PACKAGE_BACKEND)" = mise; then $(MAKE) record-drift || failed=1; fi; exit $$failed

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
	@set -e; profile=$$(/usr/bin/python3 -B -c 'from profiles import selected_profile; print(selected_profile(explicit=True))'); \
	case "$$(uname -s)" in Darwin) set -- macos launchd-agents ;; Linux) set -- linux systemd-units ;; *) exit 1 ;; esac; \
	cd /; env -i HOME="$$HOME" PATH="$$PATH" XDG_RUNTIME_DIR="$$XDG_RUNTIME_DIR" DBUS_SESSION_BUS_ADDRESS="$$DBUS_SESSION_BUS_ADDRESS" \
	  MISE_CONFIG_DIR="$$HOME/dev/bootstrap/provisioning/drift" MISE_SYSTEM_CONFIG_DIR=/dev/null MISE_AUTO_ENV=false \
	  DRIFT_PROFILE="$$profile" mise bootstrap "$$@" apply --yes
