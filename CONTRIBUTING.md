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
skills/dev-session/        the /dev-session and /ds commands for Claude Code, Grok, Pi, Codex and Antigravity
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

## Adding an agent (Gemini, …)

Everything about an agent is in one class in `bin/dev-session`, beside `Claude`, `Grok`, `Pi`, `Codex` and `Agy`:

1. Write the class. The comments in `Agent` say what each method returns:
   - `start` and `resume`: the command that starts a conversation with the ID it is given, and the one that continues it;
   - `own_ids` with `working_on`, only if the agent can't be given an ID: which conversation a process has open, from something only that process can have (a lock or an open file), never from which file is newest;
   - `begin`, only if the agent can't be given an ID: have it make an empty conversation first and return the ID it gave it;
   - `saved`: whether the agent has saved that conversation, so a restart resumes instead of starting fresh;
   - `turns`: the conversation as text, for `switch-agent`. Only read the agent's files;
   - `with_prompt`, if a first message isn't simply the last argument;
   - `copies_files` with its methods, only if a copy of the agent's saved conversation can be continued on another machine. Without it, `move` hands over a transcript.
2. Add it to `AGENTS`. Its `--NAME` option, `doctor`, `--inherit`, `adopt`, `switch-agent` and `move` come from there. Add an example to `EXAMPLES`.
3. If its installer uses a folder that SSH commands don't have on `PATH`, add that beside `~/.local/bin` at the top of the file.
4. `/ds`: name it in `skills/dev-session/SKILL.md`, and if it doesn't read `~/.claude/skills`, add the place where it does to `all_files`, which setup and uninstall both use.
5. Add a stub to the tests' `STUBS` that takes the options you use as the real one does, and tests for start, resume after a stop and a reboot, a conversation that was never saved, `switch-agent` both ways, and `move`.
6. Name it in the README, AGENTS.md and the usage text.

If the agent can't take a conversation ID at launch, can't make an empty conversation and say its ID, and there is no sure way to find the one it chose, say so in the issue first; resuming after a reboot depends on it.

## Pull requests

- Branch from `main` and open the PR against `main`.
- Say what changed and why, and how you tested it.
- CI must pass. A maintainer reviews every PR before it's merged.

By contributing you agree that your work is released under the [MIT License](LICENSE).
