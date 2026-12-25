#!/usr/bin/env bash
# Installs dev-session, or updates it. The first time it shows what it will change and asks; --yes doesn't ask.
# "dev-session uninstall" undoes it.
set -euo pipefail
yes=
for a in "$@"; do
 case "$a" in --yes) yes=1 ;; *) echo "setup.sh: unknown option $a. It takes only --yes"; exit 1 ;; esac
done
cd "$(dirname "$0")"
src="$PWD"
# SSH commands on macOS skip the shell profile that puts Homebrew on PATH.
if [ "$(uname)" = Darwin ]; then
 for b in /opt/homebrew/bin /usr/local/bin; do
  case ":$PATH:" in *":$b:"*) ;; *) [ -d "$b" ] && PATH="$PATH:$b" ;; esac
 done
 export PATH
fi
missing=
command -v tmux >/dev/null || missing="tmux"
command -v python3 >/dev/null || missing="$missing python3"
cfg="$HOME/.config/tmux-session-manager"
if [ -z "$yes" ] && [ ! -e "$cfg/source" ] && [ ! -e "$cfg/tmux.conf" ]; then
 echo "This installs dev-session for $(id -un) on $(uname -n). It will:"
 [ -z "$missing" ] || echo "  - install with $([ "$(uname)" = Darwin ] && echo Homebrew || echo apt):" $missing
 echo "  - add the commands dev-session and tmux-find to ~/.local/bin"
 if [ -s "$HOME/.tmux.conf" ]; then
  echo "  - add 4 lines at the top of ~/.tmux.conf, after backing it up. They load dev-session's keys, status bar"
  echo "    and settings. Your own settings come after them, so yours win"
 else
  echo "  - make ~/.tmux.conf, with 4 lines that load dev-session's keys, status bar and settings"
 fi
 echo "  - load them in the tmux that runs now, if there is one. Nothing in it is stopped"
 echo "  - bring your sessions back when you log in after a reboot"
 echo "  - add the commands /dev-session and /ds to ~/.claude/skills, for Claude Code and Grok"
 pi="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
 [ ! -d "$pi" ] || echo "  - add the same commands to $pi/prompts, for Pi"
 codex="${CODEX_HOME:-$HOME/.codex}"
 [ ! -d "$codex" ] || echo "  - add the same commands to $codex/skills, for Codex, where they are \$dev-session and \$ds"
 [ ! -d "$HOME/.gemini/antigravity-cli" ] || echo "  - add the same commands to ~/.gemini/antigravity-cli/skills, for Antigravity"
 echo "  - keep its settings in ~/.config/tmux-session-manager"
 echo 'A file of yours that is in the way is kept. "dev-session uninstall" undoes all this and puts your files back.'
 if [ ! -t 0 ] || [ ! -t 1 ]; then
  echo "Nothing was installed. To install without being asked: bash $src/setup.sh --yes"; exit 1
 fi
 read -r -p "Install? [y/N] " answer || { echo; answer=; }
 case "$answer" in [yY]|[yY][eE][sS]) ;; *) echo "Nothing was installed."; exit 1 ;; esac
fi
if [ -n "$missing" ]; then
 case "$(uname)" in
 Darwin) brew install tmux python ;;
 Linux) if [ "$(id -u)" = 0 ]; then apt-get update && apt-get install -y tmux python3; else sudo apt-get update && sudo apt-get install -y tmux python3; fi ;;
 *) echo "Install tmux and Python 3 first"; exit 1 ;;
 esac
fi
# Files, ~/.tmux.conf and the running tmux. Not quoted: one word for each program installed above.
python3 "$src/bin/dev-session" _setup "$src" $missing
# Restore registered sessions (agents not started) at login/boot.
python3 "$src/platform/restore_hook.py"
echo "Installed. Ensure $HOME/.local/bin is on PATH."
echo 'Ctrl+B then h opens help. Existing sessions were not stopped. "dev-session uninstall" undoes the install.'
