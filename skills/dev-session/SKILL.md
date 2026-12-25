---
name: dev-session
description: Open or start a dev-session tmux session on this machine and switch the user's terminal to it. Only when the user types /dev-session or /ds.
argument-hint: "[NAME [--claude|--grok|--pi|--codex|--agy|--terminal] [--folder DIR] | NAME --wt | NAME --wt WT | stop NAME | rm NAME | rename OLD NEW | switch-agent AGENT | move NAME --to MACHINE [--with-code|--conversation-only] | sessions | machine-list]"
disable-model-invocation: true
---

# /dev-session

The user typed `/dev-session` (or `/ds`) with these arguments: `$ARGUMENTS`

Pi drops the quotes around an argument. If you are Pi and some of the words only make sense as one argument (a folder with spaces), quote them again in the command.

If you are Codex: the user typed `$dev-session` (or `$ds`), and the arguments are the words after it in their message. Wherever this text says `/ds` or `/dev-session`, say `$ds` or `$dev-session` to the user. Your sandbox stops `dev-session` and `tmux` from reaching tmux, so ask to run each of these commands outside the sandbox from the start, and tell the user why.

If you are Antigravity: the arguments are the words after the command in the user's message. If your terminal sandbox is on, `dev-session` and `tmux` can't reach tmux from inside it, so ask to run each of these commands outside the sandbox from the start, and tell the user why.

Sessions always run on **this** machine, the one you are running on. Never add `--machine` with another machine's name. The only exception is `move`.

## 1. Decide what to do

- **`sessions`:** run `dev-session list` and show the output to the user. It lists every session on every machine. Stop there.
- **`machine-list` or `machine list`:** run `dev-session machine list` and show the output to the user. Stop there.
- **`stop NAME` or `rm NAME`:** `stop` closes a session, and its name continues it later. `rm` also forgets it, so its name starts fresh; its files are kept, and its folder is removed only if it is empty and dev-session made it.
  1. Run `dev-session list --json` and find NAME. If its `state` is `running` or `waiting`, ask the user to confirm, because whatever runs in it is closed. If NAME is the session you are running in, say that this ends your conversation too. If it isn't running or isn't listed, don't ask.
  2. Run `dev-session stop NAME --machine local --yes` or `dev-session rm NAME --machine local --yes` and show the user the result. Stop there; don't switch sessions.
- **`rename OLD NEW`:** run `dev-session rename OLD NEW --machine local` and show the user the result. Don't ask first: a running agent keeps running. Stop there; don't switch sessions.
- **`switch-agent AGENT`:** hands the session you are running in to another agent (`claude`, `grok`, `pi`, `codex` or `agy`), with a transcript of the conversation so far. Switching back later resumes your own conversation.
  1. Tell the user, in one message, that this conversation ends now and their tab reopens with AGENT, which is given the transcript.
  2. Then, as your last step, run `dev-session switch-agent AGENT --machine local`. Run nothing after it. If it prints an error instead of "Switching …", show the error.
- **`move NAME --to MACHINE`:** closes an agent session and continues it on another machine (`local` is this one). A session in a project's main folder moves only its conversation, into the same folder there as that folder is. A session in a worktree can take its Git branch and uncommitted changes along (never ignored files such as `.env`), or move only its conversation into the project's main folder there. Claude and Pi continue their own conversation; Grok, Codex and Antigravity get a transcript in a new conversation.
  1. Run `dev-session` with the arguments as typed, without `--yes`, and with `</dev/null` at the end. It shows what would be moved and stops with "Not moved". Show the user the folders, the code line and every note. If it says the session is in a Git worktree, so its code moves too, ask the user whether the code should go along or only the conversation; otherwise just ask them to confirm. On any other error, show it (with the command it suggests) and stop.
  2. Run the same command with `--yes --detach`, plus `--conversation-only` if the user wants only the conversation moved from a worktree, and show the user the result. Stop there; don't switch sessions.
- **Anything else:** the arguments are a dev-session command, e.g. `api`, `api --terminal` or `api --wt web-test`. Go to step 3.
- **No arguments:** go to step 2.

## 2. Ask which session

Run `dev-session list --json`. It prints this machine's sessions as JSON rows with `name`, `agent`, `state` and `cwd`.

Ask the user with your multiple-choice question tool. If you don't have one, show the sessions as a numbered list, ask the question in plain text, and wait for the answer.
- Question: "Which session?"
- One choice per session. The label is the session name; the description is `agent · state · cwd`.
- The user can always type their own answer. Tell them in the question that they can type a dev-session command there, e.g. `db` or `db --terminal`.
- If there are more than 4 sessions, show 3 and make the fourth choice "More sessions…". If the user picks it, ask again with the next 3 sessions, and so on.
- If there are no sessions, skip the question and ask the user for a dev-session command in plain text.

A session they picked is the command `NAME`. Text they typed is the command.

## 3. Start or open the session

Run the command on this machine, detached:

```
dev-session <command> --inherit <agent> --machine local --detach
```

`<agent>` is what you are: `claude` in Claude Code, `grok` in Grok, `pi` in Pi, `codex` in Codex, `agy` in Antigravity. If you are none of these, leave out `--inherit`. With it, a new session runs the same agent as this one, unless the user's options say otherwise (`--claude`, `--grok`, `--pi`, `--codex`, `--agy`, `--terminal`). Never add those options, or `--folder`, yourself: without `--folder` a new session gets the folder named after it (in the project folder, or beside the current session's folder when that is a subfolder named after its session), and `--wt` uses the project of the tab you are in.

Do not add `--detach` or `--machine local` if the command already has them. If the command has `--machine` with another machine's name, don't run it: tell the user that `/dev-session` only works on this machine and that they can run the command in a terminal instead.

On success it prints `Session NAME running`. NAME is the session to switch to. With `--wt WT`, it is WT.

If it fails, show the user the error and stop. If the error says no project folder is set, ask the user for this machine's project folder (a full path), run `dev-session --set-root DIR`, and then run the command again.

## 4. Switch to it

Run `printenv TMUX`.

- **Not empty** (you are running inside tmux): run `tmux switch-client -t "=NAME"`. The user's terminal now shows the session. Tell them in one line, e.g. "Switched to api."
- **Empty** (you are not inside tmux): you cannot switch the user's terminal. Tell them the session is running and that `dev-session NAME` in a terminal opens it.

Switching with `tmux switch-client` is allowed only for this command. Never run `tmux attach`.
