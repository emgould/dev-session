## What and why

<!-- What does this change, and what problem does it solve? Link the issue: Fixes #123 -->

## How you tested it

<!-- Commands you ran and what you saw. Name the OS. -->

- [ ] `python3 -m unittest discover -s tests` passes
- [ ] `ruff check .` is clean
- [ ] New behaviour has tests (a bug fix has a test that failed before)

## Checklist

- [ ] Standard library only, works on Python 3.8+
- [ ] Usage text in `bin/dev-session`, README and AGENTS.md updated if a command or option changed
- [ ] No hostnames, user names or other private details in code, tests or docs

The PR title becomes the commit message on `main`, so make it say what the change does.
