# Contributing to dev-session

Thanks for helping. Bug reports, fixes, docs and new features are all welcome.

Everyone taking part agrees to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before you start

- **Bugs:** open an issue with what you ran, what happened and what you expected. Include `dev-session doctor` output and your OS.
- **Features:** open an issue first so we can agree on the design before you write code. Small fixes can go straight to a pull request.
- **Security problems:** don't open an issue; see [SECURITY.md](SECURITY.md).
- New here? Look for issues labelled **good first issue**.

## How the code is laid out

```
bin/dev-session            the CLI (one Python file, standard library only)
config/tmux.conf           keys, menu and footer
platform/restore_hook.py   launchd / systemd hook that restores sessions at login
skills/dev-session/        the /dev-session and /ds commands for Claude Code and Grok
setup.sh                   installer
tests/test_integration.py  integration tests (CI on macOS and Linux)
AGENTS.md                  setup instructions for AI agents (CLAUDE.md points to it)
```

## Running the tests

You need Python 3.8+, tmux 3.3+ and Git.

```bash
python3 -m unittest discover -s tests -v
```

CI also runs the [Ruff](https://docs.astral.sh/ruff/) linter with the settings in `ruff.toml`; run it yourself with `ruff check .`. A change can't be merged with Ruff warnings.

The tests use a throwaway home folder and tmux socket, so they never touch your real sessions. `ssh`, the agents and the init system are replaced by stubs, and "other machines" are folders on your own disk. CI runs the same tests on macOS and Linux.

## Rules for changes

- **Standard library only, Python 3.8+.** `dev-session` is copied onto machines that may have nothing else installed.
- **Every change comes with tests.** A bug fix has a test that failed before the fix.
- **No fixed sleeps in tests.** Wait for the condition you're checking (the helpers include `wait_for`). Tests that depend on timing must not be snapshot tests.
- **Never hide a bug to make a test pass.** If a test fails, find out whether the code or the test environment is wrong, and fix that.
- **Quote everything that reaches a shell.** Commands sent over `ssh` or `sudo` are built with `shlex`; keep it that way.
- **Keep the docs in step.** If a command or option changes, update the usage text at the top of `bin/dev-session`, the README, and AGENTS.md (which AI agents follow to install it).
- **Existing installs keep working.** Config and install paths still use the old name `tmux-session-manager`; don't rename them without a migration.

## Adding an agent (Codex, Gemini, …)

Agents live in `bin/dev-session`. Each needs:

1. a flag (`--claude`, `--grok`) and the places that turn flags into an agent name;
2. `agent_argv`: how to start it with a caller-chosen conversation ID, and how to resume that conversation;
3. `conversation_exists`: where the agent saves conversations, so a restart resumes instead of starting fresh;
4. `cmd_doctor`: so `doctor` reports whether it's installed;
5. a stub in the tests' `STUBS` and tests for start, resume after a reboot, and `--wt`.

If the agent can't take a conversation ID at launch, say so in the issue first; resuming after a reboot depends on it.

## Pull requests

- Branch from `main` and open the PR against `main`.
- Say what changed and why, and how you tested it.
- CI must pass. A maintainer reviews every PR before it's merged.

By contributing you agree that your work is released under the [MIT License](LICENSE).
