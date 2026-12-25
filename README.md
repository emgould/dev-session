# dev-session

**Coding agents and shells that keep running, on every machine you own.**

[![Checks](https://github.com/emgould/dev-session/actions/workflows/check.yml/badge.svg)](https://github.com/emgould/dev-session/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/emgould/dev-session/badge)](https://scorecard.dev/viewer/?uri=github.com/emgould/dev-session)
[![CodeQL](https://github.com/emgould/dev-session/actions/workflows/codeql.yml/badge.svg)](https://github.com/emgould/dev-session/actions/workflows/codeql.yml)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/17567/badge)](https://www.bestpractices.dev/projects/17567)
![Platforms](https://img.shields.io/badge/platforms-macOS%20%7C%20Linux-blue.svg)

`dev-session` is a small command-line tool built on [tmux](https://github.com/tmux/tmux). It gives each piece of work (a Claude Code agent, a Grok agent, a Pi agent, a Codex agent, an Antigravity agent or a plain shell) a named session. That session survives closed laptops, dropped SSH connections and reboots, and works the same on all your machines.

```bash
dev-session api --claude                      # Claude working in ~/dev/api
dev-session api --wt web-test                 # a second Claude in a git worktree of it
dev-session list                              # everything, on every machine
```

---

## Set it up by asking your AI agent

Paste this into Claude Code or Cursor:

> Set up dev-session for me by following https://raw.githubusercontent.com/emgould/dev-session/main/AGENTS.md

The agent installs everything, asks which other machines to add, and only hands you a command when it needs your password. Prefer to do it yourself? See [Install by hand](#install-by-hand).

---

## Why use it

- **Agents keep working when you walk away.** Close the lid, lose Wi‑Fi or quit the terminal. The agent keeps running, and you reconnect to exactly where it is.
- **Reboots don't lose your place.** Your sessions come back as tabs in their folders. Agents restart only when you ask, and they continue the same conversation.
- **One setup on every machine.** Laptop, desktop, home server: the same commands, the same keys, the same look. Add a machine with one command and update them all with another.
- **One list for everything.** `dev-session list` shows every session on every machine and whether it is running.
- **Agents don't trip over each other.** `--wt` gives another agent its own Git worktree and branch of the same project.
- **Nothing to run in the background.** No server, no account, no cloud service. Just tmux, SSH and a single Python script.

## How it works

```
 your laptop                                  other machines (over SSH)
┌───────────────────────────────┐            ┌───────────────────────────────┐
│ dev-session                   │── ssh ───▶ │ dev-session                   │
│                               │            │                               │
│ tmux                          │            │ tmux                          │
│  ├─ api     claude  running   │            │  ├─ etl     claude  running   │
│  ├─ docs    grok    running   │            │  └─ logs    shell   running   │
│  └─ scratch shell   running   │            │                               │
│                               │            │                               │
│ ~/.local/share/dev-session    │            │ ~/.local/share/dev-session    │
│   one record per session      │            │                               │
└───────────────────────────────┘            └───────────────────────────────┘
```

- **tmux** keeps the processes alive. Your terminal is only a window onto them.
- **dev-session** names the sessions, starts agents with a known conversation ID, records each session, and brings it back after a reboot.
- **SSH** connects your machines. Your laptop's copy of this repository is the source that every machine installs from.

## Requirements

| Dependency | Why | How you get it |
| --- | --- | --- |
| **tmux 3.3+** | Keeps sessions alive | Installed by `setup.sh` (Homebrew on macOS, apt on Debian/Ubuntu) |
| **Python 3.8+** | Runs `dev-session` | Installed by `setup.sh` if missing |
| **Git** | Fetches and updates this repo; creates worktrees for `--wt` | Usually preinstalled |
| **OpenSSH** | Reaches your other machines | Preinstalled on macOS and Linux |
| **Claude Code**, **Grok**, **[Pi](https://github.com/earendil-works/pi)**, **[Codex](https://github.com/openai/codex)** 0.156 or newer and/or the **[Antigravity CLI](https://antigravity.google/docs/cli/reference)** (`agy`) *(optional)* | The agents you run | Install and sign in yourself, on each machine where you want them |
| **Homebrew** *(macOS, only if tmux is missing)* | Installs tmux | [brew.sh](https://brew.sh) |

Supported: macOS, and Linux with systemd. Other Linux distributions work if you install tmux and Python yourself.

## Install by hand

```bash
git clone https://github.com/emgould/dev-session.git ~/.local/share/tmux-session-manager/repo
bash ~/.local/share/tmux-session-manager/repo/setup.sh
export PATH="$HOME/.local/bin:$PATH"     # add this line to ~/.zshrc or ~/.bashrc
dev-session doctor
```

Run it as the account that owns your sessions (no `sudo` on macOS). Keep the clone: upgrades and new machines are installed from it.

The first time, `setup.sh` shows what it will change and asks (`--yes` skips the question). It installs the `dev-session` command and the shared tmux configuration, and a login/boot hook that brings your sessions back. It never stops anything that is running, and it is safe to run again.

**Your own tmux settings win.** Setup backs up your `~/.tmux.conf` and puts four lines at the top, which load dev-session's keys and settings. Everything of yours comes after them and stays in force. A config in `~/.config/tmux/` keeps working too. Setup lists the dev-session keys that yours replace, and says so if your prefix is not Ctrl+B. An older install has its lines at the end of the file; `upgrade` moves them to the top if that changes nothing, and otherwise tells you how.

## Uninstall

```bash
dev-session uninstall
```

It lists what it will do and asks first. Then your tmux setup is as it was before:

- Its lines are removed from `~/.tmux.conf`. Everything else in the file stays, also what you changed since.
- The running tmux gets its own keys and settings back and loads your config again. Every session and agent keeps running, as ordinary tmux sessions.
- The commands, the login hook and `/ds` (in Claude Code, Grok, Pi, Codex and Antigravity) are removed. A file of yours that setup replaced, such as your own `~/.local/bin/tmux-find`, is put back.

Your projects, worktrees and conversations are never touched. Session records, your machines and `local.tmux.conf` are kept, so installing again picks them up; `--purge` removes them too. The repository and programs such as tmux stay.

To remove it from another machine, run `dev-session uninstall --machine NAME` first. That also takes it off your list of machines, so `upgrade --machine all` doesn't install it there again. `--yes` skips the question.

## Everyday use

| Command | What it does |
| --- | --- |
| `dev-session` | Pick a session and attach |
| `dev-session NAME` | Start a shell session, attach to it, or bring it back |
| `dev-session NAME --claude` / `--grok` / `--pi` / `--codex` / `--agy` | The same, running Claude Code, Grok, Pi, Codex or Antigravity |
| `dev-session NAME --folder DIR` | Start a new session in DIR: relative to the machine's project folder, or a full path. Without it, DIR is NAME. The folder is made if it doesn't exist |
| `dev-session NAME --wt WT` | New session WT in a Git worktree (branch WT) beside NAME's folder |
| `dev-session NAME --wt` | New session NAME in a Git worktree (branch NAME) of the project you are in. Add `--folder DIR` for another project |
| `dev-session paste` | Run by an iTerm2 key: [paste images and files](#paste-images-and-files-iterm2-on-a-mac) into a session on any machine |
| `dev-session --set-root DIR` | Change the machine's project folder |
| `dev-session list` | Every session on every machine: running, waiting or offline |
| `dev-session stop NAME` | Close a session. It doesn't come back after a reboot and `dev-session list` shows it as `stopped`, at the end; `dev-session NAME` continues it: same agent, folder and conversation |
| `dev-session restore` | Reopen the session you closed last, for example with Ctrl+B `X`. Run it again for the one before. `/ds restore` does the same from an agent |
| `dev-session rm NAME` | Close a session and forget it, so NAME starts fresh. Also removes one you stopped earlier. Its folder is removed only if it is empty and dev-session made it. Your files, worktrees, branches and the agent's own history are kept |
| `dev-session rename OLD NEW` | Give a session a new name, on any machine. A running agent keeps running with its conversation, and the tab keeps its place. Its folder, worktree, branch and conversation keep their names |
| `dev-session switch-agent AGENT [NAME]` | Hand a session (by default the one you are in) to another agent, such as `grok`, in the same tab and folder. The new agent is given a transcript of the conversation: every message, and one line per tool call. Switching back resumes the first agent's own conversation, with a transcript of what was said since |
| `dev-session move NAME --to MACHINE` | Close an agent session and [continue it on another machine](#move-a-session-to-another-machine), or here with `--to local`. From a worktree, its branch and uncommitted changes can go along |
| `dev-session machine add` | Find your other machines and pick one to add |
| `dev-session machine add NAME HOST [--run-as USER]` | Set up and register another machine |
| `dev-session machine list` | Registered machines and whether each is reachable |
| `dev-session upgrade [--machine all]` | Update this machine, and optionally all the others |
| `dev-session doctor` | Check what's installed |
| `dev-session uninstall [--machine NAME] [--purge]` | [Remove dev-session](#uninstall) and put your tmux setup back. Sessions keep running |
| `dev-session tools` | List the [optional tools](#optional-tools) the Ctrl+B keys use, and install the missing ones |

Add `--machine NAME` to run any session command on another machine:

```bash
dev-session etl --claude --folder pipeline --machine homeserver
```

Without `--machine`, `dev-session NAME` finds the session on whichever machine runs it and opens it there. A new session asks where to start it, whatever runs in it: this machine is highlighted, use the arrow keys to pick another and Enter to start (Esc cancels). With `--detach`, or when there is no terminal (scripts, agents), nothing is asked and the session stays on this machine.

Session names use letters, digits, `_` and `-`.

### Keyboard

Press **Ctrl+B**, release it, then press:

| Key | Action |
| --- | --- |
| `h` | Shortcuts menu |
| `?` | Cheat sheet: every dev-session key and the common tmux ones. `q` closes it |
| `j` | Open a session on any machine, or type a command |
| `n` | New session |
| `Shift+X` | Close session |
| `s` | Session picker |
| `l` | Previous session |
| `c` | New window |
| `<` / `>` | Move the current window left or right |
| `\|` | Split side by side, new pane on the left, in the same folder |
| `-` | Split top and bottom, in the same folder |
| `W` | Size this window for the terminal you used last, instead of the largest |
| `d` | Detach. Everything keeps running |
| `t` | Scratch terminal in a popup. Press again to hide it; it keeps running |
| `f` / `F` | [Find a file](#find-files) in this project / in your home folder or the folders you list, and open it ([fd and fzf](#optional-tools)) |
| `y` | Files in a popup ([yazi](#optional-tools)) |
| `b` | Files beside the current pane ([yazi](#optional-tools)). Press again to close them |
| `v` | Type a file name and open it in Vim ([vim](#optional-tools)) |
| `g` | Type a Markdown file name and show it beside the current pane ([glow](#optional-tools)) |
| `r` | Reload your tmux config |

Ctrl+B `?` replaces tmux's own key list; Ctrl+B `:` then `list-keys` still shows it. `t`, `r`, `f`, `g`, `<`, `>` and `-` replace tmux's clock, redraw, find-window, (in newer tmux) window-move, window and pane menus, and delete-buffer keys. Windows and panes are numbered from 1.

**Copy:** drag with the mouse to select text; letting go copies it to the clipboard of the terminal you type in, also over SSH.

**Ctrl+\\** on its own opens a terminal below the current pane. Press it again to hide the terminal (whatever runs in it keeps running) and again to show it. Type `exit` in it to close it.

The footer shows your sessions as tabs, with the current one highlighted; click one to switch. **Ctrl+Shift+Left** and **Ctrl+Shift+Right** move the current tab. New sessions go on the right, and the order is kept after a reboot. If macOS switches desktops instead, use Ctrl+B `h` then `<` or `>`, or turn off *Move left/right a space* in System Settings → Keyboard → Keyboard Shortcuts → Mission Control. The line below shows the folder and Git branch you are in.

If a session is open in several terminals, it is sized for the largest, so opening it on a phone doesn't shrink it on your desktop. The phone shows the part around the cursor.

**Ctrl+B `j`** opens a popup with your sessions on every machine:
- Type to filter the list, choose with the arrow keys, and press Enter to open the session.
- Or type any command without `dev-session` in front, such as `api --claude`, or `web-test --claude --wt` for a worktree of the project in this tab. A mistake stays in the popup so you can correct it. A new session starts on this machine unless you add `--machine M`.
- A session on another machine takes over the terminal instead of opening inside this tmux. Detach from it (Ctrl+B `d`) to come back to the session you left.

**Ctrl+B `n`** takes a name for a new session, with the same options if you want them.

**Cmd+B on a Mac:** terminals don't pass the Command key to tmux, but some can send Ctrl+B when you press Cmd+B:
- **iTerm2:** add a key; see [iTerm2 setup](#iterm2-setup).
- **Ghostty:** add `keybind = cmd+b=text:\x02` to its config.
- **Apple Terminal** can't do this; use Ctrl+B.

Option+B (Alt+B on Linux) works too. On a Mac, first set your terminal's Option key to send Meta/Escape (iTerm2: *Esc+*), or it types `∫`.

### Find files

Ctrl+B `f` finds files and folders by name in the Git project the current pane is in, or else in the pane's folder. Type part of the name; the right side shows the file. Keys in the list:

| Key | Action |
| --- | --- |
| Enter | Open: a file in nvim (or vim), a folder in yazi |
| Ctrl+E | Edit it, then come back to the list |
| Ctrl+R | Search for what you typed as a regular expression. Press it again after changing the text |
| Ctrl+F | Back to normal search |
| Esc | Close |

Ctrl+B `F` searches your home folder (without `~/Library` on a Mac). To search other folders instead, list them in `.tmux.find.conf` in the folder the session started in, or in `~/.local/bin/tmux.find.conf` for every session. One folder a line:

```
# folders to search
~/dev
./src
# names to leave out
!build
!*.log
```

`.git`, `node_modules`, `target`, `dist`, `.next`, `.turbo`, `coverage` and `.DS_Store` are always left out. Ctrl+B `f` also uses the `.tmux.find.conf` of the folder it searches, if there is one.

### Optional tools

A few keys open other programs. Press a key whose program is missing, and a popup shows how to install it on that machine; `i` installs it and then opens it. Nothing is installed unless you press `i`.

`dev-session tools` lists them all and offers to install the missing ones. Add `--machine NAME` for another machine. It uses Homebrew, or else apt (which may ask for your password); where there is no package, it shows the install page.

| Tool | Keys | macOS | Debian/Ubuntu |
| --- | --- | --- | --- |
| [yazi](https://github.com/sxyazi/yazi) (file manager) | Ctrl+B `y`, Ctrl+B `b` | `brew install yazi` | see [yazi's install page](https://yazi-rs.github.io/docs/installation) |
| [glow](https://github.com/charmbracelet/glow) (shows Markdown) | Ctrl+B `g` | `brew install glow` | see [glow's install page](https://github.com/charmbracelet/glow#installation) |
| [fd](https://github.com/sharkdp/fd) and [fzf](https://github.com/junegunn/fzf) (find files) | Ctrl+B `f`, Ctrl+B `F` | `brew install fd fzf` | `sudo apt install fd-find fzf` |
| [bat](https://github.com/sharkdp/bat) (colours in the file preview) and [nvim](https://neovim.io) (opens the file; else vim) | Ctrl+B `f`, Ctrl+B `F` | `brew install bat neovim` | `sudo apt install bat neovim` |
| vim (editor) | Ctrl+B `v` | preinstalled | `sudo apt install vim` |

tmux looks for them on the PATH it was started with. `dev-session` and the login hook add Homebrew and `~/.local/bin`, so a tool installed there is found. A tool you install later is found the next time you press its key.

### iTerm2 setup

Three optional keys for iTerm2 on a Mac. Add them on the Mac you type on; they then work in sessions on every machine.

For each one, open iTerm2 → Settings → Keys → Key Bindings, click **+**, press the key, and choose the action and value:

| Key | Action | Value | What it does |
| --- | --- | --- | --- |
| Cmd+B | *Send Hex Code* | `0x02` | Same as Ctrl+B |
| Shift+Enter | *Send Hex Code* | `0x0a` | New line in Claude Code |
| Cmd+Shift+V | *Run Coprocess* | `~/.local/bin/dev-session paste` | [Paste images and files](#paste-images-and-files-iterm2-on-a-mac) |

**Shift+Enter:** without this key, tmux passes Shift+Enter on as plain Enter, so Claude Code sends your message instead of starting a new line. Ctrl+J starts a new line without any setup. At a shell prompt, Shift+Enter still acts like Enter.

### Paste images and files (iTerm2 on a Mac)

Cmd+V pastes only text, and an agent on another machine can't see your Mac's clipboard. One iTerm2 key fixes both: it copies what is on the clipboard to the machine your session runs on (Mac or Linux) and types its path there.

Add the Cmd+Shift+V key from [iTerm2 setup](#iterm2-setup) (any other free key works too). Then copy an image (Cmd+Ctrl+Shift+4 copies a screenshot), or files or folders in Finder (Cmd+C), press the key in a session, and write your question after the path.

- **Where files go:** `~/.cache/dev-session/pasted` on the session's machine, readable only by that account. Copies older than 7 days are removed the next time you paste there. In a session on this Mac, files aren't copied: you get their own paths.
- **Limits:** 200 MB at a time, and nothing is typed unless everything arrived. Links inside folders stay links.
- **Which machine:** the one your terminal is connected to with `ssh`, also from inside a local tmux. If it can't tell (for example with mosh), it says so and copies nothing. If you used `ssh` again from that machine to a third one, it can't see that, and the files go to the first.
- **Login:** it connects by itself, so the machine needs key login. Machines added with `machine add` have it.
- **Problems** are shown as a notification, and by iTerm2 above the terminal.

In Claude Code on this Mac, Ctrl+V pastes an image without any setup.

### From inside Claude Code, Grok, Pi, Codex or Antigravity

Ctrl+B `j` is the quickest way to switch, and works from any session. You can also ask the agent.

In an agent running in a dev-session tab, type `/dev-session` (or `/ds`):

- **`/ds`** lists this machine's sessions to pick from. The last choice lets you type a command instead, e.g. `db` or `db --terminal`.
- **`/ds api`** opens the session `api`. If there isn't one, it starts one in `~/dev/api`, with the same agent as the session you are in. From a session in a subfolder with its own name, such as `web` in `~/dev/shop/web`, the new one goes beside it: `~/dev/shop/api`. From a session in a Git worktree's own folder, it still goes in `~/dev/api`.
- **`/ds api --terminal`** starts a plain terminal instead. `--claude`, `--grok`, `--pi`, `--codex`, `--agy` and `--folder DIR` work too.
- **`/ds web-test --wt`** starts the new session in a Git worktree of the project you are in.
- **`/ds stop api`** closes a session; **`/ds rm api`** also forgets it.
- **`/ds rename api shop`** renames a session on this machine. Its agent keeps running.
- **`/ds switch-agent grok`** hands the session you are in to Grok (or `claude`, `pi`, `codex` or `agy`), with a transcript of the conversation. That agent's conversation ends and the tab reopens with the other one.
- **`/ds move api --to homeserver`** continues another session on that machine. It can't move the session you type it in.
- **`/ds sessions`** shows every session on every machine.
- **`/ds machine-list`** shows your machines.

The agent starts or opens the session on the machine it runs on and switches your terminal to it. Outside tmux it can't switch, so it tells you to run `dev-session NAME`. `setup.sh` installs both commands in `~/.claude/skills/`, which Grok reads too, and for Pi as prompt templates in `~/.pi/agent/prompts/` if Pi is installed (if you install it later, run `dev-session upgrade`; in a Pi that is open, `/reload`). For Antigravity they are skills in `~/.gemini/antigravity-cli/skills/`, added in the same way (in an `agy` that is open, `/skills reload`). Its terminal sandbox, which its Auto mode turns on, keeps commands away from tmux, so there it asks you to let `dev-session` and `tmux` run outside it. One of the same name that you made yourself is left alone.

**In Codex, type `$ds` instead of `/ds`** (and `$dev-session`): Codex has no slash commands of your own, only skills, which start with `$`. `setup.sh` adds them to `~/.codex/skills/` if Codex is installed (if you install it later, run `dev-session upgrade`). Codex runs commands in a sandbox that can't reach tmux, so it asks you to let `dev-session` and `tmux` run outside it.

In a session Codex runs on its own (`--no-daemon`), not in the background server that Codex windows otherwise share: closing the session then really ends it, and its commands run in your tab. While it is open, other Codex windows can show that conversation but not continue it.

## After a reboot

When you log in, every session you hadn't closed is back in the footer, in its folder:

- **Shells** are ready to use.
- **Agents** wait for you. Their tab says `Claude was stopped by a reboot. To start it again run: dev-session NAME`. Run that and the agent continues its previous conversation in the same tab.

This works because `dev-session` gives Claude, Grok and Pi a conversation ID when it first starts them. Codex chooses the ID itself, so `dev-session` looks up which conversation the session's own Codex process has open and records that, a moment after Codex has started (or after you have signed in). Antigravity takes no ID either, so `dev-session` first lets it make an empty conversation (`agy acp`), which tells its ID, and then opens that one. This needs you to be signed in: run `agy` once in a terminal first. Only the session, its folder and its conversation come back, not scrollback or other running commands.

## Multiple machines

From the machine with the repository:

```bash
dev-session machine add                              # find your machines and pick one
dev-session machine add homeserver me@192.168.1.20   # or give a name and address
```

The first form lists the machines in your `~/.ssh/config`, on your Tailscale network, and on the local network if they announce SSH (Macs with Remote Login do; many Linux servers don't). Pick one, confirm the username and give it a short name. It only asks those three places and never scans the network, so a machine can be missing: choose *Type an address* for it. SSH has to be on there first: on a Mac, System Settings → General → Sharing → Remote Login; on Linux, install and start `openssh-server`. Without a terminal (scripts, agents) it only prints what it found.

Adding a machine does three things:
1. It sets up key-based SSH if needed (you type the machine's password once).
2. It copies this repository to the machine and installs it there. The machine needs no GitHub access.
3. It registers the machine, so `list` and `--machine homeserver` work.

If sessions on a machine belong to another account, add `--run-as USER`. The SSH account then needs passwordless `sudo` for that user. It is usually simpler to connect as that account directly (`root@host`).

Keep every machine current with `dev-session upgrade --machine all`. It pulls this repository, then reinstalls on each machine. Running sessions are left alone.

### Move a session to another machine

```bash
dev-session move api --to homeserver   # continue it there
dev-session move api --to local        # bring it back to this machine
```

Run it from the machine you added the others on. It works in any direction, also between two other machines. It checks both machines, shows what it will do and asks (`--yes` skips the question). Then it closes the session, sends it over SSH and continues it there. Move it when the agent is idle: a reply or command that is still running is cut off.

**What moves depends on the folder the session is in:**

- **The project's main folder** (e.g. `~/dev/shop`, not a worktree): only the conversation. It continues in the folder of the same name on the other machine, as that folder is: whatever its branch, its uncommitted changes, or other sessions working there. Your code stays where it is; push and pull it as you normally would. Before you confirm, `move` shows the branch on each machine, and which other sessions use that folder there.
- **A worktree** (e.g. `~/dev/shop-wt-api`, made with `--wt`): `move` asks which you want.

  ```
  api is in a Git worktree of shop, on branch api. On homeserver, continue it
    1) in shop, as that folder is there: only the conversation moves
    2) in shop-wt-api, with branch api, its commits and uncommitted changes
  Choose 1 or 2:
  ```

  Choose without the question with `--conversation-only` (1) or `--with-code` (2). With `--yes`, or without a terminal (an agent running it), it takes 2 and says so.
- **Not a Git project:** only the conversation. The folder has to exist there.

**With its code,** `move` sends the branch, its commits and your uncommitted changes. Nothing has to be pushed first. It makes the worktree on the other machine, or brings the one that is there up to date. Uncommitted changes are still uncommitted there.

- **Files that Git ignores are not moved:** `.env`, `node_modules`, build output. In a new worktree, set those up again.
- **The project has to be on the other machine once** (`git clone`). After that its worktrees are made for you.
- **Nothing there is overwritten.** It refuses if the folder there has changes to files Git tracks, is on another branch, has commits that yours doesn't, or another session is open in it. Files there that Git doesn't track stay as they are, unless one has the same name as a file that comes along: then it names them and refuses. Each refusal says why and what to run instead.
- **The old folder stays.** You can move the session back to it if you didn't change it in the meantime. What was in it is then kept in Git as `refs/dev-session/before-move/NAME`.
- **The folder** is the same one inside that machine's project folder. Add `--folder DIR` for another.

**The conversation:** Claude's own conversation is copied, so Claude continues it as it was. Grok gets a transcript instead, not its internal state: it continues in a new Grok conversation there, which starts by reading what was said and done so far (as with [switch-agent](#everyday-use)). Grok's own files are only read. Pi's conversation is copied in full too, but Pi ties a conversation to its folder: there it continues a copy made by Pi itself (`pi --fork`), with a new ID. Each move adds one, so after moving back, Pi's own `/resume` also lists the older one. Codex and Antigravity get a transcript, as Grok does.

**If a step fails,** what was done on the other machine is taken back and the session is started again where it was. Its files, branch and conversation are only read, never changed. If the connection is lost and `move` can't find out whether the session was started on the other machine, it doesn't start a second one; it tells you how to check and continue.

- **Plain terminals can't be moved:** they have no conversation.
- **Run it from another terminal or session,** not from the one you are moving.
- **Both machines need the same version:** `dev-session upgrade --machine all`.

A running session is found on whichever machine it is on. For one you stopped on another machine, add `--machine M`.

### Reach your machines from anywhere with Tailscale

An address like `192.168.1.20` only works on your home network; away from it, the machine shows as `unreachable`. With [Tailscale](https://tailscale.com) on every machine, each one gets a name that works wherever you are. `dev-session` needs no setting for this: use the Tailscale name as the host.

```bash
tailscale status                                   # the names of your machines
dev-session machine add homeserver me@homeserver   # or me@homeserver.your-tailnet.ts.net
```

To move a machine you already added over to Tailscale, run `machine add` again with the same name and the new host. Its sessions keep running.

`machine add` lists your Tailscale machines by name. If a name doesn't resolve on this machine (it doesn't use Tailscale's DNS), it lists that machine's Tailscale address instead, which works without it.

SSH works over Tailscale as usual: key login set up by `machine add` (on a Mac, turn on Remote Login), or [Tailscale SSH](https://tailscale.com/kb/1193/tailscale-ssh) on Linux, which needs no keys. With Tailscale SSH, use an `accept` rule, not `check`: `check` asks you to sign in again in a browser from time to time, and `dev-session` connects without a terminal, so it would show the machine as `unreachable` until you do.

## Folders and worktrees

Each machine has a project folder, the folder that holds your projects (for example `~/dev`). The first time you start a session on a machine, `dev-session` asks for it (a full path to an existing folder) and remembers it. Change it any time with `dev-session --set-root DIR [--machine NAME]`. For another machine, give a full path or quote `~`, so it means the home folder there. Without a terminal to ask in (scripts, agents), starting a session before it is set stops with an error that says how to set it.

A new session starts in the folder with its name: `dev-session api` starts in `~/dev/api`. `--folder web` starts it in `~/dev/web` instead (nested paths like `clients/acme` work too), and a full path like `--folder /srv/app` is used as it is. A folder that doesn't exist is made, except with `--wt`, which needs a Git project. Existing sessions keep their folders.

`dev-session api --wt web-test` finds session `api` on whichever machine runs it and, on that machine, creates a Git worktree of `api`'s repository beside it (`~/dev/api-wt-web-test`) on branch `web-test`, from `api`'s current commit, or checks the branch out if it already exists. It then opens a new session `web-test` there, running the same agent; `api` is left as it is. Running it again just opens `web-test`. Nothing is ever pulled, merged or deleted for you.

To start from the project you are in, leave out the worktree name: `dev-session web-test --claude --wt`, typed in a tab or folder of the project. In a worktree, that means the project it was made from. To start from another folder, add it: `dev-session web-test --claude --wt --folder api` creates the same worktree `~/dev/api-wt-web-test` on branch `web-test` and opens Claude there as session `web-test`. Add `--machine M` to do it on another machine.

## Files

The project used to be called tmux-session-manager. The config, install and service names below still use that name, so existing installs keep working.

| Location | Contents |
| --- | --- |
| `~/.local/bin/dev-session` | The command |
| `~/.local/share/dev-session/` | One record per session |
| `~/.config/tmux-session-manager/machines.json` | Your registered machines |
| `~/.config/tmux-session-manager/local.tmux.conf` | Your own tmux tweaks for this machine. Loaded after dev-session's settings and before the rest of your `~/.tmux.conf` |
| `~/.config/tmux-session-manager/installed.json`, `replaced/` | What setup changed, and the files of yours it replaced, for `uninstall` |
| `~/.local/bin/tmux-find` | Ctrl+B `f` and `F`. Your folders for `F` go in `.tmux.find.conf` or `~/.local/bin/tmux.find.conf`, which upgrades leave alone |
| `~/.config/tmux-session-manager/keys.txt` | The Ctrl+B `?` cheat sheet |
| `~/.claude/skills/dev-session/`, `~/.claude/skills/ds/` | The `/dev-session` and `/ds` commands for Claude Code and Grok |
| `~/.pi/agent/prompts/dev-session.md`, `~/.pi/agent/prompts/ds.md` | The same for Pi, if it is installed |
| `~/.codex/skills/dev-session/`, `~/.codex/skills/ds/` | The same for Codex, if it is installed |
| `~/.gemini/antigravity-cli/skills/dev-session/`, `~/.gemini/antigravity-cli/skills/ds/` | The same for Antigravity, if it is installed |

## Troubleshooting

| Problem | Fix |
| --- | --- |
| Option+B types `∫` | Use Ctrl+B, or set Option to Meta/Escape in your terminal |
| `dev-session: command not found` | Add `~/.local/bin` to your PATH |
| A machine shows `unreachable` | Check `ssh HOST` works, then run `machine add` again. If it only works at home, see [Tailscale](#reach-your-machines-from-anywhere-with-tailscale) |
| `Executable not found: claude` | Install Claude Code on that machine and sign in |
| `unrecognized arguments: --pi` (or `--codex`, `--agy`) from another machine | Its `dev-session` is older: `dev-session upgrade --machine all` |
| `It may be waiting for you to sign in` for a Codex session | Open the session and answer what Codex asks. It has no conversation before that |
| Codex says `This conversation is open in another app` | Close it there (the Codex app, another terminal), then press `r` |
| `Antigravity is not signed in on` a machine | Run `agy` in a terminal there and sign in, then start the session again |
| An old Grok session won't come back | `dev-session set-id NAME --id ID`, using the ID or title Grok shows |

Rarely needed: `dev-session adopt NAME [--claude|--grok|--pi|--codex|--agy]` registers a tmux session started outside `dev-session`, and `--detach` starts a session without attaching (for scripts).

## Development

```
bin/dev-session            the CLI (one Python file, standard library only)
config/tmux.conf           keys, menu and footer
config/keys.txt            the Ctrl+B ? cheat sheet (a test checks it lists every key in tmux.conf)
bin/tmux-find              Ctrl+B f and F: find files
platform/restore_hook.py   launchd / systemd hook that restores sessions at login
setup.sh                   installer
tests/                     integration tests (CI on macOS and Linux)
AGENTS.md                  setup instructions for AI agents (CLAUDE.md points to it)
```

```bash
python3 -m unittest discover -s tests -v
```

The tests run against a throwaway home folder and tmux socket, never your real sessions. Agents, `ssh` and the init system are replaced by stubs.

To support another coding agent, add a class for it beside `Claude`, `Grok`, `Pi`, `Codex` and `Agy` in `bin/dev-session` (how to start and resume it, where it saves conversations, and how to read one as turns), put it in `AGENTS`, and add its tests. Its `--NAME` option, `doctor`, `/ds`, `switch-agent` and `move` come from that list. `move` hands it a transcript, as `switch-agent` does, unless its class copies its own conversation files the way `Claude` and `Pi` do (`copies_files`). [CONTRIBUTING.md](CONTRIBUTING.md#adding-an-agent-gemini-) has the steps.

Want to help? See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
