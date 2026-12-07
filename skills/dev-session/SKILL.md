---
name: dev-session
description: Open or start a dev-session tmux session on this machine and switch the user's terminal to it. Only when the user types /dev-session or /ds.
argument-hint: "[NAME [--claude|--grok] [--folder DIR] | NAME --wt WT | NAME --wt --folder DIR | sessions | machine-list]"
disable-model-invocation: true
---

# /dev-session

The user typed `/dev-session` (or `/ds`) with these arguments: `$ARGUMENTS`

Sessions always run on **this** machine, the one you are running on. Never add `--machine` with another machine's name.

## 1. Decide what to do

- **`sessions`:** run `dev-session list` and show the output to the user. It lists every session on every machine. Stop there.
- **`machine-list` or `machine list`:** run `dev-session machine list` and show the output to the user. Stop there.
- **Anything else:** the arguments are a dev-session command, e.g. `api --claude --folder api` or `api --wt web-test`. Go to step 3.
- **No arguments:** go to step 2.

## 2. Ask which session

Run `dev-session list --json`. It prints this machine's sessions as JSON rows with `name`, `agent`, `state` and `cwd`.

Ask the user with your multiple-choice question tool:
- Question: "Which session?"
- One choice per session. The label is the session name; the description is `agent · state · cwd`.
- The user can always type their own answer. Tell them in the question that they can type a dev-session command there, e.g. `db --claude --folder db`.
- If there are more than 4 sessions, show 3 and make the fourth choice "More sessions…". If the user picks it, ask again with the next 3 sessions, and so on.
- If there are no sessions, skip the question and ask the user for a dev-session command in plain text.

A session they picked is the command `NAME`. Text they typed is the command.

## 3. Start or open the session

Run the command on this machine, detached:

```
dev-session <command> --machine local --detach
```

Do not add `--detach` or `--machine local` if the command already has them. If the command has `--machine` with another machine's name, don't run it: tell the user that `/dev-session` only works on this machine and that they can run the command in a terminal instead.

On success it prints `Session NAME running`. NAME is the session to switch to. With `--wt WT`, it is WT.

If it fails, show the user the error and stop. If the error says no project folder is set, ask the user for this machine's project folder (a full path), run `dev-session --set-root DIR`, and then run the command again.

## 4. Switch to it

Run `printenv TMUX`.

- **Not empty** (you are running inside tmux): run `tmux switch-client -t "=NAME"`. The user's terminal now shows the session. Tell them in one line, e.g. "Switched to api."
- **Empty** (you are not inside tmux): you cannot switch the user's terminal. Tell them the session is running and that `dev-session NAME` in a terminal opens it.

Switching with `tmux switch-client` is allowed only for this command. Never run `tmux attach`.
