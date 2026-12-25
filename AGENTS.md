# Agent instructions: set up dev-session

You are an AI coding agent (Claude Code, Cursor, …). The user wants `dev-session` set up on this machine and, optionally, their other machines. Do the work yourself and explain it in plain words. The user should not need a terminal.

## Rules

1. **Never attach to tmux.** You have no real terminal. Add `--detach` when you start a session. The one exception: when the user types `/dev-session` or `/ds`, follow that skill, which switches their terminal to the session.
2. **Never stop, kill or restart anything you did not create.** This includes the tmux server and running agents.
3. **The user types passwords, not you.** When a command needs one (`ssh-copy-id`, `sudo`, an agent login), give them that single command. In Claude Code they type `! <command>` in the prompt; in Cursor they run it in the terminal panel.
4. **Ask first** before you edit a shell startup file, create an SSH key, or disable another tool. Never use `sudo` on macOS.
5. **Never guess** hostnames, accounts or conversation IDs. Ask.

## Before you start, ask

Ask these together in one message, so the user answers once:

1. **Project folder on this machine:** the folder that holds their projects, as a full path (e.g. `~/dev`).
2. **Agents:** which they use: Claude Code (`claude`), Grok (`grok`), Pi (`pi`), Codex (`codex`), Antigravity (`agy`), or none.
3. **Other machines:** do they want to start sessions on other machines too? For each one:
   - a short name (e.g. `server`);
   - the SSH address (`user@host`, an alias from `~/.ssh/config`, or the machine's Tailscale name);
   - whether sessions there run as another account (`--run-as USER`);
   - the project folder on that machine.

   If they don't know the address, offer to look: after step 2, run `dev-session machine add` with nothing after it. For you it only prints the machines it finds. Show them the list and ask which to add, and which account to log in with where it says `USER`.

Use these answers in the steps below instead of asking again. If an answer is missing or unclear, ask for it; never fill it in yourself.

## Steps

**1. Get the code.** It needs Git, Python 3.8+ and tmux 3.3+. `setup.sh` installs tmux and Python with Homebrew or apt if they are missing.

```bash
REPO=~/.local/share/tmux-session-manager/repo
git -C "$REPO" pull --ff-only 2>/dev/null || git clone https://github.com/emgould/dev-session.git "$REPO"
```

Keep this folder. Upgrades and new machines are installed from it, so don't use a temp directory.

**2. Install.** Run `bash "$REPO/setup.sh"`. The first time, it only shows what it will change and stops. Show the user that list and tell them their own tmux settings stay in force and `dev-session uninstall` undoes it. After they agree, run `bash "$REPO/setup.sh" --yes`. It should end with `Installed.` If it lists keys that the user's own tmux settings replace, or another prefix than Ctrl+B, tell them. If `command -v dev-session` finds nothing, ask before adding `export PATH="$HOME/.local/bin:$PATH"` to `~/.zshrc` or `~/.bashrc`. Until then, use `~/.local/bin/dev-session`.

**3. Check.** Run `dev-session doctor`.
- `tmux`, `git` and `ssh` must be found.
- Each agent the user named must be found. If one is missing, the user installs it and signs in. Agents they didn't name can be missing.
- If doctor lists other snapshot tools, tell the user and ask what to do with them.

Run `dev-session --set-root DIR` with this machine's project folder. You can't answer the prompt that would otherwise ask them on first use.

Then run a quick test and clean up: `dev-session hello --folder . --detach`, then `dev-session list`, then `dev-session rm hello --yes`.

**4. Add other machines.** Skip this step if the user has none. For each machine they gave you, or chose from the list `dev-session machine add` prints (never add one they didn't choose):

1. Run `ssh -o BatchMode=yes HOST true`. If it fails:
   - If `ls ~/.ssh/id_*.pub` finds no key, ask whether to create one (`ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519`).
   - Hand the user `! ssh-copy-id HOST`.
2. With `--run-as USER`: `ssh -o BatchMode=yes HOST sudo -n -u USER true` must succeed. If it doesn't, suggest logging in as that account directly (`USER@host`).
3. Run `dev-session machine add NAME HOST [--run-as USER]`. A `Pseudo-terminal will not be allocated` warning is harmless. Then run `dev-session --set-root DIR --machine NAME` with that machine's project folder (a full path, or `'~/dev'` in quotes so `~` means the home folder there).
4. Run `dev-session list`. The machine must not show as `unreachable`.

**5. Hand over.** Tell the user:
- **Open a session:** `dev-session NAME --claude` from any terminal. The first session on each machine asks for the folder that holds their projects (e.g. `~/dev`). The session starts in the folder NAME there, made if needed; `--folder PROJECT` picks another. `dev-session NAME --wt WT` opens a second agent in a Git worktree of NAME's project; `dev-session NAME --claude --wt` opens one in a worktree of the project you are in, or of `--folder PROJECT`. With other machines added, a new session asks which machine to start on (arrow keys, Enter), and an existing session opens on the machine that runs it.
- **Shortcuts:** Ctrl+B then `h` lists them; Ctrl+B then `?` opens a cheat sheet of every key. Ctrl+B then `j` opens a session on any machine, or takes a typed command such as `NAME --claude --folder PROJECT`. Ctrl+B then `d` detaches. Ctrl+B then `t` shows a scratch terminal in a popup. With the optional tools (`dev-session tools` lists them and offers to install the missing ones; so does a key whose tool is missing), Ctrl+B then `y` or `b` opens the yazi file manager, `v` a file in Vim and `g` a Markdown file in glow; `f` finds a file in the current project and `F` in their home folder or the folders they list. Ctrl+\ opens, hides and shows a terminal below. Ctrl+Shift+Left and Right move the current session's tab. On a Mac with iTerm2 or Ghostty, Cmd+B can do the same as Ctrl+B; the README's "iTerm2 setup" (iTerm2) and "Keyboard" (Ghostty) sections have the steps.
- **New line in Claude Code:** Ctrl+J. In tmux, Shift+Enter sends the message instead, unless they add the iTerm2 key for it from the README's "iTerm2 setup" section.
- **Paste images and files:** only if they use iTerm2 on a Mac. One key pastes a copied image or Finder files into a session on any machine. They add it in iTerm2's settings; the README's "iTerm2 setup" section has the steps. Don't edit iTerm2's settings for them.
- **From inside an agent:** in Claude Code, Grok, Pi, Codex or Antigravity running in a session, `/ds` picks or starts a session on that machine and switches to it. In Codex it is `$ds`, and Codex asks to run the commands outside its sandbox. `/ds NAME` starts a new one with the same agent; add `--terminal` for a plain terminal, or `--wt` for a worktree of the current project. `/ds sessions` lists every session on every machine; `/ds machine-list` lists the machines.
- **After a reboot:** sessions come back as tabs. Run `dev-session NAME` to restart an agent; it continues its conversation.
- **Updates:** `dev-session upgrade --machine all`.

Ask them to try these and report anything that goes wrong.

## Later requests

| Request | Do |
| --- | --- |
| Start an agent session | `dev-session NAME --claude --folder PROJECT --detach`, then give them `dev-session NAME`. If it says no project folder is set, ask the user which folder holds their projects and run `dev-session --set-root DIR [--machine M]` |
| What's running? | `dev-session list` |
| Close a session | Confirm with the user, then `dev-session stop NAME --yes`. `dev-session NAME` continues it later |
| Reopen the session closed last | `dev-session restore --detach`, then give them `dev-session NAME` with the name it opened. Again for the one before |
| Rename a session | `dev-session rename OLD NEW`. A running agent keeps running; its folder, worktree, branch and conversation keep their names. If NEW is taken, show the error and ask for another name |
| Hand a session to another agent | `dev-session switch-agent AGENT NAME` (`claude`, `grok`, `pi`, `codex` or `agy`). The tab and folder stay; the new agent gets a transcript of the conversation, not its own history. Switching back resumes the first agent's conversation. If NAME is the session you run in, tell the user first that your conversation ends, and run it last |
| Remove a session, or start its name fresh | Confirm with the user, then `dev-session rm NAME --yes`. Its files and conversation history are kept; its folder is removed only if it is empty and dev-session made it |
| Move a session to another machine | Run `dev-session move NAME --to MACHINE </dev/null` (`--to local` for this one). It shows what would be moved and stops. Show the user all of it. A session in the project's main folder moves only its conversation, into the same folder there as it is (its branch there is shown). A session in a worktree takes its Git branch and uncommitted changes along unless you add `--conversation-only`, which continues it in the project's main folder there instead: ask the user which they want. After they confirm, run it again with `--yes --detach` and that choice (`--with-code` or `--conversation-only`). Ignored files such as `.env` never go along. Claude and Pi continue their own conversation; Grok, Codex and Antigravity get a transcript in a new conversation. If it refuses, show the user the reason and the command it suggests |
| Add another machine | `dev-session machine add` lists the machines it can find. Ask which one, the account and a short name, then follow step 4 |
| Uninstall dev-session | Run `dev-session uninstall </dev/null` (add `--machine M` for another machine). It shows what it would do and stops. Show the user, and after they confirm run it again with `--yes`. Add `--purge` only if they also want the session records and settings gone. If it lists other machines that still have dev-session, ask about those and do them first |
| Update everything | `dev-session upgrade --machine all` |
