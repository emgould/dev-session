#!/usr/bin/env bash
set -euo pipefail
if [ $# -gt 0 ]; then echo "setup.sh takes no options"; exit 1; fi
cd "$(dirname "$0")"
src="$PWD"
# SSH commands on macOS skip the shell profile that puts Homebrew on PATH.
if [ "$(uname)" = Darwin ]; then
 for b in /opt/homebrew/bin /usr/local/bin; do
  case ":$PATH:" in *":$b:"*) ;; *) [ -d "$b" ] && PATH="$PATH:$b" ;; esac
 done
 export PATH
fi
if ! command -v tmux >/dev/null || ! command -v python3 >/dev/null; then
 case "$(uname)" in
 Darwin) brew install tmux python ;;
 Linux) if [ "$(id -u)" = 0 ]; then apt-get update && apt-get install -y tmux python3; else sudo apt-get update && sudo apt-get install -y tmux python3; fi ;;
 *) echo "Install tmux and Python 3 first"; exit 1 ;;
 esac
fi
cfg="$HOME/.config/tmux-session-manager"
mkdir -p "$cfg" "$HOME/.local/bin"
printf '%s\n' "$src" > "$cfg/source"
install -m 644 config/tmux.conf "$cfg/tmux.conf"
install -m 644 config/keys.txt "$cfg/keys.txt"
install -m 755 bin/dev-session "$HOME/.local/bin/dev-session"
install -m 755 bin/tmux-find "$HOME/.local/bin/tmux-find"
# /dev-session and /ds for Claude Code and Grok (Grok also reads ~/.claude/skills), and as
# prompt templates for Pi if its folder exists.
# A skill or template of the same name that we did not install is left alone.
pi="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
for f in "$HOME"/.claude/skills/{dev-session,ds}/SKILL.md "$pi"/prompts/{dev-session,ds}.md; do
 case "$f" in
 "$pi"/*) [ -d "$pi" ] || continue; s="$(basename "$f" .md)" ;;
 *) s="$(basename "$(dirname "$f")")" ;;
 esac
 if [ -e "$f" ] && ! grep -qx '# /dev-session' "$f"; then
  echo "Skipped /$s: $f exists and is not ours"; continue
 fi
 mkdir -p "$(dirname "$f")"
 sed "s/^name: dev-session\$/name: $s/" skills/dev-session/SKILL.md > "$f.tmp" && chmod 644 "$f.tmp" && mv "$f.tmp" "$f"
done
touch "$HOME/.tmux.conf"
line="source-file \"$cfg/tmux.conf\""
if ! grep -Fxq "$line" "$HOME/.tmux.conf"; then
 cp "$HOME/.tmux.conf" "$HOME/.tmux.conf.backup.$(date +%s)"
 printf '\n%s\n' "$line" >> "$HOME/.tmux.conf"
fi
touch "$cfg/local.tmux.conf"
override="source-file \"$cfg/local.tmux.conf\""
grep -Fxq "$override" "$HOME/.tmux.conf" || printf '%s\n' "$override" >> "$HOME/.tmux.conf"
if tmux list-sessions >/dev/null 2>&1; then tmux source-file "$HOME/.tmux.conf"; fi
# Restore registered sessions (agents not started) at login/boot.
python3 "$src/platform/restore_hook.py"
echo "Installed. Ensure $HOME/.local/bin is on PATH."
echo 'Ctrl+B then h opens help. Existing sessions were not stopped.'
