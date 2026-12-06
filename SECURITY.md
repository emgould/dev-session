# Security

`dev-session` runs commands on your machines over SSH and starts coding agents in tmux, so security problems matter. Thank you for reporting them.

## Reporting a vulnerability

Please report it privately: on GitHub, open the **Security** tab of this repository and choose **Report a vulnerability**. Don't open a public issue for it.

Include what you found, how to reproduce it, and what an attacker could do with it. You'll get a reply within a week. Once a fix is released, you'll be credited in the release notes unless you'd rather not be.

## Supported versions

Only the latest version on `main` gets security fixes. Update with `dev-session upgrade --machine all`.

## What's in scope

- Command injection or quoting problems in the `ssh`, `sudo` and `tmux` commands `dev-session` builds.
- Files written with permissions that are too open (session records, `machines.json`).
- Anything in `setup.sh`, `machine add` or `upgrade` that runs code or changes files it shouldn't.

Out of scope: problems in tmux, SSH, Tailscale, Claude Code or Grok themselves. Please report those to their projects.
