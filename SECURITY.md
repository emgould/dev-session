# Security

`dev-session` runs commands on your machines over SSH and starts coding agents in tmux, so security problems matter. Thank you for reporting them.

## Reporting a vulnerability

Please report it privately through GitHub's private vulnerability reporting:

**https://github.com/emgould/dev-session/security/advisories/new**

(or open the **Security** tab of this repository and choose **Report a vulnerability**). Don't open a public issue, discussion or pull request for it.

Include what you found, how to reproduce it, and what an attacker could do with it.

## What happens next

1. **Within 7 days** you'll get a reply confirming the report and whether it's accepted as a vulnerability.
2. We work on a fix in a private security advisory and keep you updated. You're welcome to help test it.
3. **Within 90 days** of the report, a fix is released and the advisory is published, with a CVE where it applies. If a fix needs longer, we agree on a new date with you.
4. You're credited in the advisory and the release notes unless you'd rather not be.

Please keep the details private until the advisory is published (coordinated disclosure).

## Supported versions

Only the latest version on `main` gets security fixes. Update with `dev-session upgrade --machine all`.

## What's in scope

- Command injection or quoting problems in the `ssh`, `sudo` and `tmux` commands `dev-session` builds.
- Files written with permissions that are too open (session records, `machines.json`).
- Anything in `setup.sh`, `machine add` or `upgrade` that runs code or changes files it shouldn't.

Out of scope: problems in tmux, SSH, Tailscale, Claude Code, Grok, Pi, Codex or Antigravity themselves. Please report those to their projects.
