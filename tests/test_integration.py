"""Integration tests for dev-session.

Every test runs against a throwaway HOME, project folder and tmux socket directory
(TMUX_TMPDIR), never the user's live tmux server. Programs that would reach
the network, the init system or a real agent are stubs on PATH that log their
arguments. The ssh stub runs the "remote" command locally with a separate
HOME and tmux socket, so remote install and dispatch are exercised end to end.

These are behaviour/property tests: they assert state (sessions, records,
files, logged arguments) and wait explicitly on conditions, never on fixed
sleeps.
"""
import contextlib, fcntl, importlib.machinery, importlib.util, json, os, pathlib, pty, re, shlex, shutil, signal, sqlite3, subprocess, sys, tempfile, threading, time, unittest, uuid

ROOT = pathlib.Path(__file__).resolve().parent.parent
BIN = ROOT / 'bin' / 'dev-session'

LOG = '''#!/usr/bin/env bash
{ printf '%s\\n' "$@"; printf '%s\\n' '--END--'; } >> "$STUB_LOG/$(basename "$0").log"
'''
SSH = LOG + r'''
if [ "$1" = -G ]; then                      # settings only: from the test's file for that host
  cat "$STUB_LOG/settings-$2" 2>/dev/null || printf 'user me\nhostname %s\nport 22\n' "$2"; exit
fi
args=("$@"); i=0; host=""
while [ $i -lt ${#args[@]} ]; do
  case "${args[$i]}" in
    -o) i=$((i+2)) ;;
    -t|-T) i=$((i+1)) ;;
    *) host="${args[$i]}"; cmd=("${args[@]:$((i+1))}"); break ;;
  esac
done
# flaky: a connection with a terminal drops, leaving tmux's terminal modes on, until back-online exists
if [ "$host" = flaky ] && [ -t 0 ] && [ ! -e "$STUB_LOG/back-online" ]; then printf '\033[?1049h\033[?1000h\033[?1006h\033[?25l'; exit 255; fi
[ "$host" = unreachable ] && { echo "ssh: connect: no route" >&2; exit 255; }
if [ -n "$SSH_NEEDS_KEY" ] && [ ! -e "$STUB_LOG/key-copied" ]; then echo "Permission denied" >&2; exit 255; fi
unset TMUX TMUX_PANE                        # like the real ssh
HOME="$REMOTE_HOME" TMUX_TMPDIR="$REMOTE_TMUX_TMPDIR" exec sh -c "${cmd[*]}"
'''
# AGENT-fails in the logs folder: the agent exits at once. AGENT-runs: a script it runs first, once, in its pane.
AGENT = r'''me=$(basename "$0")
[ -e "$STUB_LOG/$me-fails" ] && exit 1
[ -e "$STUB_LOG/$me-runs" ] && { mv "$STUB_LOG/$me-runs" "$STUB_LOG/$me-ran"; sh "$STUB_LOG/$me-ran"; }
exec sleep 600
'''
# Like the real pi for the options dev-session uses: which conversation it opens, when it writes the file, and what it
# refuses. It writes a last line when it is closed, if pi-last-words exists, and hides its arguments as pi does (--session).
PI = '#!' + sys.executable + r'''
import glob, json, os, re, signal, subprocess, sys, time, uuid
args, logs, o, said = sys.argv[1:], os.environ['STUB_LOG'], {}, []
with open(logs + '/pi.log', 'a') as f: f.write(''.join(x + '\n' for x in [*args, '--END--']))
if os.path.exists(logs + '/pi-fails') or os.path.exists(os.environ['HOME'] + '/pi-broken'): sys.exit('pi is broken')
i = 0
while i < len(args):
    a = args[i]
    if a == '--': said += args[i + 1:]; break
    if a in ('--name', '--session-id', '--session', '--fork', '--mode'): o[a] = args[i + 1]; i += 1
    elif a in ('--offline', '--no-extensions'): pass
    elif a[0] in '-@': sys.exit('Unknown option: ' + a)
    else: said.append(a)
    i += 1
if any(x[0] == '@' for x in said): sys.exit('File not found')
if '--session-id' in o and '--session' in o: sys.exit('--session-id cannot be combined with --session')
agent = os.environ.get('PI_CODING_AGENT_DIR') or os.environ['HOME'] + '/.pi/agent'
cwd, own = os.getcwd(), os.environ.get('PI_CODING_AGENT_SESSION_DIR')
folder = own or '%s/sessions/--%s--' % (agent, re.sub(r'[/:]', '-', cwd[1:]))
def header(f):
    with open(f) as x: return json.loads(x.readline())
def find(cid, where):
    return next((f for f in glob.glob(glob.escape(where) + '/*.jsonl') if header(f)['id'] == cid and (not own or header(f)['cwd'] == cwd)), None)
def new(cid, parent=None):
    h = dict(type='session', version=3, id=cid, timestamp='2026-01-01T00:00:00.000Z', cwd=cwd)
    if parent: h['parentSession'] = parent
    os.makedirs(folder, exist_ok=True)
    return '%s/%s_%s.jsonl' % (folder, time.strftime('%Y-%m-%dT%H-%M-%S-000Z'), cid), h
def entry(**kw):
    last = None
    for line in open(path):
        try: last = json.loads(line).get('id')
        except ValueError: pass
    if sum(1 for _ in open(path)) == 1: last = None
    with open(path, 'a') as f: f.write(json.dumps(dict(id=uuid.uuid4().hex[:8], parentId=last, **kw)) + '\n')
cid, path = o.get('--session-id') or str(uuid.uuid4()), None
if '--fork' in o:
    if find(cid, folder): sys.exit("Session already exists with id '%s'" % cid)
    if not os.path.exists(o['--fork']): sys.exit('Cannot fork: source session file is empty or invalid')
    lines = open(o['--fork']).read().splitlines(True)
    path, h = new(cid, o['--fork'])
    with open(path, 'w') as f: f.write(json.dumps(h) + '\n' + ''.join(lines[1:]))
elif '--session' in o:
    path = o['--session'] if '/' in o['--session'] else next((f for d in glob.glob(agent + '/sessions/*') for f in [find(o['--session'], d)] if f), None)
    if not path or not os.path.exists(path): sys.exit('No session found matching ' + o['--session'])
    cid, cwd = header(path)['id'], header(path)['cwd']
    if not os.path.isdir(cwd): print('Session folder is gone. Continue, fork or cancel?')
else:
    path = find(cid, folder)
    if not path: print("Warning: No project session found with id '%s'; creating a new session with that id." % cid, file=sys.stderr)
if o.get('--mode') == 'json':
    print(json.dumps(header(path) if path else new(cid)[1])); sys.exit(0)
for text in said:
    if not path:
        path, h = new(cid)
        with open(path, 'x') as f: f.write(json.dumps(h) + '\n')
    entry(type='message', message=dict(role='user', content=[dict(type='text', text=text)]))
def close(*_):
    if path and os.path.exists(logs + '/pi-last-words'):
        time.sleep(0.5); entry(type='message', message=dict(role='assistant', content=[dict(type='text', text='Last words.')]))
    sys.exit(129)
signal.signal(signal.SIGHUP, close)
open(logs + '/pi-ready', 'a').write(cid + '\n')
runs = logs + '/pi-runs'
if os.path.exists(runs): os.rename(runs, logs + '/pi-ran'); subprocess.run(['sh', logs + '/pi-ran'])
while True: signal.pause()
'''
# Like the real codex for what dev-session uses: the options, the lock it holds on its conversation (made when it starts, with
# an ID codex chooses), the file it saves with the first message, and the app server that reads one. In the logs folder:
# codex-login: it waits for a sign-in as long as this exists. codex-below: the program on PATH only starts the real one, as
# npm's does. codex-opens: locks (one ID per line) it opens too, the first time it looks for its own. codex-last-words: it
# writes a last line when it is closed.
CODEX = '#!' + sys.executable + r'''
import fcntl, glob, json, os, random, signal, subprocess, sys, time
args, logs = sys.argv[1:], os.environ['STUB_LOG']
home = os.environ.get('CODEX_HOME') or os.environ['HOME'] + '/.codex'
def there(name): return os.path.exists(logs + '/' + name)
def find(cid): return next(iter(glob.glob(home + '/sessions/*/*/*/rollout-*-%s.jsonl*' % cid) + glob.glob(home + '/archived_sessions/rollout-*-%s.jsonl*' % cid)), None)
if args == ['app-server']:
    ready = 0
    for line in sys.stdin:
        d = json.loads(line); m, q = d['method'], d.get('params', {})
        def answer(**kw): print(json.dumps(dict(id=d['id'], **kw)), flush=True)
        if m == 'initialize': q['clientInfo']['version']; ready = 1; answer(result={}); print(json.dumps(dict(method='some/notification', params={})), flush=True)
        elif m == 'initialized': ready += 1
        elif ready != 2: answer(error=dict(message='Not initialized'))
        elif m != 'thread/turns/list' or not find(q['threadId']) or there('codex-unreadable'): answer(error=dict(message='no'))
        else:
            assert (q['itemsView'], q['sortDirection']) == ('full', 'asc')
            turns = [json.loads(x) for x in open(find(q['threadId']))][1:]; at = int(q.get('cursor') or 0)
            answer(result=dict(data=turns[at:at + 2], nextCursor=str(at + 2) if at + 2 < len(turns) else None))
    sys.exit(0)
if there('codex-below') and not os.environ.get('CODEX_BELOW'):
    p = subprocess.Popen([sys.executable, *sys.argv], env=dict(os.environ, CODEX_BELOW='1'))
    signal.signal(signal.SIGHUP, lambda *_: p.send_signal(signal.SIGHUP)); sys.exit(p.wait())
with open(logs + '/codex.log', 'a') as f: f.write(''.join(x + '\n' for x in [*args, '--END--']))
if there('codex-fails') or os.path.exists(os.environ['HOME'] + '/codex-broken'): sys.exit('codex is broken')
words, said, daemon = [], [], True
while args:
    a = args.pop(0)
    if a == '--': said, args = args, []
    elif a == '--no-daemon': daemon = False
    elif a[0] == '-': sys.exit("error: unexpected argument '%s' found" % a)
    else: words.append(a)
if daemon: sys.exit('the test must not start a background server')
cid = None
if words[:1] == ['resume']:
    cid, said = words[1], words[2:] + said
    if not find(cid): sys.exit('No saved session found with ID ' + cid)
else: said = words + said
while there('codex-login'): time.sleep(0.05)
def new_id():
    h = '%012x7%03x%s%015x' % (int(time.time() * 1000), random.getrandbits(12), random.choice('89ab'), random.getrandbits(60))
    return '-'.join((h[:8], h[8:12], h[12:16], h[16:20], h[20:]))
locks = []
def lock(i):
    os.makedirs(home + '/thread-writer-locks', exist_ok=True)
    locks.append(open('%s/thread-writer-locks/%s.lock' % (home, i), 'w'))
if there('codex-opens'):
    for i in open(logs + '/codex-opens').read().split(): lock(i)
resumed, cid = cid, cid or new_id(); lock(cid); fcntl.flock(locks[-1], fcntl.LOCK_EX | fcntl.LOCK_NB)
def save(*items):
    if not find(cid):
        d = home + '/sessions/2026/01/02'; os.makedirs(d, exist_ok=True)
        with open('%s/rollout-2026-01-02T00-00-00-%s.jsonl' % (d, cid), 'x') as f: f.write(json.dumps(dict(type='session_meta', cwd=os.getcwd())) + '\n')
    with open(find(cid), 'a') as f: f.write(json.dumps(dict(items=items)) + '\n')
if said: save(dict(type='userMessage', id='u', content=[dict(type='text', text=' '.join(said))]))
def close(*_):
    if find(cid) and there('codex-last-words'): time.sleep(0.5); save(dict(type='agentMessage', id='l', text='Last words.'))
    sys.exit(129)
signal.signal(signal.SIGHUP, close)
if not resumed: time.sleep(0.01); lock(new_id())            # a subagent of it
with open(logs + '/codex-ready', 'a') as f: f.write(cid + '\n')
if there('codex-runs'): os.rename(logs + '/codex-runs', logs + '/codex-ran'); subprocess.run(['sh', logs + '/codex-ran'])
while True: signal.pause()
'''

# Like the real agy for what dev-session uses: the options, agy acp, which makes an empty conversation with an ID agy chooses,
# the database it keeps of one, the lock it holds on the one it has open, and the log it writes of what was said. Asked for a conversation it doesn't have, it only warns.
# In the logs folder: agy-signed-out, agy-acp-hangs-up, agy-fails, agy-last-words (it writes a last line when it is closed).
AGY = '#!' + sys.executable + r'''
import fcntl, json, os, signal, sqlite3, sys, time, uuid
args, logs, home = sys.argv[1:], os.environ['STUB_LOG'], os.environ['HOME'] + '/.gemini/antigravity-cli'
def there(name): return os.path.exists(logs + '/' + name)
def db(cid): return '%s/conversations/%s.db' % (home, cid)
def make(cid):
    os.makedirs(home + '/conversations', exist_ok=True)
    with sqlite3.connect(db(cid)) as c: c.execute('create table steps (idx integer)')
if args == ['acp']:
    ready = False
    for line in sys.stdin:
        d = json.loads(line)
        def answer(**kw): print(json.dumps(dict(jsonrpc='2.0', id=d['id'], **kw)), flush=True)
        if there('agy-acp-hangs-up'): break
        if d['method'] == 'initialize': ready = d['params']['protocolVersion'] == 1; answer(result={})
        elif d['method'] != 'session/new' or not ready: answer(error=dict(code=-32601, message='no'))
        elif there('agy-signed-out') or os.path.exists(os.environ['HOME'] + '/agy-signed-out'): answer(error=dict(code=-32000, message='Authentication required'))
        else:
            assert os.path.isabs(d['params']['cwd']) and d['params']['mcpServers'] == []
            print(json.dumps(dict(jsonrpc='2.0', method='session/update', params={})), flush=True)
            new = str(uuid.uuid4()); make(new); answer(result=dict(sessionId=new))
            with open(logs + '/agy-made', 'a') as f: f.write('%s %s\n' % (new, d['params']['cwd']))
    sys.exit(0)
with open(logs + '/agy.log', 'a') as f: f.write(''.join(x + '\n' for x in [*args, '--END--']))
if there('agy-fails') or os.path.exists(os.environ['HOME'] + '/agy-broken'): sys.exit('agy is broken')
cid = said = None
while args:
    a = args.pop(0)
    if a == '--conversation': cid = args.pop(0)
    elif a.startswith('--prompt-interactive='): said = a.split('=', 1)[1]
    else: sys.exit('unknown flag ' + a)
if not cid or not os.path.exists(db(cid)): print('warning: conversation "%s" not found' % cid); cid = str(uuid.uuid4()); make(cid)
os.makedirs(home + '/presence', exist_ok=True); lock = open('%s/presence/%s.lock' % (home, cid), 'w')
try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError: open(logs + '/agy-already-open', 'w').close()
def save(**kw):
    d = '%s/brain/%s/.system_generated/logs' % (home, cid); os.makedirs(d, exist_ok=True)
    with open(d + '/transcript_full.jsonl', 'a+') as f:
        f.seek(0); f.write(json.dumps(dict(step_index=len(f.readlines()), status='DONE', **kw)) + '\n')
if said: save(source='USER_EXPLICIT', type='USER_INPUT', content='<USER_REQUEST>\n%s\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe time.\n</ADDITIONAL_METADATA>' % said)
def close(*_):
    if there('agy-last-words'): time.sleep(0.5); save(source='MODEL', type='PLANNER_RESPONSE', content='Last words.')
    sys.exit(129)
signal.signal(signal.SIGHUP, close)
with open(logs + '/agy-ready', 'a') as f: f.write(cid + '\n')
while True: signal.pause()
'''
STUBS = {
    'claude': LOG + AGENT,                       # agents stay alive like the real thing
    # grok export ID: Markdown from grok-export-ID.md, as the real one prints it
    'grok': LOG + '[ "$1" = export ] && { cat "$STUB_LOG/grok-export-$2.md" 2>/dev/null; exit; }\n' + AGENT,
    'pi': PI,
    'codex': CODEX,
    'agy': AGY,
    'ssh': SSH,
    'sudo': LOG + 'while [ "$1" != -- ]; do shift; done; shift; exec "$@"\n',
    'ssh-keygen': LOG + 'while [ "$1" != -f ]; do shift; done; touch "$2" "$2.pub"\n',
    'ssh-copy-id': LOG + 'touch "$STUB_LOG/key-copied"\n',
    # Never the real ones: these would ask this computer's network. Like the real dns-sd, the stub never exits.
    'tailscale': LOG + 'cat "$STUB_LOG/tailscale.json" 2>/dev/null\n',
    'dns-sd': LOG + 'echo $$ >> "$STUB_LOG/dns-sd.pids"; [ "$1" = -G ] && f="addr-$3" || f=zone\n'
              'cat "$STUB_LOG/$f" 2>/dev/null; exec sleep 600\n',
    'avahi-browse': LOG + 'cat "$STUB_LOG/avahi" 2>/dev/null\n',
    'scutil': LOG + 'echo this-mac\n',
    'systemctl': LOG,
    'launchctl': LOG,
    'crontab': '#!/usr/bin/env bash\nexit 0\n',
}
# Python started by a test: Tailscale names (*.ts.net) are looked up here, never on the network.
# They resolve, unless listed in the file unresolved in the logs folder.
SITECUSTOMIZE = r'''
import os, socket
_real = socket.getaddrinfo
def _getaddrinfo(host, *args, **kw):
    if isinstance(host, str) and host.rstrip('.').endswith('.ts.net'):
        f = os.path.join(os.environ.get('STUB_LOG', ''), 'unresolved')
        if os.path.exists(f) and host.rstrip('.') in open(f).read().split(): raise socket.gaierror(socket.EAI_NONAME, 'not known')
        return _real('127.0.0.1', *args, **kw)
    return _real(host, *args, **kw)
socket.getaddrinfo = _getaddrinfo
'''


def wait_for(cond, timeout=10.0, what='condition'):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = cond()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError('Timed out waiting for ' + what)


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='ds-')).resolve()
        self.addCleanup(self.remove_all)                  # added first, so it runs after every other cleanup
        self.home = self.tmp / 'home'
        self.rhome = self.tmp / 'rhome'
        self.dev = self.tmp / 'dev'
        self.logs = self.tmp / 'logs'
        stubs = self.tmp / 'stubs'
        self.sock, self.rsock = self.tmp / 's', self.tmp / 'r'
        self.socks = [self.sock, self.rsock]              # folders of the tmux servers to stop at the end
        for d in (self.home, self.rhome, self.dev, self.logs, stubs, self.sock, self.rsock):
            d.mkdir()
        for name, body in STUBS.items():
            p = stubs / name
            p.write_text(body)
            p.chmod(0o755)
        (self.tmp / 'py').mkdir(); (self.tmp / 'py/sitecustomize.py').write_text(SITECUSTOMIZE)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(('TMUX', 'DEV_SESSION', 'SSH_', 'GIT_', 'GROK_', 'PI_', 'CODEX_'))}
        env.update(HOME=str(self.home), TMUX_TMPDIR=str(self.sock),
                   REMOTE_HOME=str(self.rhome), REMOTE_TMUX_TMPDIR=str(self.rsock),
                   STUB_LOG=str(self.logs), PATH=str(stubs) + os.pathsep + env.get('PATH', ''), PYTHONPATH=str(self.tmp / 'py'),
                   SHELL='/bin/sh', GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.invalid',
                   GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.invalid', GIT_CONFIG_NOSYSTEM='1')
        self.env = env
        self.data = self.home / '.local/share/dev-session'
        (self.rhome / 'dev').mkdir()
        for home, root in ((self.home, self.dev), (self.rhome, self.rhome / 'dev')):   # project folders
            cfg = home / '.config/tmux-session-manager'; cfg.mkdir(parents=True)
            (cfg / 'dev_root').write_text(str(root) + '\n')

    def remove_all(self):
        for sock in getattr(self, 'socks', ()): self.stop_server(sock)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stop_server(self, sock):
        """Stop the tmux server in folder sock. Always by its socket: if the folder in TMUX_TMPDIR
        doesn't exist, tmux uses /tmp instead, and kill-server stops the user's own server."""
        subprocess.run(['tmux', '-S', str(sock / ('tmux-%d' % os.getuid()) / 'default'), 'kill-server'], capture_output=True)

    # helpers
    def ds(self, *args, ok=True, exe=None, env=None, cwd=None):
        r = subprocess.run([sys.executable, str(exe or BIN), *args], env=env or self.env,
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, cwd=cwd or self.home)
        if ok and r.returncode:
            self.fail('dev-session %s failed (%d):\n%s%s' % (' '.join(args), r.returncode, r.stdout, r.stderr))
        return r

    def sh(self, *args, cwd=None):
        return subprocess.run(args, env=self.env, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def tmux(self, *args, sock=None):
        return subprocess.run(['tmux', *args], env=dict(self.env, TMUX_TMPDIR=str(sock or self.sock)),
                              capture_output=True, text=True, cwd=self.home)

    def sessions(self, sock=None):
        r = self.tmux('list-sessions', '-F', '#{session_name}', sock=sock)
        return set(r.stdout.split()) if r.returncode == 0 else set()

    def record(self, name):
        return json.loads((self.data / (name + '.json')).read_text())

    def log(self, name):
        p = self.logs / (name + '.log')
        calls, cur = [], []
        for line in (p.read_text().splitlines() if p.exists() else []):
            if line == '--END--':
                calls.append(cur); cur = []
            else:
                cur.append(line)
        return calls

    def wait_log(self, name, count):
        return wait_for(lambda: len(self.log(name)) >= count and self.log(name), what='%s call %d' % (name, count))

    def transcript(self, cid):
        d = self.home / '.claude/projects/p'
        d.mkdir(parents=True, exist_ok=True)
        (d / (cid + '.jsonl')).write_text('{}\n')

    def kill_server(self):
        self.stop_server(self.sock)
        wait_for(lambda: not self.sessions(), what='server exit')

    def root(self, home):
        return pathlib.Path((home / '.config/tmux-session-manager/dev_root').read_text().strip())

    def repo(self, name, base=None):
        path = (base or self.dev) / name
        self.sh('git', 'init', '-q', str(path))
        (path / 'README').write_text('x\n')
        self.sh('git', 'add', '.', cwd=path)
        self.sh('git', 'commit', '-qm', 'init', cwd=path)
        return path

    def checkout(self):
        """Bare origin + checkout of this repository's committed HEAD."""
        origin = self.tmp / 'origin.git'
        self.sh('git', 'clone', '-q', '--bare', str(ROOT), str(origin))
        head = self.sh('git', '-C', str(ROOT), 'rev-parse', 'HEAD')   # CI checkouts are detached
        self.sh('git', '--git-dir', str(origin), 'branch', '-f', 'test-main', head)
        self.sh('git', '--git-dir', str(origin), 'symbolic-ref', 'HEAD', 'refs/heads/test-main')
        work = self.tmp / 'checkout'
        self.sh('git', 'clone', '-q', str(origin), str(work))
        return origin, work

    def install(self):
        origin, work = self.checkout()
        self.sh('bash', str(work / 'setup.sh'), '--yes')
        return origin, work, self.home / '.local/bin/dev-session'

    def push_change(self, origin, text):
        other = self.tmp / ('other-' + uuid.uuid4().hex[:6])
        self.sh('git', 'clone', '-q', str(origin), str(other))
        (other / 'CHANGE').write_text(text)
        self.sh('git', 'add', '.', cwd=other)
        self.sh('git', 'commit', '-qm', 'change', cwd=other)
        self.sh('git', 'push', '-q', cwd=other)


    def attach_in_tmux(self, session):
        '''Attach to session from a pane of a second tmux server. Returns (screen, press).'''
        outer = ['tmux', '-S', str(self.sock / 'outer')]
        env = {k: v for k, v in self.env.items() if k != 'TMUX'}
        def run(*args):
            return subprocess.run([*outer, *args], env=dict(env, TMUX_TMPDIR=str(self.sock)), capture_output=True, text=True)
        self.outer = run
        self.addCleanup(run, 'kill-server')
        r = run('-f', '/dev/null', 'new-session', '-d', '-s', 'o', '-x', '200', '-y', '30',
                'env -u TMUX TMUX_TMPDIR=%s tmux attach -t %s' % (self.sock, session))
        self.assertEqual(r.returncode, 0, r.stderr)
        wait_for(lambda: self.tmux('list-clients').stdout.strip(), what='client')
        return (lambda: run('capture-pane', '-e', '-p', '-t', 'o').stdout), (lambda *keys: run('send-keys', '-t', 'o', *keys))


class Sessions(Env):
    def test_shell_session_created_and_registered(self):
        self.ds('alpha', '--detach')
        self.assertIn('alpha', self.sessions())
        v = self.record('alpha')
        self.assertEqual((v['agent'], v['enabled']), ('shell', True))

    def test_invalid_name_rejected(self):
        r = self.ds('bad.name', '--detach', ok=False)
        self.assertIn('Invalid name', r.stderr)
        self.assertEqual(self.sessions(), set())

    def test_existing_session_is_not_duplicated(self):
        self.ds('alpha', '--detach')
        self.ds('alpha', '--detach')
        self.assertEqual(len(self.tmux('list-windows', '-t', '=alpha').stdout.splitlines()), 1)

    def test_claude_launch_records_session_id(self):
        self.ds('agent', '--claude', '--detach')
        cid = self.record('agent')['conversation_id']
        uuid.UUID(cid)
        self.assertEqual(self.wait_log('claude', 1)[0], ['--name', 'agent', '--session-id', cid])

    def test_stopped_session_comes_back_with_same_conversation(self):
        self.ds('agent', '--claude', '--detach')
        cid = self.record('agent')['conversation_id']
        self.wait_log('claude', 1)                       # stop must not race the launch
        self.transcript(cid)                             # the conversation was used
        self.ds('stop', 'agent', '--yes')
        self.assertNotIn('agent', self.sessions())
        self.assertFalse(self.record('agent')['enabled'])
        self.ds('agent', '--detach')
        self.assertIn('agent', self.sessions())
        self.assertTrue(self.record('agent')['enabled'])
        self.assertEqual(self.wait_log('claude', 2)[-1], ['--resume', cid])

    def test_unused_claude_conversation_restarts_under_same_id(self):
        self.ds('agent', '--claude', '--detach')
        cid = self.record('agent')['conversation_id']
        self.wait_log('claude', 1)
        self.kill_server()
        self.ds('agent', '--detach')
        self.assertEqual(self.wait_log('claude', 2)[-1], ['--name', 'agent', '--session-id', cid])

    def test_agent_mismatch_refused(self):
        self.ds('agent', '--claude', '--detach')
        r = self.ds('agent', '--grok', '--detach', ok=False)
        self.assertIn('is a claude session', r.stderr)

    def test_grok_launch_records_session_id_and_resumes(self):
        self.ds('g', '--grok', '--detach')
        cid = self.record('g')['conversation_id']
        uuid.UUID(cid)
        self.assertEqual(self.wait_log('grok', 1)[0], ['--session-id', cid])
        self.ds('stop', 'g', '--yes')
        self.ds('g', '--detach')                              # never used: fresh, same ID
        self.assertEqual(self.wait_log('grok', 2)[-1], ['--session-id', cid])
        (self.home / '.grok/sessions/p' / cid).mkdir(parents=True)   # Grok saved the conversation
        self.ds('stop', 'g', '--yes')
        self.ds('g', '--detach')
        self.assertEqual(self.wait_log('grok', 3)[-1], ['--resume', cid])

    def grok_restart(self, save):
        """Start a Grok session, let `save` store its conversation, restart it: the arguments Grok got."""
        self.ds('g', '--grok', '--detach')
        cid = self.record('g')['conversation_id']
        self.wait_log('grok', 1)
        save(cid)
        self.ds('stop', 'g', '--yes')
        self.ds('g', '--detach')
        return cid, self.wait_log('grok', 2)[-1]

    def test_grok_2_conversation_resumes(self):
        # Grok 2 saves a conversation in agent-host/sessions/ID; starting it again as new is refused.
        cid, argv = self.grok_restart(lambda c: (self.home / '.grok/agent-host/sessions' / c).mkdir(parents=True))
        self.assertEqual(argv, ['--resume', cid])

    def test_older_grok_conversation_resumes(self):
        cid, argv = self.grok_restart(lambda c: (self.home / '.grok/sessions/%2Fsome%2Ffolder' / c).mkdir(parents=True))
        self.assertEqual(argv, ['--resume', cid])

    def test_grok_conversation_in_grok_home_resumes(self):
        gh = self.tmp / 'grok-home'
        self.env['GROK_HOME'] = str(gh)
        cid, argv = self.grok_restart(lambda c: (gh / 'agent-host/sessions' / c).mkdir(parents=True))
        self.assertEqual(argv, ['--resume', cid])

    def test_unsaved_grok_conversation_starts_fresh(self):
        # Other conversations, and a file (not a folder) with the ID, don't count.
        def save(c):
            (self.home / '.grok/agent-host/sessions/other-id').mkdir(parents=True)
            (self.home / '.grok/agent-host/sessions' / (c + '.lock')).touch()
        cid, argv = self.grok_restart(save)
        self.assertEqual(argv, ['--session-id', cid])

    def test_adopted_agent_without_id_needs_set_id(self):
        self.tmux('new-session', '-d', '-s', 'old')
        self.ds('adopt', 'old', '--grok')
        self.ds('stop', 'old', '--yes')
        self.assertIn('set-id', self.ds('old', '--detach', ok=False).stderr)
        self.ds('set-id', 'old', '--id', 'native-123')
        self.ds('old', '--detach')
        self.assertEqual(self.wait_log('grok', 1)[-1], ['--resume', 'native-123'])

    def test_adopt_registers_existing_session(self):
        work = self.tmp / 'work'; work.mkdir()
        self.tmux('new-session', '-d', '-s', 'legacy', '-c', str(work))
        self.ds('adopt', 'legacy', '--claude', '--id', 'abc')
        v = self.record('legacy')
        self.assertEqual((v['agent'], v['conversation_id'], v['cwd'], v['enabled']), ('claude', 'abc', str(work), True))
        self.assertIn('Already registered', self.ds('adopt', 'legacy', ok=False).stderr)


class Remove(Env):
    def order(self): return (self.data / 'tab_order').read_text().split()

    def test_rm_running_session_starts_fresh_and_keeps_files(self):
        self.ds('agent', '--claude', '--detach'); self.ds('other', '--detach')
        cid = self.record('agent')['conversation_id']; self.wait_log('claude', 1); self.transcript(cid)
        work = self.dev / 'agent'; (work / 'file').touch()
        out = self.ds('rm', 'agent', '--yes').stdout
        self.assertIn('Removed session agent and closed it', out); self.assertIn(str(work), out)
        self.assertEqual(self.sessions(), {'other'}); self.assertEqual(self.order(), ['other'])
        self.assertFalse((self.data / 'agent.json').exists())
        self.assertTrue((work / 'file').exists())
        self.assertTrue((self.home / '.claude/projects/p' / (cid + '.jsonl')).exists())
        self.ds('agent', '--grok', '--folder', 'elsewhere', '--detach')       # nothing of the old one is left
        v = self.record('agent'); self.assertEqual((v['agent'], v['cwd']), ('grok', str(self.dev / 'elsewhere')))
        self.assertNotEqual(v['conversation_id'], cid); self.assertEqual(self.order(), ['other', 'agent'])

    def test_rm_stopped_offline_and_unregistered(self):
        self.ds('stopped', '--detach'); self.ds('stop', 'stopped', '--yes')
        self.ds('offline', '--detach'); self.kill_server()
        self.tmux('new-session', '-d', '-s', 'plain'); self.tmux('new-session', '-d', '-s', 'plain2')
        for name in ('stopped', 'offline', 'plain'):
            self.assertIn('Removed session %s' % name, self.ds('rm', name, '--yes').stdout)
        self.assertEqual(self.sessions(), {'plain2'}); self.assertEqual(list(self.data.glob('*.json')), [])
        self.assertEqual(self.order(), ['plain2'])

    def test_rm_keeps_worktree_and_branch(self):
        api = self.repo('api'); self.ds('web', '--wt', '--folder', 'api', '--detach'); self.ds('rm', 'web', '--yes')
        self.assertTrue((self.dev / 'api-wt-web/README').exists())
        self.assertIn('web', self.sh('git', 'branch', '--format=%(refname:short)', cwd=api).split())

    def test_rm_removes_the_empty_folder_it_made(self):
        self.ds('web', '--folder', 'shop/web', '--detach'); work = self.dev / 'shop/web'
        out = self.ds('rm', 'web', '--yes').stdout
        self.assertIn('Removed session web and closed it', out); self.assertIn('removed its empty folder %s' % work, out)
        self.assertFalse(work.exists()); self.assertTrue((self.dev / 'shop').is_dir())   # never a parent
        self.ds('web', '--detach'); self.ds('stop', 'web', '--yes')
        self.assertTrue((self.dev / 'web').is_dir())                                     # stop keeps it
        self.ds('web', '--detach'); self.ds('stop', 'web', '--yes'); self.ds('rm', 'web', '--yes')
        self.assertFalse((self.dev / 'web').exists())                                    # remembered after a stop

    def test_rm_keeps_folders_with_files_or_made_by_others(self):
        self.ds('full', '--detach'); (self.dev / 'full/.hidden').touch()
        self.assertIn('%s is untouched: it has files in it' % (self.dev / 'full'), self.ds('rm', 'full', '--yes').stdout)
        self.assertTrue((self.dev / 'full/.hidden').exists())
        (self.dev / 'mine').mkdir(); self.ds('mine', '--detach')
        self.assertIn('%s is untouched.' % (self.dev / 'mine'), self.ds('rm', 'mine', '--yes').stdout)
        self.assertTrue((self.dev / 'mine').is_dir())
        self.ds('older', '--detach'); v = self.record('older'); del v['made_folder']     # a record from before the mark
        (self.data / 'older.json').write_text(json.dumps(v)); self.ds('rm', 'older', '--yes')
        self.assertTrue((self.dev / 'older').is_dir())

    def test_rm_keeps_a_folder_in_use(self):
        self.ds('one', '--detach'); self.ds('two', '--folder', 'one', '--detach'); self.ds('stop', 'two', '--yes')
        self.assertIn('session two uses it too', self.ds('rm', 'one', '--yes').stdout)
        self.assertTrue((self.dev / 'one').is_dir())
        self.ds('base', '--detach'); self.ds('--set-root', str(self.dev / 'base'))       # now the project folder
        self.assertIn('it holds your projects', self.ds('rm', 'base', '--yes').stdout)
        self.assertTrue((self.dev / 'base').is_dir())

    @unittest.skipIf(os.geteuid() == 0, 'root can remove any folder')
    def test_rm_succeeds_when_the_folder_cannot_be_removed(self):
        self.ds('web', '--folder', 'shop/web', '--detach'); shop = self.dev / 'shop'; shop.chmod(0o555)
        try: out = self.ds('rm', 'web', '--yes').stdout
        finally: shop.chmod(0o755)
        self.assertIn('could not be removed', out); self.assertTrue((shop / 'web').is_dir())
        self.assertEqual(self.sessions(), set()); self.assertFalse((self.data / 'web.json').exists())

    def test_rm_from_inside_the_session(self):
        self.ds('other', '--detach'); self.ds('web', '--terminal', '--detach')
        self.tmux('send-keys', '-t', '=web:', shlex.join([sys.executable, str(BIN), 'rm', 'web', '--yes']), 'Enter')
        wait_for(lambda: not (self.dev / 'web').exists(), what='the folder to be removed')
        self.assertEqual(self.sessions(), {'other'}); self.assertFalse((self.data / 'web.json').exists())
        self.assertEqual(self.order(), ['other'])

    def test_rm_asks_first(self):
        self.ds('api', '--detach')
        def answer(text):
            return subprocess.run([sys.executable, str(BIN), 'rm', 'api'], env=self.env, cwd=self.home, input=text, capture_output=True, text=True)
        self.assertIn('It is running and will be closed', answer('n\n').stdout)
        r = answer(''); self.assertNotEqual(r.returncode, 0); self.assertIn('add --yes', r.stderr)
        self.assertEqual(self.sessions(), {'api'}); self.assertTrue((self.data / 'api.json').exists())
        self.assertEqual(answer('y\n').returncode, 0)
        self.assertEqual(self.sessions(), set()); self.assertFalse((self.data / 'api.json').exists())

    def test_rm_mistakes(self):
        self.ds('worker', '--detach'); self.ds('stop', 'worker', '--yes')
        self.assertIn('Did you mean worker?', self.ds('rm', 'wroker', '--yes', ok=False).stderr)
        self.assertIn('rm needs one session name', self.ds('rm', ok=False).stderr)
        self.assertIn('Invalid name', self.ds('rm', '../worker', '--yes', ok=False).stderr)
        self.assertIn('Did you mean: dev-session rm worker?', self.ds('remove', 'worker', ok=False).stderr)
        self.assertTrue((self.data / 'worker.json').exists())


class Listing(Env):
    def test_list_shows_registered_and_unmanaged(self):
        self.ds('one', '--detach')
        self.ds('two', '--claude', '--detach')
        self.wait_log('claude', 1)
        self.tmux('new-session', '-d', '-s', 'raw')
        self.ds('three', '--detach')
        self.ds('stop', 'three', '--yes')
        rows = {r['name']: r for r in json.loads(self.ds('list', '--json').stdout)}
        self.assertEqual(set(rows), {'one', 'two', 'raw'})   # /ds and the popups list only open sessions
        self.assertEqual((rows['two']['agent'], rows['two']['state']), ('claude', 'running'))
        self.assertEqual(rows['raw']['agent'], '-')
        rows = {r['name']: r['state'] for r in json.loads(self.ds('list', '--json', '--stopped').stdout)}
        self.assertEqual(rows['three'], 'stopped'); self.assertEqual(set(rows), {'one', 'two', 'raw', 'three'})
        table = self.ds('list').stdout.splitlines()
        self.assertEqual(table[0].split(), ['MACHINE', 'NAME', 'AGENT', 'STATE', 'CWD'])
        self.assertEqual(table[4].split()[1:4], ['three', 'shell', 'stopped']); self.assertIn('dev-session NAME', table[5])

    def test_only_stopped_sessions(self):
        self.ds('one', '--detach'); self.ds('stop', 'one', '--yes')
        out = self.ds('list').stdout
        self.assertRegex(out, r'local\s+one\s+shell\s+stopped'); self.assertNotIn('No sessions', out)
        self.ds('rm', 'one', '--yes'); self.assertIn('No sessions', self.ds('list').stdout)

    def test_stopped_name_reused_by_a_plain_tmux_session(self):
        self.ds('one', '--detach'); self.ds('stop', 'one', '--yes')
        self.tmux('new-session', '-d', '-s', 'one')
        self.assertEqual([(r['name'], r['state']) for r in json.loads(self.ds('list', '--json', '--stopped').stdout)], [('one', 'running')])

    def test_offline_state(self):
        self.ds('one', '--detach')
        self.kill_server()
        rows = json.loads(self.ds('list', '--json').stdout)
        self.assertEqual([(r['name'], r['state']) for r in rows], [('one', 'offline')])

    def test_empty(self):
        self.assertIn('No sessions', self.ds('list').stdout)

    def test_help_hides_plumbing(self):
        out = self.ds('--help').stdout
        for word in ('machine add', 'upgrade', 'move NAME --to M', '--claude', '--folder', '--wt', '--set-root', 'dev-session restore '):
            self.assertIn(word, out)
        for word in ('--detach', '--cwd', '--json', 'adopt', 'set-id', '_move', '--project', '--main'):
            self.assertNotIn(word, out)


class Folders(Env):
    def test_folder_defaults_to_the_name_and_is_made(self):
        r = self.ds('s', '--detach')
        self.assertEqual(self.record('s')['cwd'], str(self.dev / 's')); self.assertTrue((self.dev / 's').is_dir())
        self.assertIn('Made the folder', r.stderr)
        (self.dev / 'old').mkdir(); (self.dev / 'old/file').touch()
        self.assertNotIn('Made', self.ds('old', '--claude', '--detach').stderr)       # an existing one is used as it is
        self.assertEqual(self.record('old')['cwd'], str(self.dev / 'old')); self.assertTrue((self.dev / 'old/file').exists())

    def test_folder_relative_nested_and_absolute(self):
        (self.dev / 'clients/acme').mkdir(parents=True)
        elsewhere = self.tmp / 'elsewhere'; elsewhere.mkdir()
        self.ds('a', '--folder', 'clients/acme', '--detach')
        self.ds('b', '--folder', str(elsewhere), '--detach')
        self.assertEqual(self.record('a')['cwd'], str(self.dev / 'clients/acme'))
        self.assertEqual(self.record('b')['cwd'], str(elsewhere))

    def test_missing_folder_is_made(self):
        for name, folder, path in (('c', 'new/nested', self.dev / 'new/nested'), ('d', str(self.tmp / 'full'), self.tmp / 'full')):
            self.ds(name, '--folder', folder, '--detach')
            self.assertEqual(self.record(name)['cwd'], str(path)); self.assertTrue(path.is_dir())

    def without_grok(self):
        """Take the grok stub away. Returns its place, where it is now, and an environment without any other grok."""
        stub, away = self.tmp / 'stubs/grok', self.tmp / 'grok-away'
        stub.rename(away)
        path = [d for d in self.env['PATH'].split(os.pathsep) if not os.path.exists(os.path.join(d, 'grok'))]
        return stub, away, dict(self.env, PATH=os.pathsep.join(path))

    def test_missing_agent_leaves_nothing_behind(self):
        api = self.repo('api')
        self.ds('api', '--detach')
        stub, away, env = self.without_grok()
        def state():
            return (sorted(p.name for p in self.dev.iterdir()), sorted(p.name for p in self.data.glob('*.json')),
                    (self.data / 'tab_order').read_text(), self.sessions(),
                    self.sh('git', 'branch', '--list', cwd=api), self.sh('git', 'worktree', 'list', cwd=api))
        before = state()
        commands = (('plain', '--grok'), ('nested', '--grok', '--folder', 'new/deep'), ('inherited', '--inherit', 'grok'),
                    ('feature', '--grok', '--folder', 'api', '--wt'), ('api', '--grok', '--wt', 'second'))
        for c in commands:
            with self.subTest(c):
                r = self.ds(*c, '--machine', 'local', '--detach', ok=False, env=env)
                self.assertNotEqual(r.returncode, 0); self.assertIn('Executable not found: grok', r.stderr)
                self.assertNotIn('Made the folder', r.stderr); self.assertEqual(state(), before)
        self.ds('shell', '--terminal', '--machine', 'local', '--detach', env=env)       # needs no agent
        away.rename(stub)
        for c, name, folder in zip(commands, ('plain', 'nested', 'inherited', 'feature', 'second'),
                                   ('plain', 'new/deep', 'inherited', 'api-wt-feature', 'api-wt-second')):
            with self.subTest(c, installed=True):
                self.ds(*c, '--machine', 'local', '--detach')
                v = self.record(name); self.assertEqual((v['agent'], v['cwd']), ('grok', str(self.dev / folder)))
                self.assertTrue((self.dev / folder).is_dir())

    def test_worktree_with_the_source_sessions_agent_missing(self):
        # --wt takes the agent from the session, not from the options
        api = self.repo('api')
        self.ds('api', '--grok', '--detach')
        self.wait_log('grok', 1)                     # running before its program is moved away
        stub, away, env = self.without_grok()
        r = self.ds('api', '--wt', 'second', '--detach', ok=False, env=env)
        self.assertIn('Executable not found: grok', r.stderr)
        self.assertFalse((self.dev / 'api-wt-second').exists()); self.assertEqual(self.sh('git', 'branch', '--list', 'second', cwd=api), '')
        self.assertFalse((self.data / 'second.json').exists())
        self.assertEqual(self.sessions(), {'api'})                                      # the running one is left alone
        away.rename(stub)
        self.ds('api', '--wt', 'second', '--detach')
        self.assertEqual(self.record('second')['agent'], 'grok')

    def test_folder_that_cannot_be_made(self):
        (self.dev / 'file').touch()
        self.assertIn('Could not make the folder', self.ds('file', '--detach', ok=False).stderr)
        self.assertEqual(self.sessions(), set())

    def test_no_project_folder_without_terminal_is_an_error(self):
        (self.home / '.config/tmux-session-manager/dev_root').unlink()
        r = self.ds('d', '--detach', ok=False)
        self.assertIn('No project folder set', r.stderr)
        self.assertIn('--set-root', r.stderr)
        self.assertEqual(self.sessions(), set())

    def test_set_root_changes_the_default(self):
        code = self.tmp / 'code'; code.mkdir()
        self.assertIn(str(code), self.ds('--set-root', str(code)).stdout)
        self.ds('e', '--detach')
        self.assertEqual(self.record('e')['cwd'], str(code / 'e'))

    def test_set_root_rejects_missing_folder(self):
        r = self.ds('--set-root', str(self.tmp / 'nope'), ok=False)
        self.assertIn('Not a folder', r.stderr)
        self.assertEqual(self.root(self.home), self.dev)


class Worktrees(Env):
    def test_wt_creates_worktree_session_beside_source(self):
        self.repo('api')
        self.ds('api', '--folder', 'api', '--claude', '--detach')
        self.ds('api', '--wt', 'web-test', '--detach')
        wt = self.dev / 'api-wt-web-test'
        self.assertEqual(self.sh('git', '-C', str(wt), 'branch', '--show-current'), 'web-test')
        v = self.record('web-test')
        self.assertEqual((v['agent'], v['cwd']), ('claude', str(wt)))
        self.assertEqual(self.record('api')['cwd'], str(self.dev / 'api'))   # source untouched
        self.assertEqual(self.sessions(), {'api', 'web-test'})

    def test_wt_checks_out_existing_branch(self):
        repo = self.repo('api')
        self.sh('git', '-C', str(repo), 'branch', 'web-test')
        self.ds('api', '--folder', 'api', '--detach')
        self.ds('api', '--wt', 'web-test', '--detach')
        self.assertEqual(self.sh('git', '-C', str(self.dev / 'api-wt-web-test'), 'branch', '--show-current'), 'web-test')

    def test_wt_again_just_opens_it(self):
        self.repo('api')
        self.ds('api', '--folder', 'api', '--detach')
        self.ds('api', '--wt', 'web-test', '--detach')
        self.ds('api', '--wt', 'web-test', '--detach')
        self.assertEqual(len(self.tmux('list-windows', '-t', '=web-test').stdout.splitlines()), 1)

    def test_wt_needs_source_session_and_git(self):
        self.assertIn('No session named', self.ds('nope', '--wt', 'x', '--detach', ok=False).stderr)
        (self.dev / 'plain').mkdir()
        self.ds('plain', '--folder', 'plain', '--detach')
        self.assertIn('not in a git repository', self.ds('plain', '--wt', 'x', '--detach', ok=False).stderr)
        self.assertEqual(self.sessions(), {'plain'})

    def test_wt_without_name_uses_session_name_and_folder(self):
        self.repo('api')
        r = self.ds('codex', '--wt', '--folder', 'api', '--claude', '--detach')
        self.assertEqual(r.stdout.strip(), 'Session codex running')
        wt = self.dev / 'api-wt-codex'
        self.assertEqual(self.sh('git', '-C', str(wt), 'branch', '--show-current'), 'codex')
        v = self.record('codex')
        self.assertEqual((v['agent'], v['cwd']), ('claude', str(wt)))
        self.assertEqual(self.sessions(), {'codex'})
        self.ds('codex', '--wt', '--folder', 'api', '--detach')          # again: just opens it
        self.assertEqual(self.sessions(), {'codex'})
        self.ds('codex', '--wt', 'codex', '--folder', 'api', '--detach')  # its own name means the same
        self.assertEqual(self.sessions(), {'codex'})

    def test_wt_other_name_with_folder_is_explained(self):
        self.repo('api')
        r = self.ds('codex', '--wt', 'other', '--folder', 'api', '--detach', ok=False)
        self.assertIn('dev-session other --wt --folder api', r.stderr)
        self.assertEqual(self.sessions(), set())

    def test_wt_without_folder_uses_the_project_you_are_in(self):
        api = self.repo('api'); (api / 'src').mkdir(); other = self.repo('other')
        def made(name): return self.record(name)['cwd']
        self.ds('one', '--wt', '--claude', '--detach', cwd=api / 'src')
        self.assertEqual(made('one'), str(self.dev / 'api-wt-one'))
        # From a worktree: of the project it belongs to, at that project's commit.
        self.sh('git', 'commit', '-qm', 'only in one', '--allow-empty', cwd=made('one'))
        self.ds('two', '--wt', '--detach', cwd=made('one'))
        self.assertEqual(made('two'), str(self.dev / 'api-wt-two'))
        self.assertEqual(self.sh('git', 'rev-parse', 'HEAD', cwd=made('two')), self.sh('git', 'rev-parse', 'HEAD', cwd=api))
        # In an agent's tab: the tab's project, even if the agent's command runs in another folder.
        self.wait_log('claude', 1)
        sock, pane = self.tmux('display-message', '-p', '-t', 'one:', '#{socket_path},#{pid},0 #{pane_id}').stdout.split()
        self.ds('three', '--wt', '--detach', cwd=other, env=dict(self.env, TMUX=sock, TMUX_PANE=pane))
        self.assertEqual(made('three'), str(self.dev / 'api-wt-three'))

    def test_wt_without_name_needs_folder_and_git(self):
        r = self.ds('codex', '--wt', '--detach', ok=False)
        self.assertIn('--wt without a name needs --folder', r.stderr)
        self.assertIn('dev-session web-test --wt --folder api', r.stderr)   # an example to copy
        (self.dev / 'plain').mkdir()
        r = self.ds('codex', '--wt', '--folder', 'plain', '--detach', ok=False)
        self.assertIn('not in a git repository', r.stderr)
        self.assertEqual(self.sessions(), set())


class UsageErrors(Env):
    def test_misspelled_option_suggests_the_right_one(self):
        r = self.ds('api', '-wt', ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn('Did you mean --wt instead of -wt?', r.stderr)
        r = self.ds('api', '--clude', ok=False)
        self.assertIn('Did you mean --claude instead of --clude?', r.stderr)

    def test_errors_show_an_example_and_the_commands(self):
        r = self.ds('api', '--folder', ok=False)
        self.assertIn('expected one argument', r.stderr)
        self.assertIn('dev-session api --claude --folder api', r.stderr)
        r = self.ds('api', 'extra', ok=False)                  # nothing specific to show: the commands
        self.assertIn('Usage:', r.stderr)
        self.assertIn('  dev-session machine list', r.stderr)
        self.assertIn('Choose one: --claude, --grok, --pi, --codex, --agy or --terminal', self.ds('api', '--claude', '--grok', ok=False).stderr)
        self.assertEqual(self.sessions(), set())

    def test_errors_with_examples_skip_the_command_list(self):
        r = self.ds('api', '-wt', ok=False)
        self.assertNotIn('Usage:', r.stderr)
        self.assertIn('dev-session --help', r.stderr)

    def test_mistyped_command_does_not_start_a_session(self):
        r = self.ds('lst', '--detach', ok=False)
        self.assertIn('Did you mean: dev-session list', r.stderr)
        self.assertIn('add --claude, --grok, --pi, --codex, --agy, --terminal or --folder', r.stderr)
        self.assertIn('Did you mean: dev-session stop api?', self.ds('stpo', 'api', ok=False).stderr)
        self.assertIn('options start with --', self.ds('api', 'extra', ok=False).stderr)
        self.assertEqual(self.sessions(), set())

    def test_mistyped_session_does_not_start_a_session(self):
        self.ds('codex-memory', '--detach')
        r = self.ds('codex-memry', '--detach', ok=False)
        self.assertIn('Did you mean: dev-session codex-memory', r.stderr)
        self.assertEqual(self.sessions(), {'codex-memory'})
        self.ds('codex-memry', '--folder', '.', '--detach')                  # explicit: start it anyway
        self.assertEqual(self.sessions(), {'codex-memory', 'codex-memry'})
        self.ds('codex-memory', '--detach')                                   # existing names never ask

    def test_variations_of_a_name_are_not_typos(self):
        names = ('worker', 'worker2', 'worker3', 'worker-ui')
        for name in names: self.ds(name, '--detach')
        self.assertEqual(self.sessions(), set(names))

    def test_runtime_errors_suggest_what_exists(self):
        self.repo('api')
        self.ds('api', '--folder', 'api', '--detach')
        r = self.ds('web', '--wt', '--folder', 'apy', '--detach', ok=False)
        self.assertIn('Folder not found', r.stderr)
        self.assertIn('Did you mean %s?' % (self.dev / 'api'), r.stderr)
        r = self.ds('apj', '--wt', 'web', '--detach', ok=False)
        self.assertIn('Did you mean api', r.stderr)
        self.assertIn('dev-session web --wt --folder DIR', r.stderr)
        r = self.ds('stop', 'apj', '--yes', ok=False)
        self.assertIn('Did you mean api', r.stderr)
        self.assertIn('Did you mean api?', self.ds('set-id', 'apj', '--id', 'x', ok=False).stderr)
        self.assertIn('No machines are registered', self.ds('api', '--machine', 'box', ok=False).stderr)
        self.assertEqual(self.sessions(), {'api'})


    def test_slash_command_contract(self):
        # skills/dev-session/SKILL.md runs these and switches to the name it prints
        self.repo('api')
        cmd = ('--machine', 'local', '--detach')
        self.assertEqual(self.ds('api', '--folder', 'api', *cmd).stdout.strip(), 'Session api running')
        self.assertEqual(self.ds('api', *cmd).stdout.strip(), 'Session api running')
        self.assertEqual(self.ds('api', '--wt', 'web-test', *cmd).stdout.strip(), 'Session web-test running')
        rows = json.loads(self.ds('list', '--json').stdout)
        self.assertEqual(sorted(r['name'] for r in rows), ['api', 'web-test'])
        self.assertTrue(all({'name', 'agent', 'state', 'cwd'} <= set(r) for r in rows))

    def test_slash_command_inherits_the_agent(self):
        def ds(name, *args, agent='claude', ok=True):
            return self.ds(name, *args, '--inherit', agent, '--machine', 'local', '--detach', ok=ok)
        def made(name): v = self.record(name); return v['agent'], v['cwd']
        ds('one'); self.assertEqual(made('one'), ('claude', str(self.dev / 'one')))
        ds('three', agent='pi'); self.assertEqual(made('three'), ('pi', str(self.dev / 'three')))
        ds('two', agent='grok'); self.assertEqual(made('two'), ('grok', str(self.dev / 'two')))
        ds('plain', '--terminal'); self.assertEqual(made('plain'), ('shell', str(self.dev / 'plain')))
        ds('asked', '--grok', '--folder', 'other'); self.assertEqual(made('asked'), ('grok', str(self.dev / 'other')))
        ds('two'); ds('plain'); self.assertEqual((made('two')[0], made('plain')[0]), ('grok', 'shell'))   # existing: just opened
        self.assertIn('Did you mean: dev-session asked', ds('askd', ok=False).stderr)
        self.assertFalse((self.dev / 'askd').exists())

    def slash(self, name, *args, tab=None, ok=True):
        """/ds typed in the session tab, or outside tmux."""
        env = self.env
        if tab:
            sock, pane = self.tmux('display-message', '-p', '-t', tab + ':', '#{socket_path},#{pid},0 #{pane_id}').stdout.split()
            env = dict(env, TMUX=sock, TMUX_PANE=pane)
        return self.ds(name, *args, '--inherit', 'claude', '--machine', 'local', '--detach', env=env, ok=ok)

    def test_slash_command_starts_beside_a_session_in_a_subfolder(self):
        self.ds('web', '--folder', 'shop/web', '--detach')
        self.slash('cart', tab='web')
        self.assertEqual(self.record('cart')['cwd'], str(self.dev / 'shop/cart'))
        self.assertEqual(self.record('cart')['agent'], 'claude')
        self.assertTrue((self.dev / 'shop/cart').is_dir())
        self.assertFalse((self.dev / 'cart').exists())
        self.slash('shell', '--terminal', tab='cart')                # from the new one, with another program
        self.assertEqual((self.record('shell')['cwd'], self.record('shell')['agent']), (str(self.dev / 'shop/shell'), 'shell'))
        self.assertIn('Did you mean: dev-session cart', self.slash('crt', tab='web', ok=False).stderr)
        self.assertFalse((self.dev / 'shop/crt').exists())           # a typo makes no folder

    def test_slash_command_beside_a_session_inside_a_repository(self):
        repo = self.repo('shop')
        self.ds('web', '--folder', 'shop/web', '--detach')
        self.slash('cart', tab='web')
        self.assertEqual(self.record('cart')['cwd'], str(repo / 'cart'))
        self.slash('fix', '--wt', tab='web')                         # --wt is still the whole project
        self.assertEqual(self.record('fix')['cwd'], str(self.dev / 'shop-wt-fix'))

    def test_slash_command_otherwise_uses_the_project_folder(self):
        outside = self.tmp / 'outside'
        for name, folder, new in (('top', 'top', 'apple'), ('other', 'shop/web', 'birch'),
                                  ('out', str(outside / 'out'), 'cedar'), ('dots', '../outside/dots', 'fig')):
            self.ds(name, '--folder', folder, '--detach')
            self.slash(new, tab=name)
            self.assertEqual(self.record(new)['cwd'], str(self.dev / new))
        self.tmux('new-session', '-d', '-s', 'plain', '-c', str(self.dev / 'shop/web'))   # not a dev-session
        self.slash('unlisted', tab='plain')
        self.assertEqual(self.record('unlisted')['cwd'], str(self.dev / 'unlisted'))
        self.slash('no-tmux')
        self.assertEqual(self.record('no-tmux')['cwd'], str(self.dev / 'no-tmux'))

    def test_slash_command_does_not_start_beside_a_worktree(self):
        tree = self.repo('shop') / '.trees/fix'
        self.sh('git', 'worktree', 'add', '-q', '-b', 'fix', str(tree), cwd=self.dev / 'shop')
        self.ds('fix', '--folder', 'shop/.trees/fix', '--detach')
        self.slash('cart', tab='fix')
        self.assertEqual(self.record('cart')['cwd'], str(self.dev / 'cart'))
        self.ds('web', '--folder', 'shop/.trees/fix/web', '--detach')   # a subfolder inside one is fine
        self.slash('till', tab='web')
        self.assertEqual(self.record('till')['cwd'], str(tree / 'till'))

    def test_slash_command_subfolder_rule_leaves_the_rest_alone(self):
        self.ds('web', '--folder', 'shop/web', '--detach')
        self.slash('asked', '--folder', 'other', tab='web')
        self.assertEqual(self.record('asked')['cwd'], str(self.dev / 'other'))
        self.ds('old', '--detach'); self.ds('stop', 'old', '--yes')
        self.slash('old', tab='web')                                 # continues where it was
        self.assertEqual(self.record('old')['cwd'], str(self.dev / 'old'))
        sock, pane = self.tmux('display-message', '-p', '-t', 'web:', '#{socket_path},#{pid},0 #{pane_id}').stdout.split()
        self.ds('typed', '--claude', '--detach', env=dict(self.env, TMUX=sock, TMUX_PANE=pane))   # not /ds
        self.assertEqual(self.record('typed')['cwd'], str(self.dev / 'typed'))

    def test_slash_command_subfolder_through_a_link(self):
        link = self.tmp / 'link'; link.symlink_to(self.dev)           # another path to the project folder
        self.ds('web', '--folder', str(link / 'shop/web'), '--detach')
        self.slash('cart', tab='web')
        self.assertTrue(os.path.samefile(self.record('cart')['cwd'], self.dev / 'shop/cart'))

    def test_terminal_option(self):
        self.ds('t', '--terminal', '--detach'); self.assertEqual(self.record('t')['agent'], 'shell')
        self.ds('c', '--claude', '--detach')
        self.assertIn('c is a claude session', self.ds('c', '--terminal', '--detach', ok=False).stderr)
        self.assertIn('Choose one', self.ds('x', '--terminal', '--claude', '--detach', ok=False).stderr)


class Restore(Env):
    def test_restore_rebuilds_tabs_without_starting_agents(self):
        self.ds('shell1', '--detach')
        self.ds('agent', '--claude', '--detach')
        self.wait_log('claude', 1)
        self.ds('gone', '--detach')
        self.ds('stop', 'gone', '--yes')
        self.kill_server()
        self.assertIn('agents were not started', self.ds('restore').stdout)
        self.assertEqual(self.sessions(), {'shell1', 'agent'})
        self.assertEqual(len(self.log('claude')), 1)            # no agent started
        pane = wait_for(lambda: 'dev-session agent' in self.tmux('capture-pane', '-p', '-t', '=agent:').stdout
                        and self.tmux('capture-pane', '-p', '-t', '=agent:').stdout, what='placeholder text')
        self.assertIn('stopped by a reboot', pane)
        states = {r['name']: r['state'] for r in json.loads(self.ds('list', '--json').stdout)}
        self.assertEqual(states, {'shell1': 'running', 'agent': 'waiting'})

    def test_opening_restored_agent_starts_it_in_same_session(self):
        self.ds('agent', '--claude', '--detach')
        cid = self.record('agent')['conversation_id']
        self.wait_log('claude', 1)
        self.transcript(cid)
        self.kill_server()
        self.ds('restore')
        self.ds('agent', '--detach')
        self.assertEqual(self.wait_log('claude', 2)[-1], ['--resume', cid])
        self.assertEqual(json.loads(self.ds('list', '--json').stdout)[0]['state'], 'running')
        self.assertEqual(len(self.tmux('list-windows', '-t', '=agent').stdout.splitlines()), 1)

    def test_restore_skipped_when_tmux_running(self):
        self.ds('live', '--detach')
        self.assertIn('nothing to restore', self.ds('restore').stdout)
        self.assertEqual(self.sessions(), {'live'})

    def test_login_hook_does_not_reopen_a_closed_session(self):
        """Every install runs the hook while tmux runs, without a terminal."""
        self.ds('live', '--detach'); self.ds('gone', '--detach'); self.ds('stop', 'gone', '--yes')
        self.assertIn('nothing to restore', self.ds('restore').stdout); self.assertEqual(self.sessions(), {'live'})

    def test_reopens_the_session_closed_last_then_the_one_before(self):
        self.ds('live', '--detach')
        for n in ('first', 'second', 'third'): self.ds(n, '--claude', '--detach')
        cid = self.record('second')['conversation_id']; self.wait_log('claude', 3); self.transcript(cid)
        for n in ('first', 'third', 'second'): self.ds('stop', n, '--yes')
        r = self.ds('restore', '--detach')
        self.assertIn('Session second running', r.stdout); self.assertIn('closed last', r.stdout)
        self.assertEqual(self.sessions(), {'live', 'second'})
        self.assertEqual(self.wait_log('claude', 4)[-1], ['--resume', cid])      # its own conversation
        self.assertIn('Session third running', self.ds('restore', '--detach').stdout)
        self.assertIn('Session first running', self.ds('restore', '--detach').stdout)
        r = self.ds('restore', '--detach', ok=False)
        self.assertIn('No closed session', r.stderr); self.assertEqual(self.sessions(), {'live', 'first', 'second', 'third'})

    def test_reopens_a_session_stopped_before_it_kept_the_time(self):
        self.ds('live', '--detach')
        for n in ('older', 'newer'):
            self.ds(n, '--detach'); self.ds('stop', n, '--yes')
            p = self.home / '.local/share/dev-session' / (n + '.json'); v = json.loads(p.read_text()); del v['stopped_at']; p.write_text(json.dumps(v))
        old = self.home / '.local/share/dev-session/older.json'; os.utime(old, (1, 1))
        self.assertIn('Session newer running', self.ds('restore', '--detach').stdout)


class Machines(Env):
    def test_add_installs_and_registers(self):
        _, _, exe = self.install()
        self.ds('machine', 'add', 'box', 'user@box', exe=exe)
        self.assertEqual(json.loads((self.home / '.config/tmux-session-manager/machines.json').read_text()),
                         {'box': {'host': 'user@box'}})
        self.assertTrue(os.access(self.rhome / '.local/bin/dev-session', os.X_OK))
        self.assertTrue(os.access(self.rhome / '.local/bin/tmux-find', os.X_OK))
        self.assertTrue((self.rhome / '.local/share/tmux-session-manager/src/setup.sh').exists())
        self.assertTrue((self.rhome / '.claude/skills/ds/SKILL.md').exists())
        self.assertEqual(self.log('ssh-copy-id'), [])            # key login already worked

    def test_add_sets_up_key_login_when_missing(self):
        _, _, exe = self.install()
        env = dict(self.env, SSH_NEEDS_KEY='1')
        self.ds('machine', 'add', 'box', 'user@box', exe=exe, env=env)
        self.assertTrue((self.home / '.ssh/id_ed25519.pub').exists())
        self.assertEqual(self.log('ssh-copy-id'), [['user@box']])

    def test_add_says_so_when_the_key_can_not_be_copied(self):
        _, _, exe = self.install()
        (self.tmp / 'stubs/ssh-copy-id').write_text(LOG + 'echo "ssh: connect to host box port 22: Connection refused" >&2; exit 1\n')
        r = self.ds('machine', 'add', 'box', 'user@box', exe=exe, env=dict(self.env, SSH_NEEDS_KEY='1'), ok=False)
        self.assertIn('Could not copy your key to user@box: check that `ssh user@box` works.', r.stderr)
        self.assertNotIn('Traceback', r.stderr)
        self.assertFalse((self.home / '.config/tmux-session-manager/machines.json').exists())

    def test_add_with_run_as_uses_sudo(self):
        _, _, exe = self.install()
        self.ds('machine', 'add', 'box', 'user@box', '--run-as', 'root', exe=exe)
        self.assertTrue(any('root' in c for c in self.log('sudo')))

    def test_add_rejects_bad_input(self):
        self.assertNotEqual(self.ds('machine', 'add', 'box', '-oProxyCommand=x', ok=False).returncode, 0)
        self.assertIn('Invalid host', self.ds('machine', 'add', 'box', '--', '-oProxyCommand=x', ok=False).stderr)
        self.assertEqual(self.log('ssh'), [])
        self.assertIn('reserved', self.ds('machine', 'add', 'all', 'h', ok=False).stderr)

    def test_remote_dispatch_and_aggregate_list(self):
        _, _, exe = self.install()
        self.ds('machine', 'add', 'box', 'user@box', exe=exe)
        self.ds('here', '--detach', exe=exe)
        self.ds('there', '--detach', '--machine', 'box', exe=exe)
        self.ds('there2', '--detach', '--machine=box', exe=exe)
        self.assertEqual(self.sessions(sock=self.rsock), {'there', 'there2'})
        self.assertNotIn('there', self.sessions())
        out = self.ds('list', exe=exe).stdout
        self.assertRegex(out, r'local\s+here\s')
        self.assertRegex(out, r'box\s+there\s')
        self.ds('stop', 'there', '--machine', 'box', '--yes', exe=exe)
        out = self.ds('list', exe=exe).stdout
        self.assertRegex(out, r'box\s+there\s+shell\s+stopped'); self.assertLess(out.index('there2'), out.index('stopped'))
        # an older dev-session there doesn't know --stopped: its open sessions are still listed
        real = self.rhome / '.local/bin/dev-session'; old = real.with_name('ds-old'); real.rename(old)
        real.write_text('#!/bin/sh\nfor a; do [ "$a" = --stopped ] && { echo "unrecognized arguments: --stopped" >&2; exit 2; }; done\nexec "%s" "%s" "$@"\n' % (sys.executable, old))
        real.chmod(0o755)
        out = self.ds('list', exe=exe).stdout
        self.assertRegex(out, r'box\s+there2\s'); self.assertNotIn('unreachable', out); self.assertNotIn('stopped', out)

    def test_unreachable_machine_listed(self):
        cfg = self.home / '.config/tmux-session-manager'
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / 'machines.json').write_text(json.dumps({'gone': {'host': 'unreachable'}}))
        self.assertRegex(self.ds('list').stdout, r'gone\s+-\s+-\s+unreachable')

    def test_unknown_machine(self):
        self.assertIn('Unknown machine', self.ds('x', '--machine', 'nope', ok=False).stderr)

    def test_machine_list(self):
        self.assertIn('No machines', self.ds('machine', 'list').stdout)
        cfg = self.home / '.config/tmux-session-manager'
        (cfg / 'machines.json').write_text(json.dumps({'box': {'host': 'user@box'},
                                                       'gone': {'host': 'unreachable', 'run_as': 'root'}}))
        out = self.ds('machine', 'list').stdout
        self.assertRegex(out, r'NAME\s+HOST\s+RUN-AS\s+STATE')
        self.assertRegex(out, r'box\s+user@box\s+-\s+reachable')
        self.assertRegex(out, r'gone\s+unreachable\s+root\s+unreachable')
        self.assertIn("Did you mean 'machine list'?", self.ds('machine', 'lst', ok=False).stderr)
        self.assertIn('machine add needs a name and a host', self.ds('machine', 'add', 'x', ok=False).stderr)


class MachineHelpers(Env):
    """Registered test machines and a pseudo-terminal driver. No tests of its own."""
    UP, DOWN, ENTER, ESC = '\x1b[A', '\x1b[B', '\r', '\x1b'

    def machines(self, **hosts):
        wrapper = self.tmp / 'remote-dev-session'
        wrapper.write_text('#!/bin/sh\nexec %s %s "$@"\n' % (sys.executable, BIN))
        wrapper.chmod(0o755)
        cfg = self.home / '.config/tmux-session-manager'
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / 'machines.json').write_text(json.dumps(
            {k: {'host': h, 'executable': str(wrapper)} for k, h in hosts.items()}))

    def start_tty(self, *args, env=None, exe=None):
        master, slave = pty.openpty()
        p = subprocess.Popen([sys.executable, str(exe or BIN), *args], env=dict(env or self.env, TERM='xterm'),
                             stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
        os.close(slave)
        out = []
        def read():
            while True:
                try: data = os.read(master, 4096)
                except OSError: return
                if not data: return
                out.append(data.decode(errors='replace'))
        threading.Thread(target=read, daemon=True).start()
        def cleanup():
            try: os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError): pass   # macOS: group already exited
            p.wait(); os.close(master)
        self.addCleanup(cleanup)
        return p, master, lambda: ''.join(out)

    def key(self, master, k):
        os.write(master, k.encode())


class MachineDiscovery(MachineHelpers):
    """`machine add` with nothing after it. Everything it can ask is a stub."""
    def ssh_config(self, text, **settings):
        (self.home / '.ssh').mkdir(exist_ok=True); (self.home / '.ssh/config').write_text(text)
        for host, (user, name) in settings.items():
            (self.logs / ('settings-' + host)).write_text('user %s\nhostname %s\nport 22\n' % (user, name))

    def tailscale(self, *peers, **top):
        def node(name, os_, online, ip): return dict(DNSName=name + '.example.ts.net.', OS=os_, Online=online, TailscaleIPs=[ip])
        (self.logs / 'tailscale.json').write_text(json.dumps(dict(dict(
            BackendState='Running', Self=node('this-one', 'macOS', True, '100.64.0.1'),
            Peer={str(i): node(*p) for i, p in enumerate(peers)}), **top)))

    def bonjour(self, **hosts):
        zone, avahi = '', ''
        for name, (port, ip) in hosts.items():
            zone += 'My\\032%s._ssh._tcp   SRV     0 0 %d %s.local. ; Replace with unicast FQDN of target host\n' % (name, port, name)
            avahi += '+;eth0;IPv4;%s;_ssh._tcp;local\n=;eth0;IPv4;%s;_ssh._tcp;local;%s.local;%s;%d;\n' % (name, name, name, ip, port)
            (self.logs / ('addr-%s.local' % name)).write_text(' 7:35:21.641  Add  40000003  16  %s.local.   %s   4500\n' % (name, ip))
        (self.logs / 'zone').write_text(zone); (self.logs / 'avahi').write_text(avahi)

    def listing(self):
        """{host: the lines under it} from the plain output."""
        out, cur = {}, None
        for line in self.ds('machine', 'add').stdout.split('\n\nNAME is')[0].splitlines():
            if line.startswith('  '): out[cur].append(line.strip())
            else: cur = line; out[cur] = []
        return out

    def test_lists_all_three_sources_without_connecting(self):
        self.ssh_config('Host build\n  HostName 192.0.2.10\n', build=('ci', '192.0.2.10'))
        self.tailscale(('nas', 'linux', True, '100.64.0.2'), ('old', 'linux', False, '100.64.0.3'), ('phone', 'iOS', True, '100.64.0.4'))
        self.bonjour(mini=(22, '192.0.2.20'), odd=(2222, '192.0.2.21'))
        found = self.listing()
        self.assertEqual(set(found), {'build', 'nas.example.ts.net', 'old.example.ts.net', 'mini.local'})
        self.assertEqual(found['build'], ['found in: SSH config', 'to add it: dev-session machine add NAME build   (logs in as ci)'])
        self.assertEqual(found['nas.example.ts.net'][1], 'to add it: dev-session machine add NAME USER@nas.example.ts.net')
        self.assertEqual(found['old.example.ts.net'][1], 'offline')
        self.assertEqual(found['mini.local'][0], 'found in: local network')
        self.assertTrue(all(c[0] == '-G' for c in self.log('ssh')))           # read settings, never connected
        self.assertFalse((self.home / '.config/tmux-session-manager/machines.json').exists())

    def test_ssh_config_patterns_includes_and_code_hosts(self):
        self.ssh_config('Include extra/*.conf ~/.ssh/more\nInclude config\nHost *\n  User me\nhost=alpha "beta" # note\n'
                        'Host !no web-* q?\nHost github.com work-git\nHost forge\n',
                        **{'work-git': ('me', 'ssh.github.com'), 'forge': ('git', 'git.example.com')})
        (self.home / '.ssh/extra').mkdir(); (self.home / '.ssh/extra/a.conf').write_text('Host gamma\n')
        (self.home / '.ssh/more').write_text('Host delta alpha\nHost -oProxyCommand=x\n')
        self.assertEqual(set(self.listing()), {'alpha', 'beta', 'gamma', 'delta'})

    def test_duplicates_this_machine_and_registered_ones(self):
        self.ssh_config('Host nas\nHost box\nHost box-root\n', box=('me', '192.0.2.30'), **{'box-root': ('root', '192.0.2.30')})
        node = os.uname().nodename.split('.')[0]
        self.tailscale(('nas', 'linux', False, '100.64.0.2'), ('mini', 'macOS', False, '100.64.0.5'), (node, 'linux', True, '100.64.0.9'))
        self.bonjour(nas=(22, '192.0.2.10'), mini=(22, '192.0.2.20'), boxy=(22, '192.0.2.30'), added=(22, '192.0.2.40'), **{'this-one': (22, '192.0.2.50')})
        self.machines(known='me@192.0.2.40')
        found = self.listing()
        self.assertEqual(set(found), {'nas', 'box', 'box-root', 'mini.local', 'added.local'})
        self.assertEqual(found['nas'][0], 'found in: SSH config, Tailscale, local network')
        self.assertIn('to add it', found['mini.local'][1])                    # offline on Tailscale, but here
        self.assertEqual(found['box'][0], 'found in: SSH config, local network')
        self.assertEqual(found['added.local'][1], 'already added as known')

    def test_hostile_names_are_dropped(self):
        self.tailscale(BackendState='Running', Peer={
            'a': dict(DNSName='-oProxyCommand=x', OS='linux', Online=True), 'b': dict(DNSName='a\x1b[31m', OS='linux', Online=True),
            'c': dict(DNSName='x;reboot', OS='linux', Online=True), 'd': dict(DNSName='fine.example.ts.net.', OS='linux', Online=True)})
        self.bonjour(**{'-oProxyCommand=y': (22, '192.0.2.1'), 'b\x1b[2J': (22, '192.0.2.2'), '$(id)': (22, '192.0.2.3')})
        self.assertEqual(set(self.listing()), {'fine.example.ts.net'})

    def test_broken_tools_do_not_hide_the_rest(self):
        self.ssh_config('Host build\n')
        for bad in ('not json', '[]', '{"BackendState": "Running", "Peer": [1]}', '{"BackendState": "Stopped"}'):
            (self.logs / 'tailscale.json').write_text(bad)
            self.assertEqual(set(self.listing()), {'build'}, bad)

    def test_nothing_found_says_how_to_turn_on_ssh(self):
        out = self.ds('machine', 'add').stdout
        for text in ('No machines found', 'Remote Login', 'openssh-server', 'machine add NAME USER@HOST'): self.assertIn(text, out)

    def test_tailscale_name_that_does_not_resolve_here_uses_its_address(self):
        self.tailscale(('nas', 'linux', True, '100.64.0.2'), ('mini', 'macOS', True, '100.64.0.5'))
        (self.logs / 'unresolved').write_text('nas.example.ts.net\n')
        found = self.listing()
        self.assertEqual(set(found), {'100.64.0.2', 'mini.example.ts.net'})
        self.assertEqual(found['100.64.0.2'][1], 'to add it: dev-session machine add NAME USER@100.64.0.2')
        self.assertIn('Tailscale name nas.example.ts.net does not resolve on this machine', found['100.64.0.2'][2])
        self.assertEqual(found['mini.example.ts.net'][1], 'to add it: dev-session machine add NAME USER@mini.example.ts.net')

    def test_pick_a_tailscale_machine_by_its_address(self):
        self.tailscale(('nas', 'linux', True, '100.64.0.2'))
        (self.logs / 'unresolved').write_text('nas.example.ts.net\n')
        _p, screen = self.add(('Type an address', []), ('nas.example.ts.net: name not found here', [self.ENTER]),
                              ('Username on 100.64.0.2', ['root\r']), ('Short name for it [machine]', ['nas\r']))
        wait_for(lambda: 'Machine nas ready' in screen(), timeout=60, what='added')
        self.assertEqual(self.registered(), {'nas': {'host': 'root@100.64.0.2'}})

    def test_machine_installed_by_another_refuses_before_anything(self):
        _, _, exe = self.install()
        self.ds('machine', 'add', 'box', 'user@box', exe=exe)
        renv, rexe = dict(self.env, HOME=str(self.rhome), TMUX_TMPDIR=str(self.rsock)), self.rhome / '.local/bin/dev-session'
        ssh, saved = len(self.log('ssh')), self.rhome / '.config/tmux-session-manager/machines.json'
        for args in (('machine', 'add', 'x', 'user@other'), ('machine', 'add', 'x', 'user@other', '--run-as', 'root'),
                     ('machine', 'add'), ('upgrade', '--machine', 'all'), ('upgrade', '--machine', 'box'), ('upgrade',)):
            with self.subTest(args):
                r = self.ds(*args, exe=rexe, env=renv, ok=False)
                self.assertEqual(r.stderr.strip(), 'This machine was installed by another machine; run machine/upgrade commands there')
                self.assertEqual(r.stdout, '')
        p, _, screen = self.start_tty('machine', 'add', env=renv, exe=rexe)     # in a terminal: before it looks or asks
        self.assertNotEqual(p.wait(timeout=30), 0)
        wait_for(lambda: 'installed by another machine' in screen(), what='message')
        self.assertNotIn('Looking for machines', screen())
        self.assertEqual(len(self.log('ssh')), ssh); self.assertFalse(saved.exists())
        self.assertEqual(self.log('ssh-copy-id'), [])

    @unittest.skipUnless(sys.platform == 'darwin', 'dns-sd is the macOS tool')
    def test_dns_sd_is_always_ended(self):
        self.bonjour(mini=(22, '192.0.2.20'))
        self.assertIn('mini.local', self.listing())
        for pid in (self.logs / 'dns-sd.pids').read_text().split():
            with self.assertRaises(ProcessLookupError): os.kill(int(pid), 0)

    def add(self, *steps):
        """Run it in a terminal. steps: (text to wait for, keys to press)."""
        _, _, exe = self.install()
        self.assertTrue(exe.exists())
        p, master, screen = self.start_tty('machine', 'add')
        for text, keys in steps:
            wait_for(lambda text=text: text in screen(), what=repr(text))
            for k in keys: self.key(master, k)
        return p, screen

    def registered(self):
        f = self.home / '.config/tmux-session-manager/machines.json'
        return json.loads(f.read_text()) if f.exists() else {}

    def test_pick_ssh_config_machine_with_suggestions(self):
        self.ssh_config('Host build\n', build=('ci', '192.0.2.10'))
        _p, screen = self.add(('Type an address', [self.ENTER]), ('Username on build [ci]', [self.ENTER]), ('Short name for it [build]', [self.ENTER]))
        wait_for(lambda: 'Machine build ready' in screen(), timeout=60, what='added')
        self.assertEqual(self.registered(), {'build': {'host': 'build'}})     # the alias, so its settings apply
        self.assertIn('Remote Login', screen())
        self.assertTrue((self.rhome / '.local/bin/dev-session').exists())

    def test_pick_network_machine_with_own_answers(self):
        self.tailscale(('gone', 'linux', False, '100.64.0.3'), ('nas', 'linux', True, '100.64.0.2'))   # the offline one is skipped
        _p, screen = self.add(('Type an address', [self.ENTER]), ('Username on nas.example.ts.net', ['-x\r']), ('Not a username', ['root\r']),
                              ('Short name for it [nas]', ['all\r']), ('all is taken', ['store\r']))
        wait_for(lambda: 'Machine store ready' in screen(), timeout=60, what='added')
        self.assertEqual(self.registered(), {'store': {'host': 'root@nas.example.ts.net'}})

    def test_type_an_address(self):
        _p, screen = self.add(('Type an address', [self.ENTER]), ('Address:', ['-oProxyCommand=x\r']), ('Type a name or address, such as', ['me@192.0.2.9\r']),
                              ('Username on 192.0.2.9 [me]', [self.ENTER]), ('Short name for it [machine]', [self.ENTER]))
        wait_for(lambda: 'Machine machine ready' in screen(), timeout=60, what='added')
        self.assertEqual(self.registered(), {'machine': {'host': 'me@192.0.2.9'}})

    def test_cancel_adds_nothing(self):
        self.ssh_config('Host build\n')
        for steps in ([('Type an address', [self.ESC])], [('Type an address', [self.ENTER]), ('Username on build', ['\x04'])]):
            p, master, screen = self.start_tty('machine', 'add')
            for text, keys in steps:
                wait_for(lambda text=text, screen=screen: text in screen(), what=repr(text))
                for k in keys: self.key(master, k)
            self.assertNotEqual(p.wait(timeout=10), 0); wait_for(lambda screen=screen: 'Cancelled' in screen(), what='message')
        self.assertEqual(self.registered(), {})

    def test_long_list_scrolls_to_the_end(self):
        self.ssh_config(''.join('Host h%02d\n' % i for i in range(60)))
        _p, master, screen = self.start_tty('machine', 'add')
        wait_for(lambda: 'h00' in screen(), what='list')
        self.assertNotIn('h59', screen())
        for _ in range(60): self.key(master, self.DOWN)
        wait_for(lambda: '> Type an address' in screen() and 'openssh-server' in screen(), what='end of the list')
        self.key(master, self.UP); self.key(master, self.ENTER)
        wait_for(lambda: 'Username on h59' in screen(), what='last machine')


class MachinePicker(MachineHelpers):
    """`dev-session NAME` typed in a terminal without --machine. Runs under a
    pseudo-terminal; asserts where sessions end up, never on screen layout."""

    def test_new_claude_session_defaults_to_this_machine(self):
        self.machines(box='user@box')
        _p, master, screen = self.start_tty('new1', '--claude')
        wait_for(lambda: 'on which machine' in screen(), what='picker')
        self.assertIn('box', screen())
        self.key(master, self.ENTER)
        wait_for(lambda: 'new1' in self.sessions(), what='local session')
        self.assertNotIn('new1', self.sessions(sock=self.rsock))

    def test_arrow_selects_other_machine_and_skips_unreachable(self):
        self.machines(gone='unreachable', box='user@box')
        _p, master, screen = self.start_tty('new2', '--claude')
        wait_for(lambda: 'on which machine' in screen() and 'unreachable' in screen(), what='picker')
        self.key(master, self.DOWN)                       # one step down skips "gone"
        wait_for(lambda: '> box' in screen(), what='highlight on box')
        self.key(master, self.ENTER)
        wait_for(lambda: 'new2' in self.sessions(sock=self.rsock), what='session on box')
        self.assertNotIn('new2', self.sessions())
        self.assertEqual(self.wait_log('claude', 1)[0][:2], ['--name', 'new2'])

    def test_new_grok_session_also_asks(self):
        self.machines(box='user@box')
        _p, master, screen = self.start_tty('g1', '--grok')
        wait_for(lambda: 'on which machine' in screen(), what='picker')
        self.key(master, self.DOWN)
        wait_for(lambda: '> box' in screen(), what='highlight on box')
        self.key(master, self.ENTER)
        wait_for(lambda: 'g1' in self.sessions(sock=self.rsock), what='session on box')
        self.assertNotIn('g1', self.sessions())
        self.assertEqual(self.wait_log('grok', 1)[0][0], '--session-id')

    def test_escape_cancels_without_starting_anything(self):
        self.machines(box='user@box')
        p, master, screen = self.start_tty('new3', '--claude')
        wait_for(lambda: 'on which machine' in screen(), what='picker')
        self.key(master, self.DOWN)
        wait_for(lambda: '> box' in screen(), what='highlight on box')
        self.key(master, self.ESC)
        self.assertNotEqual(p.wait(timeout=10), 0)
        self.assertIn('Cancelled', screen())
        self.assertEqual((self.sessions(), self.sessions(sock=self.rsock)), (set(), set()))
        self.assertEqual(self.log('claude'), [])

    def test_existing_remote_session_opens_there_without_picker(self):
        self.machines(box='user@box')
        self.ds('there', '--detach', '--machine', 'box')
        _p, _master, screen = self.start_tty('there')
        wait_for(lambda: any('there --machine local' in ' '.join(c) for c in self.log('ssh')), what='forward to box')
        self.assertNotIn('on which machine', screen())
        self.assertNotIn('there', self.sessions())
        self.assertEqual(self.sessions(sock=self.rsock), {'there'})

    def test_mistyped_remote_session_is_caught(self):
        self.machines(box='user@box')
        self.ds('etl-job', '--detach', '--machine', 'box')
        p, _master, screen = self.start_tty('etl-jbo')
        self.assertNotEqual(p.wait(timeout=30), 0)
        self.assertIn('Did you mean: dev-session etl-job', screen())
        self.assertIn('(on box)', screen())
        self.assertNotIn('on which machine', screen())
        self.assertEqual(self.sessions(), set())

    def test_unknown_machine_suggests_registered_ones(self):
        self.machines(box='user@box')
        r = self.ds('api', '--machine', 'bx', ok=False)
        self.assertIn('Did you mean box?', r.stderr)

    def test_new_shell_session_also_asks(self):
        self.machines(box='user@box')
        _p, master, screen = self.start_tty('plain')
        wait_for(lambda: 'on which machine' in screen(), what='picker')
        self.key(master, self.ENTER)
        wait_for(lambda: 'plain' in self.sessions(), what='local session')
        self.assertNotIn('plain', self.sessions(sock=self.rsock))

    def test_detach_in_a_terminal_skips_picker(self):
        self.machines(box='user@box')
        p, _master, screen = self.start_tty('quiet', '--claude', '--detach')
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertIn('quiet', self.sessions())
        self.assertNotIn('on which machine', screen())
        self.assertEqual(self.log('ssh'), [])             # no lookup either

    def test_no_terminal_skips_picker(self):
        self.machines(box='user@box')
        self.ds('script', '--claude', ok=False)           # no terminal: the final attach fails, the session stays
        self.assertIn('script', self.sessions())
        self.assertEqual(self.log('ssh'), [])


class AgentPathAndProjectRoot(MachineHelpers):
    def test_agent_in_home_local_bin_found_without_it_on_path(self):
        local_bin = self.home / '.local/bin'; local_bin.mkdir(parents=True)
        shutil.copy(self.tmp / 'stubs/claude', local_bin / 'claude')
        (self.tmp / 'stubs/claude').unlink()
        # Only the test HOME's ~/.local/bin may have claude: drop every PATH entry
        # with one, such as the developer's own ~/.local/bin with the real program.
        path = os.pathsep.join(d for d in self.env['PATH'].split(os.pathsep)
                               if not os.access(os.path.join(d, 'claude'), os.X_OK))
        env = dict(self.env, PATH=path)
        self.assertNotIn(str(local_bin), path)
        self.ds('agent', '--claude', '--detach', env=env)
        self.assertIn('agent', self.sessions())
        self.assertEqual(self.wait_log('claude', 1)[0][:2], ['--name', 'agent'])

    def test_first_use_asks_for_project_folder_in_terminal(self):
        (self.home / '.config/tmux-session-manager/dev_root').unlink()
        code = self.tmp / 'code'; code.mkdir()
        _p, master, screen = self.start_tty('first')
        wait_for(lambda: 'Project folder for this machine' in screen(), what='prompt')
        self.key(master, str(self.tmp / 'nope') + '\r')
        wait_for(lambda: 'Not an existing folder' in screen(), what='retry message')
        self.key(master, str(code) + '\r')
        wait_for(lambda: 'first' in self.sessions(), what='session')
        self.assertEqual(self.record('first')['cwd'], str(code / 'first'))
        self.assertEqual(self.root(self.home), code)

    def test_end_of_input_at_prompt_cancels(self):
        (self.home / '.config/tmux-session-manager/dev_root').unlink()
        p, master, screen = self.start_tty('first')
        wait_for(lambda: 'Project folder for this machine' in screen(), what='prompt')
        self.key(master, '\x04')                               # Ctrl+D
        self.assertNotEqual(p.wait(timeout=10), 0)
        self.assertIn('Cancelled', screen())
        self.assertFalse((self.home / '.config/tmux-session-manager/dev_root').exists())
        self.assertEqual(self.sessions(), set())

    def test_set_root_on_another_machine(self):
        self.machines(box='user@box')
        rroot = self.rhome / 'code'; rroot.mkdir()
        self.ds('--set-root', str(rroot), '--machine', 'box')
        self.assertEqual(self.root(self.rhome), rroot)
        self.assertEqual(self.root(self.home), self.dev)

    def test_rm_on_another_machine(self):
        self.machines(box='user@box'); self.ds('etl', '--detach', '--machine', 'box'); self.ds('etl', '--detach', '--machine', 'local')
        self.ds('rm', 'etl', '--yes', '--machine', 'box')
        self.assertEqual(self.sessions(self.rsock), set()); self.assertEqual(self.sessions(), {'etl'})
        self.assertFalse((self.rhome / '.local/share/dev-session/etl.json').exists())

    def test_wt_finds_source_session_on_another_machine(self):
        self.machines(box='user@box')
        self.repo('api', base=self.rhome / 'dev')
        self.ds('api', '--folder', 'api', '--detach', '--machine', 'box')
        self.ds('api', '--wt', 'web-test', '--detach')
        self.assertEqual(self.sessions(sock=self.rsock), {'api', 'web-test'})
        self.assertTrue((self.rhome / 'dev/api-wt-web-test').is_dir())
        self.assertEqual(self.sessions(), set())

    def test_wt_without_name_on_another_machine(self):
        self.machines(box='user@box')
        self.repo('api', base=self.rhome / 'dev')
        self.ds('codex', '--wt', '--folder', 'api', '--claude', '--detach', '--machine', 'box')
        self.assertEqual(self.sessions(sock=self.rsock), {'codex'})
        self.assertTrue((self.rhome / 'dev/api-wt-codex').is_dir())
        self.assertEqual(self.sessions(), set())


class Rename(MachineHelpers):
    def order(self): return (self.data / 'tab_order').read_text().split()
    def pid(self, n, sock=None): return self.tmux('display-message', '-p', '-t', '=%s:' % n, '#{pane_pid}', sock=sock).stdout.strip()
    def pos(self, n): return self.tmux('show-options', '-t', '=%s:' % n, '-qv', '@dev-session-tab-pos').stdout.strip()

    def test_running_agent_keeps_running_and_its_place(self):
        self.ds('a', '--detach'); self.ds('agent', '--claude', '--detach'); self.ds('c', '--detach')
        v = self.record('agent'); self.wait_log('claude', 1); pid, pos = self.pid('agent'), self.pos('agent')
        self.assertEqual(self.ds('rename', 'agent', 'helper').stdout.strip(), 'Renamed agent to helper.')
        self.assertEqual(self.sessions(), {'a', 'helper', 'c'})
        self.assertEqual((self.pid('helper'), self.pos('helper')), (pid, pos))   # same process, same tab
        self.assertEqual(self.order(), ['a', 'helper', 'c'])
        self.assertEqual(self.record('helper'), v); self.assertFalse((self.data / 'agent.json').exists())
        self.assertEqual(len(self.log('claude')), 1)                           # not restarted

    def test_stopped_session_continues_under_the_new_name(self):
        self.ds('agent', '--claude', '--folder', 'work', '--detach')
        cid = self.record('agent')['conversation_id']; self.wait_log('claude', 1); self.transcript(cid)
        self.ds('stop', 'agent', '--yes'); self.ds('rename', 'agent', 'helper')
        self.assertEqual(self.sessions(), set())
        self.ds('helper', '--detach')
        self.assertEqual(self.wait_log('claude', 2)[-1], ['--resume', cid])
        self.assertEqual(self.record('helper')['cwd'], str(self.dev / 'work'))   # the folder keeps its name
        self.assertTrue((self.dev / 'work').is_dir()); self.assertFalse((self.dev / 'helper').exists())

    def test_restored_after_reboot_under_the_new_name(self):
        self.ds('agent', '--claude', '--detach'); self.ds('b', '--detach')
        cid = self.record('agent')['conversation_id']; self.wait_log('claude', 1); self.transcript(cid)
        self.ds('rename', 'agent', 'helper'); self.kill_server(); self.ds('restore')
        self.assertEqual(self.sessions(), {'helper', 'b'}); self.assertEqual(self.order(), ['helper', 'b'])
        self.ds('helper', '--detach')
        self.assertEqual(self.wait_log('claude', 2)[-1], ['--resume', cid])

    def test_refused_names_change_nothing(self):
        self.ds('api', '--detach'); self.ds('web', '--detach'); self.ds('old', '--detach'); self.ds('stop', 'old', '--yes')
        before = (self.sessions(), sorted(f.name for f in self.data.glob('*.json')), self.order())
        for new, text in (('web', 'already a session named web'), ('old', 'already a session named old'),
                          ('list', 'is a dev-session command'), ('api', 'already has that name')):
            self.assertIn(text, self.ds('rename', 'api', new, ok=False).stderr)
        self.assertIn('Invalid name', self.ds('rename', 'api', 'a.b', ok=False).stderr)
        self.assertIn('Did you mean api?', self.ds('rename', 'apj', 'x', ok=False).stderr)
        self.assertIn('rename needs the old and the new name', self.ds('rename', 'api', ok=False).stderr)
        self.assertEqual((self.sessions(), sorted(f.name for f in self.data.glob('*.json')), self.order()), before)

    def test_on_another_machine(self):
        self.machines(box='user@box')
        self.ds('api', '--machine', 'box', '--detach'); self.ds('web', '--machine', 'box', '--detach')
        pid = self.pid('api', self.rsock)
        self.ds('rename', 'api', 'shop')                                        # found where it runs
        self.assertEqual(self.sessions(self.rsock), {'shop', 'web'}); self.assertEqual(self.pid('shop', self.rsock), pid)
        rdata = self.rhome / '.local/share/dev-session'
        self.assertTrue((rdata / 'shop.json').exists()); self.assertFalse((rdata / 'api.json').exists())
        self.assertEqual((rdata / 'tab_order').read_text().split(), ['shop', 'web'])
        self.ds('stop', 'shop', '--machine', 'box', '--yes')
        self.ds('rename', 'shop', 'store', '--machine', 'box')                  # stopped: named with --machine
        self.assertTrue((rdata / 'store.json').exists())
        self.assertIn('needs --machine M', self.ds('rename', 'nothing', 'x', ok=False).stderr)
        self.assertEqual(self.sessions(), set())

    def test_from_inside_the_session(self):
        self.ds('other', '--detach'); self.ds('web', '--terminal', '--detach'); pid = self.pid('web')
        self.tmux('send-keys', '-t', '=web:', shlex.join([sys.executable, str(BIN), 'rename', 'web', 'shop']), 'Enter')
        wait_for(lambda: 'Renamed web to shop' in self.tmux('capture-pane', '-p', '-t', '=shop:').stdout, what='the rename')
        self.assertEqual(self.sessions(), {'other', 'shop'}); self.assertEqual(self.pid('shop'), pid)
        self.assertTrue((self.data / 'shop.json').exists()); self.assertEqual(self.order(), ['other', 'shop'])


class SwitchAgent(Env):
    """dev-session switch-agent: the same session, handed to another agent with a transcript."""
    HANDOFF = 'dev-session switch-agent:'

    def setUp(self):
        super().setUp()
        self.env['DEV_SESSION_HANDOFF_SECONDS'] = '0.5'

    def calls(self, agent):
        return [c for c in self.log(agent) if c[:1] != ['export']]

    def claude_said(self, cid, *turns):
        """Claude's saved conversation: ('user'|'assistant', text) or ('tool', command, result)."""
        lines = []
        for i, t in enumerate(turns):
            if t[0] == 'tool':
                lines.append(dict(type='assistant', message=dict(role='assistant', content=[
                    dict(type='tool_use', id='t%d' % i, name='Bash', input=dict(command=t[1]))])))
                lines.append(dict(type='user', message=dict(role='user', content=[
                    dict(type='tool_result', tool_use_id='t%d' % i, content=t[2])])))
            elif t[0] == 'user':
                lines.append(dict(type='user', message=dict(role='user', content=t[1])))
            else:
                lines.append(dict(type='assistant', message=dict(role='assistant', content=[dict(type='text', text=t[1])])))
        d = self.home / '.claude/projects/p'; d.mkdir(parents=True, exist_ok=True)
        (d / (cid + '.jsonl')).write_text(''.join(json.dumps(x) + '\n' for x in lines))

    def grok_said(self, gid, markdown):
        (self.home / '.grok/agent-host/sessions' / gid).mkdir(parents=True, exist_ok=True)
        (self.logs / ('grok-export-%s.md' % gid)).write_text(markdown)

    def handoff(self, argv):
        """The transcript the agent was pointed to by its first message."""
        self.assertTrue(argv[-1].startswith(self.HANDOFF), argv)
        path = pathlib.Path(re.search(r'The conversation so far is in (\S+)\. Read', argv[-1])[1])
        self.assertEqual(path.parent, self.data / 'handoffs')
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        return path.read_text()

    def start_claude(self):
        self.ds('work', '--claude', '--detach')
        self.wait_log('claude', 1)
        return self.record('work')['conversation_id']

    def test_both_ways_and_back(self):
        self.ds('a', '--detach'); cid = self.start_claude(); self.ds('z', '--detach')
        pos = self.tmux('show-options', '-t', '=work:', '-qv', '@dev-session-tab-pos').stdout.strip()
        self.claude_said(cid, ('user', 'Remember PELICAN.'), ('tool', 'echo hi', 'hi\nmore'), ('assistant', 'Noted PELICAN.'))
        r = self.ds('switch-agent', 'grok', 'work')
        self.assertIn('Switched work to Grok', r.stdout)
        v = self.record('work'); gid = v['conversation_id']; uuid.UUID(gid)
        self.assertEqual((v['agent'], v['conversations']), ('grok', {'claude': cid}))
        argv = wait_for(lambda: self.calls('grok'), what='grok')[-1]
        self.assertEqual(argv[:2], ['--session-id', gid])
        text = self.handoff(argv)
        for part in ('session work', 'from Claude Code to Grok', 'Folder: %s' % (self.dev / 'work'), 'Not a Git project',
                     'Remember PELICAN.', '- Bash: echo hi → hi', 'Noted PELICAN.', 'files on disk are current'):
            self.assertIn(part, text)
        self.assertNotIn('more', text)                                     # no tool output past its first line
        self.assertEqual(self.sessions(), {'a', 'work', 'z'})               # same session, same tab
        self.assertEqual(self.tmux('show-options', '-t', '=work:', '-qv', '@dev-session-tab-pos').stdout.strip(), pos)
        self.assertEqual(self.tmux('display-message', '-p', '-t', '=work:', '#{pane_dead}').stdout.strip(), '0')

        # Grok takes over, with the message it was started with, then says more.
        self.grok_said(gid, '## User\n\n%s take over\n\n## Assistant\n\nSummary of PELICAN.\n\n## User\n\nNow OTTER.\n\n'
                            '## Tools\n\n- Edit: notes.txt\n\n## Assistant\n\nWrote OTTER.\n' % self.HANDOFF)
        self.ds('switch-agent', 'claude', 'work')
        v = self.record('work')
        self.assertEqual((v['agent'], v['conversation_id'], v['conversations']), ('claude', cid, {'claude': cid, 'grok': gid}))
        argv = wait_for(lambda: len(self.calls('claude')) >= 2 and self.calls('claude'), what='claude')[-1]
        self.assertEqual(argv[:2], ['--resume', cid])                      # its own conversation
        text = self.handoff(argv)
        for part in ('Summary of PELICAN.', 'Now OTTER.', '- Edit: notes.txt', 'Wrote OTTER.'): self.assertIn(part, text)
        self.assertNotIn('Remember PELICAN.', text)                         # Claude has that already
        self.assertNotIn('take over', text)                                 # nor dev-session's message to Grok

        # Claude goes on; back to Grok: only what Claude said since.
        self.claude_said(cid, ('user', 'Remember PELICAN.'), ('tool', 'echo hi', 'hi'), ('assistant', 'Noted PELICAN.'),
                         ('user', '%s back to you' % self.HANDOFF), ('assistant', 'Back: OTTER seen.'), ('user', 'And HERON.'))
        self.ds('switch-agent', 'grok', 'work')
        argv = wait_for(lambda: len(self.calls('grok')) >= 2 and self.calls('grok'), what='grok again')[-1]
        self.assertEqual(argv[:2], ['--resume', gid])
        text = self.handoff(argv)
        self.assertIn('Back: OTTER seen.', text); self.assertIn('And HERON.', text)
        for old in ('Remember PELICAN.', 'Now OTTER.', 'back to you'): self.assertNotIn(old, text)

    def test_long_conversation_is_shortened(self):
        cid = self.start_claude()
        turns = [('user' if i % 2 else 'assistant', 'turn-%03d ' % i + 'x' * 3000) for i in range(300)]
        self.claude_said(cid, *turns)
        self.ds('switch-agent', 'grok', 'work')
        text = self.handoff(wait_for(lambda: self.calls('grok'), what='grok')[-1])
        self.assertLess(len(text), 160_000)
        self.assertIn('turn-299 ' + 'x' * 3000, text)                       # the newest stay whole
        self.assertIn('(shortened)', text)
        self.assertIn('earlier turns are left out', text)
        self.assertNotIn('turn-000', text)

    def test_refusals_change_nothing(self):
        self.start_claude(); self.ds('plain', '--detach')
        before = (self.sessions(), self.record('work'), self.record('plain'))
        for args, text in ((('gork', 'work'), 'Unknown agent gork. dev-session knows: claude, grok, pi, codex, agy. Did you mean grok?'),
                           (('claude', 'work'), 'work already runs Claude Code'),
                           (('grok', 'plain'), 'plain is a plain terminal'),
                           (('grok', 'nope'), 'No session'),
                           (('grok',), 'not in a session')):
            self.assertIn(text, self.ds('switch-agent', *args, ok=False).stderr)
        (self.tmp / 'stubs/grok').unlink()                                  # and any real grok, too
        path = [d for d in self.env['PATH'].split(os.pathsep) if not os.path.exists(os.path.join(d, 'grok'))]
        r = self.ds('switch-agent', 'grok', 'work', ok=False, env=dict(self.env, PATH=os.pathsep.join(path)))
        self.assertIn('Executable not found: grok', r.stderr)
        self.assertEqual((self.sessions(), self.record('work'), self.record('plain')), before)
        self.assertEqual(len(self.calls('claude')), 1)                      # never closed
        self.assertFalse((self.data / 'handoffs').exists())

    def test_agent_that_does_not_start_puts_the_old_one_back(self):
        cid = self.start_claude(); self.claude_said(cid, ('user', 'Remember KITE.')); before = self.record('work')
        (self.logs / 'grok-fails').touch()
        self.env['DEV_SESSION_HANDOFF_SECONDS'] = '30'                       # it ends as soon as the agent stops; a busy computer needs longer
        r = self.ds('switch-agent', 'grok', 'work', ok=False)
        self.assertIn('Not switched: Grok stopped as soon as it started. work runs Claude Code again', r.stderr)
        self.assertEqual(self.record('work'), before)
        self.assertEqual(wait_for(lambda: len(self.calls('claude')) >= 2 and self.calls('claude'), what='claude back')[-1],
                         ['--resume', cid])
        self.assertEqual(self.tmux('display-message', '-p', '-t', '=work:', '#{pane_dead}').stdout.strip(), '0')

    def test_stopped_session_starts_with_the_other_agent(self):
        cid = self.start_claude(); self.claude_said(cid, ('user', 'Remember KITE.'))
        self.ds('stop', 'work', '--yes')
        self.ds('switch-agent', 'grok', 'work')
        self.assertIn('work', self.sessions())
        v = self.record('work'); self.assertEqual((v['agent'], v['enabled']), ('grok', True))
        self.assertIn('Remember KITE.', self.handoff(wait_for(lambda: self.calls('grok'), what='grok')[-1]))

    def test_from_inside_the_session(self):
        # Like /ds in an agent: the agent runs switch-agent, which closes that agent.
        out = self.logs / 'inside.out'
        (self.logs / 'claude-runs').write_text('%s %s switch-agent grok > %s 2>&1\n' % (sys.executable, BIN, out))
        self.ds('work', '--claude', '--detach')
        wait_for(lambda: self.record('work')['agent'] == 'grok', what='the switch')
        argv = wait_for(lambda: self.calls('grok'), what='grok')[-1]
        self.assertIn('(Nothing was said yet.)', self.handoff(argv))
        self.assertIn('Switching work from Claude Code to Grok.', out.read_text())
        self.assertEqual(self.sessions(), {'work'})
        # Grok, not the placeholder, runs in the pane. Not by its process name: the stub is a shell script.
        seen = []
        def grok_runs():
            seen[:] = [self.tmux('display-message', '-p', '-t', '=work:',
                                 '#{pane_dead}|#{pane_current_command}|#{pane_start_command}').stdout.strip()]
            dead, _, start = seen[0].split('|', 2)
            return dead == '0' and re.match(r'"?exec \S*/grok ', start) and 'switch-agent:' in start
        try: wait_for(grok_runs, what='grok running')
        except AssertionError: self.fail('pane: %s; grok calls: %s' % (seen, self.calls('grok')))


class Move(MachineHelpers):
    """dev-session move. box has rhome, as in the other tests; second has a home and tmux of its own."""
    def setUp(self):
        super().setUp()
        self.home2, self.sock2 = self.tmp / 'rhome2', self.tmp / 'r2'
        cfg = self.home2 / '.config/tmux-session-manager'
        for d in (cfg, self.home2 / 'dev', self.sock2): d.mkdir(parents=True)
        (cfg / 'dev_root').write_text(str(self.home2 / 'dev') + '\n')
        self.socks.append(self.sock2)
        # ssh-fault (a shell script in the logs folder) can break a connection; $cmd is the remote command.
        ssh = SSH.replace('unset TMUX TMUX_PANE', '[ "$host" = user@second ] && { REMOTE_HOME=%s; REMOTE_TMUX_TMPDIR=%s; }\n'
                          '[ -e "$STUB_LOG/ssh-fault" ] && . "$STUB_LOG/ssh-fault"\nunset TMUX TMUX_PANE' % (self.home2, self.sock2))
        (self.tmp / 'stubs/ssh').write_text(ssh)
        # Claude that can't continue a conversation exits.
        (self.tmp / 'stubs/claude').write_text(LOG + '[ -e "$HOME/claude-broken" ] && exit 1\nexec sleep 600\n')
        self.machines(box='user@box', second='user@second')
        self.homes = {'local': (self.home, self.sock, self.dev), 'box': (self.rhome, self.rsock, self.rhome / 'dev'),
                      'second': (self.home2, self.sock2, self.home2 / 'dev')}

    def saved(self, where, cid):
        return sorted((self.homes[where][0] / '.claude/projects').glob('*/%s.jsonl' % cid))

    def rec(self, where, name='api'):
        f = self.homes[where][0] / '.local/share/dev-session' / (name + '.json')
        return json.loads(f.read_text()) if f.exists() else None

    def live(self, where): return self.sessions(self.homes[where][1])

    def project(self, where, folder='api'):
        return self.homes[where][0] / '.claude/projects' / re.sub('[^A-Za-z0-9]', '-', str(self.homes[where][2] / folder))

    def start(self, where='local', text='one\n', folders=('local', 'box', 'second')):
        """Session api with a saved conversation, and its folder on every machine. Returns the conversation's ID."""
        for k in folders: (self.homes[k][2] / 'api').mkdir(exist_ok=True)
        calls = len(self.log('claude'))
        self.ds('api', '--claude', '--folder', 'api', '--detach', '--machine', where)
        self.wait_log('claude', calls + 1)
        cid = self.rec(where)['conversation_id']
        d = self.project(where); (d / cid / 'subagents').mkdir(parents=True)
        (d / (cid + '.jsonl')).write_text(text); (d / cid / 'subagents/a.jsonl').write_text('sub\n')
        return cid

    def assert_moved(self, cid, src, dst, text='one\n'):
        self.assertIn('api', self.live(dst)); self.assertNotIn('api', self.live(src)); self.assertIsNone(self.rec(src))
        v = self.rec(dst)
        self.assertEqual((v['agent'], v['cwd'], v['conversation_id'], v['enabled']), ('claude', str(self.homes[dst][2] / 'api'), cid, True))
        self.assertEqual(self.log('claude')[-1], ['--resume', cid])
        f = self.project(dst) / (cid + '.jsonl')
        self.assertEqual(f.read_text(), text); self.assertEqual((self.project(dst) / cid / 'subagents/a.jsonl').read_text(), 'sub\n')
        for p in (f, self.project(dst) / cid / 'subagents/a.jsonl'): self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.project(dst).glob('.dev-session-*')), [])
        self.assertTrue(self.saved(src, cid)); self.assertTrue((self.homes[src][2] / 'api').is_dir())       # the source keeps its files

    def assert_not_moved(self, cid, r, src='local', dst='box', running=True):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual('api' in self.live(src), running); self.assertEqual(self.rec(src)['conversation_id'], cid)
        self.assertNotIn('api', self.live(dst)); self.assertIsNone(self.rec(dst))

    def test_there_and_back(self):
        cid = self.start()
        out = self.ds('move', 'api', '--to', 'box', '--yes').stdout
        self.assertIn('Moved api to box', out); self.assert_moved(cid, 'local', 'box')
        with self.saved('box', cid)[0].open('a') as f: f.write('two\n')          # it went on there
        self.ds('move', 'api', '--to', 'local', '--yes')                          # over the older copy here
        self.assert_moved(cid, 'box', 'local', 'one\ntwo\n')

    def test_first_session_of_a_tmux_server_that_goes_on(self):
        cid = self.start()                                                        # the server's own command line has its ID
        self.ds('other', '--terminal', '--detach')
        pid = self.tmux('display-message', '-p', '#{pid}').stdout.strip()
        self.assertIn(cid, self.sh('ps', '-ww', '-o', 'args=', '-p', pid))
        self.ds('move', 'api', '--to', 'box', '--yes'); self.assert_moved(cid, 'local', 'box')
        self.assertEqual(self.live('local'), {'other'})

    def test_between_two_other_machines(self):
        cid = self.start('box')
        self.ds('move', 'api', '--to', 'second', '--yes')
        self.assert_moved(cid, 'box', 'second'); self.assertEqual(self.saved('local', cid), [])

    def test_run_as_uses_sudo_and_login_noise_is_ignored(self):
        cid = self.start()
        f = self.home / '.config/tmux-session-manager/machines.json'; ms = json.loads(f.read_text())
        ms['box']['run_as'] = 'builder'; f.write_text(json.dumps(ms))
        (self.logs / 'ssh-fault').write_text('printf "Welcome!"\n')
        self.ds('move', 'api', '--to', 'box', '--yes'); self.assert_moved(cid, 'local', 'box')
        self.assertTrue(all(c[:4] == ['-H', '-u', 'builder', '--'] for c in self.log('sudo')) and self.log('sudo'))
        self.ds('move', 'api', '--to', 'local', '--yes', '--machine', 'box'); self.assert_moved(cid, 'box', 'local')

    def test_stopped_session_unused_conversation_and_other_folder(self):
        (self.rhome / 'dev/shop').mkdir(); self.ds('api', '--claude', '--detach'); self.wait_log('claude', 1)
        cid = self.record('api')['conversation_id']; self.ds('stop', 'api', '--yes')
        out = self.ds('move', 'api', '--to', 'box', '--folder', 'shop', '--yes').stdout
        self.assertIn('no saved conversation', out); self.assertEqual(self.live('box'), {'api'}); self.assertIsNone(self.rec('local'))
        self.assertEqual(self.rec('box')['cwd'], str(self.rhome / 'dev/shop'))
        self.assertEqual(self.wait_log('claude', 2)[-1], ['--name', 'api', '--session-id', cid])

    def test_asks_first(self):
        cid = self.start()
        r = self.ds('move', 'api', '--to', 'box', ok=False)                        # no terminal to answer on
        self.assertIn('not a Git project', r.stdout); self.assertIn('--yes', r.stderr); self.assert_not_moved(cid, r)
        _, master, screen = self.start_tty('move', 'api', '--to', 'box', '--detach')
        wait_for(lambda: '[y/N]' in screen(), what='question'); self.assertIn('api', self.live('local'))
        self.key(master, 'y\r')
        wait_for(lambda: 'Open it with' in screen(), what='end of the move', timeout=30); self.assert_moved(cid, 'local', 'box')

    def test_opens_it_after_the_move(self):
        self.start()
        self.start_tty('move', 'api', '--to', 'box', '--yes')
        wait_for(lambda: self.tmux('list-clients', '-F', '#{client_session}', sock=self.rsock).stdout.strip() == 'api', what='client on box', timeout=30)

    def test_refused_before_anything_is_closed(self):
        cid = self.start(folders=('local',))
        def refused(text, *args):
            r = self.ds('move', 'api', '--yes', *args, ok=False)
            self.assertIn(text, r.stdout + r.stderr); self.assert_not_moved(cid, r); self.assertEqual(self.saved('box', cid), [])
        refused('Folder not found', '--to', 'box')
        (self.rhome / 'dev/api').mkdir()
        refused('Unknown machine', '--to', 'bx'); refused('already on this machine', '--to', 'local')
        refused('needs a session name and --to'); refused('keeps the agent', '--to', 'box', '--grok')
        fault = self.logs / 'ssh-fault'
        fault.write_text('echo no route >&2; exit 255\n'); refused('Could not reach box', '--to', 'box')
        fault.write_text('echo "dev-session: unexpected words" >&2; exit 2\n'); refused('upgrade --machine box', '--to', 'box')
        fault.unlink()
        other = self.project('box', 'elsewhere'); other.mkdir(parents=True); (other / (cid + '.jsonl')).write_text('different\n')
        r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False)
        self.assertIn('different copy', r.stderr); self.assert_not_moved(cid, r); self.assertEqual((other / (cid + '.jsonl')).read_text(), 'different\n')

    def test_refused_when_the_name_is_taken_or_claude_is_missing(self):
        cid = self.start()
        self.ds('api', '--terminal', '--detach', '--machine', 'box')
        r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False); self.assertIn('already a session named api', r.stderr)
        self.assertIn('dev-session rm api --machine box', r.stderr); self.assertIn('dev-session rename api NEW --machine box', r.stderr)
        self.assertIn('api', self.live('local')); self.assertEqual(self.rec('box')['agent'], 'shell')
        (self.tmp / 'stubs/claude').rename(self.tmp / 'claude-away')
        path = os.pathsep.join(d for d in self.env['PATH'].split(os.pathsep) if not os.path.exists(os.path.join(d, 'claude')))
        r = self.ds('move', 'api', '--to', 'second', '--yes', ok=False, env=dict(self.env, PATH=path))
        self.assertIn('Executable not found: claude', r.stderr); self.assert_not_moved(cid, r, dst='second')

    def test_only_agent_sessions_that_exist(self):
        self.ds('term', '--terminal', '--detach'); self.tmux('new-session', '-d', '-s', 'plain')
        for name, text in (('term', 'plain terminal'), ('plain', 'not started by dev-session'), ('nothing', 'No session named nothing')):
            with self.subTest(name):
                r = self.ds('move', name, '--to', 'box', '--yes', ok=False)
                self.assertNotEqual(r.returncode, 0); self.assertIn(text, r.stderr)
        self.assertEqual(self.sessions(), {'term', 'plain'}); self.assertEqual(self.live('box'), set())
        r = self.ds('move', 'term', '--to', 'box', '--yes', '--with-code', '--conversation-only', ok=False)
        self.assertIn('not allowed with argument', r.stderr)
        self.assertIn('only for move', self.ds('term', '--with-code', ok=False).stderr)

    def grok_files(self):
        g = self.home / '.grok'
        return {str(p): p.read_bytes() for p in g.rglob('*') if p.is_file()}

    def test_grok_continues_in_a_new_conversation_with_a_transcript(self):
        for k in ('local', 'box'): (self.homes[k][2] / 'api').mkdir()
        self.ds('api', '--grok', '--folder', 'api', '--detach'); self.wait_log('grok', 1)
        gid = self.rec('local')['conversation_id']
        store = self.home / '.grok/agent-host/sessions' / gid; store.mkdir(parents=True); (store / 'state.json').write_text('{}')
        (self.logs / ('grok-export-%s.md' % gid)).write_text('## User\n\nRemember PELICAN.\n\n## Tools\n\n- Bash: ls\n\n## Assistant\n\nNoted PELICAN.\n')
        grok = self.grok_files()
        r = self.ds('move', 'api', '--to', 'box', ok=False)                       # what it would do
        self.assertIn('Move api (Grok)', r.stdout); self.assertIn('Not moved', r.stderr)
        self.assertIn('Grok gets a transcript of the conversation, not its internal state', r.stdout)
        self.assertEqual(self.live('local'), {'api'})
        self.assertIn('Moved api to box', self.ds('move', 'api', '--to', 'box', '--yes').stdout)
        self.assertEqual(self.live('box'), {'api'}); self.assertEqual(self.live('local'), set()); self.assertIsNone(self.rec('local'))
        v = self.rec('box'); new = v['conversation_id']; uuid.UUID(new)
        self.assertEqual((v['agent'], v['cwd'], v['enabled']), ('grok', str(self.rhome / 'dev/api'), True)); self.assertNotEqual(new, gid)
        argv = [c for c in self.log('grok') if c[:1] != ['export']][-1]
        self.assertEqual(argv[:2], ['--session-id', new]); self.assertTrue(argv[2].startswith('dev-session move:'), argv)
        path = pathlib.Path(re.search(r'The conversation so far is in (\S+)\. Read', argv[2])[1])
        self.assertEqual(path.parent, self.rhome / '.local/share/dev-session/handoffs'); self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        text = path.read_text()
        for part in ('Remember PELICAN.', '- Bash: ls', 'Noted PELICAN.', 'moved this session from', 'Folder: %s' % (self.rhome / 'dev/api')):
            self.assertIn(part, text)
        self.assertEqual(self.grok_files(), grok)                                  # Grok's own files here were only read
        # A Grok conversation that was never saved starts fresh, without a transcript.
        self.ds('move', 'api', '--to', 'local', '--yes')
        v = self.rec('local'); self.assertEqual(v['agent'], 'grok')
        self.assertEqual([c for c in self.log('grok') if c[:1] != ['export']][-1], ['--session-id', v['conversation_id']])

    def test_not_from_inside_the_session(self):
        cid = self.start()
        pane = self.tmux('list-panes', '-t', '=api:', '-F', '#{pane_id}').stdout.strip()
        socket = self.tmux('display-message', '-p', '-t', '=api:', '#{socket_path}').stdout.strip()
        for extra in (dict(TMUX=socket + ',1,0', TMUX_PANE=pane), dict(DEV_SESSION_TAB='api')):       # a pane, and the Ctrl+B j popup
            r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False, env=dict(self.env, **extra))
            self.assertIn('You are in api', r.stderr); self.assert_not_moved(cid, r)

    def test_goes_back_when_claude_does_not_start_there(self):
        cid = self.start(); (self.rhome / 'claude-broken').touch()
        r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False)
        self.assertIn('was not moved', r.stderr); self.assertIn('dev-session api', r.stderr)
        self.assert_not_moved(cid, r); self.assertEqual(self.saved('box', cid), []); self.assertFalse(self.project('box').exists())
        self.assertIn('api', self.live('local')); wait_for(lambda: self.log('claude')[-1] == ['--resume', cid], what='resume')

    def test_failed_move_back_keeps_the_older_copy(self):
        cid = self.start(); self.ds('move', 'api', '--to', 'box', '--yes')
        with self.saved('box', cid)[0].open('a') as f: f.write('two\n')
        (self.home / 'claude-broken').touch()
        r = self.ds('move', 'api', '--to', 'local', '--yes', ok=False)
        self.assert_not_moved(cid, r, src='box', dst='local'); self.assertIn('dev-session api --machine box', r.stderr)
        self.assertEqual([f.read_text() for f in self.saved('local', cid)], ['one\n']); self.assertEqual(self.saved('box', cid)[0].read_text(), 'one\ntwo\n')

    def test_connection_lost_on_the_way(self):
        # Only part of the conversation arrives, and nobody hears the answer.
        cid = self.start(); fault = self.logs / 'ssh-fault'
        run = 'HOME="$REMOTE_HOME" TMUX_TMPDIR="$REMOTE_TMUX_TMPDIR" sh -c "${cmd[*]}" >/dev/null'
        fault.write_text('case "${cmd[*]}" in *"_move receive"*) head -c 300 | %s; exit 255;; esac\n' % run)
        r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False)
        self.assertIn('was not moved', r.stderr); self.assert_not_moved(cid, r); self.assertEqual(self.saved('box', cid), [])
        # The other machine can't be asked what happened.
        fault.write_text('case "${cmd[*]}" in *"_move receive"*|*"_move arrived"*) exit 255;; esac\n')
        r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False)
        self.assertIn('not known whether', r.stderr); self.assert_not_moved(cid, r, running=False)
        # It was started, and only the answer was lost.
        fault.write_text('case "${cmd[*]}" in *"_move receive"*) %s; exit 255;; esac\n' % run)
        self.ds('move', 'api', '--to', 'box', '--yes'); self.assert_moved(cid, 'local', 'box')


class MoveCode(Move):
    """dev-session move of a session in a Git worktree, dev/shop-wt-api on branch api of dev/shop. box and second have a clone of shop."""
    # The tests of Move itself don't run again here.
    for _t in [t for t in dir(Move) if t.startswith('test_')]: locals()[_t] = None
    del _t

    def setUp(self):
        super().setUp()
        shop = self.repo('shop')
        (shop / '.gitignore').write_text('.env\ntarget/\n')
        for f in ('gone', 'staged', 'both'): (shop / f).write_text('old\n')
        self.sh('git', 'add', '.', cwd=shop); self.sh('git', 'commit', '-qm', 'files', cwd=shop)
        for k in ('box', 'second'): self.sh('git', 'clone', '-q', str(shop), str(self.homes[k][2] / 'shop'))
        self.ds('api', '--claude', '--wt', '--folder', 'shop', '--detach'); self.wait_log('claude', 1)
        self.cid = self.record('api')['conversation_id']
        d = self.home / '.claude/projects' / re.sub('[^A-Za-z0-9]', '-', str(self.wt('local'))); d.mkdir(parents=True)
        (d / (self.cid + '.jsonl')).write_text('one\n')
        w = self.wt('local')
        (w / 'new commit').write_text('never pushed\n'); self.sh('git', 'add', '.', cwd=w); self.sh('git', 'commit', '-qm', 'not pushed', cwd=w)
        self.change(w)

    def change(self, w):
        """Every kind of uncommitted change, and ignored files."""
        (w / 'gone').unlink(); (w / 'staged').write_text('new\n'); (w / 'both').write_text('staged\n')
        self.sh('git', 'add', 'staged', 'both', cwd=w); (w / 'both').write_text('then changed\n')
        (w / 'sub dir').mkdir(); (w / 'sub dir/\u00fcntracked').write_bytes(bytes(range(256))); (w / 'run').write_text('#!/bin/sh\n'); (w / 'run').chmod(0o755)
        (w / 'link').symlink_to('run'); (w / '.env').write_text('SECRET=1\n'); (w / 'target').mkdir(); (w / 'target/out').write_text('built\n')

    def wt(self, where): return self.homes[where][2] / 'shop-wt-api'

    def g(self, where, *args, folder=None): return self.sh('git', *args, cwd=self.homes[where][2] / (folder or 'shop-wt-api'))

    def code(self, where):
        """Branch, commit, staged and unstaged changes, and the files Git doesn't ignore with their contents."""
        w = self.wt(where)
        names = self.g(where, 'ls-files', '-zco', '--exclude-standard').split('\0')
        files = {f: (os.readlink(str(w / f)) if (w / f).is_symlink() else (w / f).read_bytes(), (w / f).lstat().st_mode & 0o100)
                 for f in names if f and os.path.lexists(str(w / f))}
        return [self.g(where, *x) for x in (('branch', '--show-current'), ('rev-parse', 'HEAD'), ('diff', '--cached'), ('diff',), ('status', '--porcelain'))], files

    def everything(self, top):
        """Every file below a folder, with its contents. Not Git's index, whose file times Git may refresh."""
        out = {}
        for d, dirs, files in os.walk(str(top)):
            for f in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
                p = pathlib.Path(d, f)
                if f != 'index': out[str(p)] = os.readlink(str(p)) if p.is_symlink() else p.read_bytes()
        return out

    def state(self, where):
        """What a failed move must leave as it was."""
        home, _, dev = self.homes[where]
        trees = {str(p): self.sh('git', '-C', str(p), 'status', '--porcelain=v2', '--branch') for p in dev.iterdir() if (p / '.git').exists()}
        files = {k: v for k, v in self.everything(dev).items() if not re.search(r'/\.git/(objects|(worktrees/[^/]+/)?logs)/', k)}   # unused objects and Git's log of changes may stay
        return (trees, files, self.g(where, 'for-each-ref', folder='shop'), self.g(where, 'worktree', 'list', '--porcelain', folder='shop'),
                self.everything(home / '.claude/projects'), self.live(where), (self.rec(where) or {}).get('conversation_id'))

    def move(self, to, *args, ok=True): return self.ds('move', 'api', '--to', to, '--yes', *args, ok=ok)

    def assert_there(self, src, dst):
        self.assertEqual(self.live(dst), {'api'}); self.assertNotIn('api', self.live(src)); self.assertIsNone(self.rec(src))
        self.assertEqual((self.rec(dst)['cwd'], self.rec(dst)['conversation_id']), (str(self.wt(dst)), self.cid))
        self.assertEqual(self.log('claude')[-1], ['--resume', self.cid])

    def failed(self, text, to='box'):
        """A move that fails must leave both machines as they were, with the session running where it was."""
        before = self.state('local'), self.state(to)
        r = self.move(to, ok=False)
        self.assertNotEqual(r.returncode, 0, r.stdout); self.assertIn(text, r.stdout + r.stderr)
        self.assertEqual(self.state('local'), before[0]); self.assertEqual(self.state(to), before[1])
        return r

    def test_makes_the_worktree_with_commits_and_uncommitted_changes(self):
        code, files = self.code('local'), self.state('local')[1]
        out = self.move('box').stdout
        self.assertIn('(new worktree)', out); self.assertIn('with uncommitted changes', out); self.assertIn('not moved', out)
        self.assertIn('api is in a Git worktree, so its code moves too. To continue it in shop on box as that folder is, '
                      'without the code, add --conversation-only.', out)
        self.assert_there('local', 'box'); self.assertEqual(self.code('box'), code)
        for f in ('.env', 'target'): self.assertFalse((self.wt('box') / f).exists())
        self.assertEqual(self.state('local')[1], files)                            # the old folder stays as it was
        self.assertEqual(self.g('box', 'status', '--porcelain', folder='shop'), '')
        self.g('box', 'fsck', '--connectivity-only')

    def test_there_and_back_again(self):
        left = self.code('local'); self.move('box')
        w = self.wt('box'); (w / 'run').unlink(); (w / 'later').write_text('x'); self.g('box', 'add', '-A'); self.g('box', 'commit', '-q', '--amend', '-m', 'amended there')
        (w / 'both').write_text('more\n'); (w / '.env').write_text('THERE=1\n')
        code = self.code('box')
        out = self.move('local').stdout
        self.assert_there('box', 'local'); self.assertEqual(self.code('local'), code)
        self.assertEqual((self.wt('local') / '.env').read_text(), 'SECRET=1\n'); self.assertTrue((self.wt('local') / 'target/out').exists())
        ref = 'refs/dev-session/before-move/api'; self.assertIn(ref, out)           # what was here is kept
        self.assertEqual(self.g('local', 'show', ref + ':both'), 'then changed'); self.assertEqual(self.g('local', 'rev-parse', ref + '^'), left[0][1])
        self.move('box'); self.assert_there('local', 'box'); self.assertEqual(self.code('box'), code)

    def test_back_is_refused_if_the_old_folder_was_changed(self):
        self.move('box'); (self.wt('local') / 'run').write_text('changed here\n')
        before = self.state('local'), self.state('box')
        r = self.move('local', ok=False); self.assertIn('uncommitted changes', r.stderr)
        self.assertEqual((self.state('local'), self.state('box')), before)

    def test_between_two_other_machines_and_from_a_subfolder(self):
        code = self.code('local'); self.move('box')
        f = self.homes['box'][0] / '.local/share/dev-session/api.json'; v = json.loads(f.read_text())
        v['cwd'] += '/sub dir'; f.write_text(json.dumps(v))
        self.move('second')
        self.assertEqual(self.code('second'), code); self.assertEqual(self.rec('second')['cwd'], str(self.wt('second') / 'sub dir')); self.assertEqual(self.live('box'), set())

    def test_detached_head_and_a_branch_that_is_behind(self):
        self.g('box', 'branch', 'api', 'HEAD', folder='shop'); code = self.code('local')    # an older api is there already
        self.move('box'); self.assertEqual(self.code('box'), code)
        self.g('box', 'checkout', '-q', '--detach'); code = self.code('box')
        self.move('second'); self.assertEqual(self.code('second'), code); self.assertEqual(code[0][0], '')

    def test_project_folder_itself_moves_only_the_conversation(self):
        """Not a worktree: it continues in the folder there as that is, whatever its branch, changes or other sessions."""
        shop, there = self.dev / 'shop', self.rhome / 'dev/shop'
        self.sh('git', 'checkout', '-q', '-b', 'feature', cwd=there); (there / 'README').write_text('box edit\n'); (there / '.env').write_text('BOX=1\n')
        self.ds('bot', '--terminal', '--folder', 'shop', '--detach', '--machine', 'box')     # someone else works there
        self.ds('main', '--claude', '--folder', 'shop', '--detach'); self.wait_log('claude', 2)
        cid = self.record('main')['conversation_id']
        d = self.home / '.claude/projects' / re.sub('[^A-Za-z0-9]', '-', str(shop)); d.mkdir(parents=True); (d / (cid + '.jsonl')).write_text('main\n')
        (shop / 'README').write_text('changed\n'); (shop / 'more').write_text('x')
        self.sh('git', 'add', 'more', cwd=shop); self.sh('git', 'commit', '-qm', 'more', cwd=shop)
        branch, head = self.g('local', 'branch', '--show-current', folder='shop'), self.g('local', 'rev-parse', 'HEAD', folder='shop')
        local, box = self.state('local')[:2], self.state('box')[:2]
        r = self.ds('move', 'main', '--to', 'box', ok=False)                       # what it would do
        self.assertIn('Not moved', r.stderr)
        for text in ('code is NOT moved: main continues in that folder on box as it is there.', 'here:  branch %s (%s), with uncommitted changes' % (branch, head[:9]),
                     'there: branch feature (', 'Note: the uncommitted changes here stay here.', 'Note: bot is also working in %s on box.' % there):
            self.assertIn(text, r.stdout)
        r = self.ds('move', 'main', '--to', 'box', '--yes', '--with-code', ok=False)
        self.assertIn('not in a worktree, so only its conversation moves', r.stderr); self.assertIn('Leave out --with-code', r.stderr)
        self.ds('move', 'main', '--to', 'box', '--yes')
        self.assertEqual(self.state('box')[:2], box); self.assertEqual(self.state('local')[:2], local)     # no file changed on either
        v = self.rec('box', 'main')
        self.assertEqual((v['cwd'], v['conversation_id']), (str(there), cid)); self.assertEqual(self.log('claude')[-1], ['--resume', cid])
        self.assertEqual((self.rhome / '.claude/projects' / re.sub('[^A-Za-z0-9]', '-', str(there)) / (cid + '.jsonl')).read_text(), 'main\n')
        self.assertEqual(self.live('box'), {'main', 'bot'}); self.assertIsNone(self.rec('local', 'main'))

    def test_conversation_only_from_a_worktree(self):
        box = self.state('box')[:2]
        out = self.move('box', '--conversation-only').stdout
        self.assertIn('code is NOT moved: api continues in that folder on box as it is there.', out)
        self.assertIn('here:  branch api (', out); self.assertIn('there: branch ', out); self.assertNotIn('(new worktree)', out)
        self.assertEqual(self.state('box')[:2], box); self.assertFalse(self.wt('box').exists())
        v = self.rec('box')
        self.assertEqual((v['cwd'], v['conversation_id']), (str(self.rhome / 'dev/shop'), self.cid)); self.assertEqual(self.log('claude')[-1], ['--resume', self.cid])

    def test_asks_whether_the_code_goes_along(self):
        _, master, screen = self.start_tty('move', 'api', '--to', 'box', '--detach')
        wait_for(lambda: 'Choose 1 or 2' in screen(), what='question')
        for text in ('api is in a Git worktree of shop, on branch api. On box, continue it',
                     '1) in shop, as that folder is there: only the conversation moves',
                     '2) in shop-wt-api, with branch api, its commits and uncommitted changes'):
            self.assertIn(text, screen())
        self.key(master, '3\r'); wait_for(lambda: 'Type 1 or 2' in screen(), what='again')
        self.key(master, '1\r'); wait_for(lambda: '[y/N]' in screen(), what='confirmation')
        self.assertIn('code is NOT moved', screen()); self.assertEqual(self.live('local'), {'api'})
        self.key(master, 'y\r'); wait_for(lambda: 'Open it with' in screen(), what='end of the move', timeout=30)
        self.assertEqual(self.rec('box')['cwd'], str(self.rhome / 'dev/shop')); self.assertFalse(self.wt('box').exists())

    def box_worktree(self):
        """Branch api in a worktree on box, from before the session's last commit, with nothing changed."""
        self.sh('git', 'worktree', 'add', '-q', '-b', 'api', str(self.wt('box')), cwd=self.rhome / 'dev/shop')

    def test_untracked_files_there_stay_unless_one_would_be_overwritten(self):
        self.box_worktree(); w = self.wt('box')
        (w / 'notes.txt').write_text('mine\n'); (w / '.env').write_text('BOX=1\n')
        (w / 'new commit').write_text('theirs\n'); (w / 'sub dir').write_text('a file, where a folder comes\n')
        r = self.failed('files that Git does not track there, with the same names as files api brings: new commit, sub dir.')
        self.assertIn('dev-session move api --to box --conversation-only', r.stderr)
        (w / 'new commit').unlink(); (w / 'sub dir').unlink()
        repair = self.break_git('update-ref', self.rhome); self.failed(''); repair()       # a failed move puts them back too
        code = self.code('local')
        out = self.move('box').stdout
        self.assertIn('files there that Git does not track stay as they are', out); self.assert_there('local', 'box')
        self.assertEqual(((w / 'notes.txt').read_text(), (w / '.env').read_text()), ('mine\n', 'BOX=1\n'))
        got = self.code('box')
        self.assertEqual(got[0][:4], code[0][:4]); self.assertIn('?? notes.txt', got[0][4])
        self.assertEqual({k: v for k, v in got[1].items() if k != 'notes.txt'}, code[1])

    def test_refusals_say_why_and_what_works(self):
        self.box_worktree()
        self.ds('bot', '--terminal', '--folder', 'shop-wt-api', '--detach', '--machine', 'box')
        r = self.failed('Session bot is open in %s on ' % self.wt('box'))
        for text in ('Moving the code of api there would change the files under it.', 'Or continue api there as the folder is, without its code:\n'
                     '  dev-session move api --to box --conversation-only', 'Or close bot first: dev-session stop bot --machine box'):
            self.assertIn(text, r.stderr)
        self.assertNotIn('worktree of its own', r.stderr)                         # it is in that one already
        self.ds('bot2', '--terminal', '--folder', 'shop', '--detach', '--machine', 'box')
        r = self.ds('move', 'api', '--to', 'box', '--yes', '--folder', 'shop', '--with-code', ok=False)
        for text in ('Session bot2 is open in %s on ' % (self.rhome / 'dev/shop'), 'Or give api a worktree of its own there:\n  dev-session move api --to box --folder shop-wt-api',
                     '  dev-session move api --to box --folder shop --conversation-only', 'dev-session stop bot2 --machine box'):
            self.assertIn(text, r.stderr)
        self.assertEqual(self.live('local'), {'api'})
        r = self.ds('move', 'api', '--to', 'box', '--yes', '--folder', '/elsewhere/nowhere', '--conversation-only', ok=False)
        self.assertIn('Only the conversation moves, so the project has to be there', r.stderr); self.assertIn('dev-session move api --to box --folder DIR', r.stderr)

    def test_grok_session_moves_with_its_code(self):
        self.ds('g', '--grok', '--wt', '--folder', 'shop', '--detach'); self.wait_log('grok', 1)
        w = self.dev / 'shop-wt-g'; (w / 'README').write_text('uncommitted\n')
        out = self.ds('move', 'g', '--to', 'box', '--yes').stdout
        self.assertIn('Move g (Grok)', out); self.assertIn('code g at', out)
        there = self.rhome / 'dev/shop-wt-g'
        self.assertEqual((there / 'README').read_text(), 'uncommitted\n'); self.assertEqual(self.g('box', 'branch', '--show-current', folder='shop-wt-g'), 'g')
        v = self.rec('box', 'g'); self.assertEqual((v['agent'], v['cwd']), ('grok', str(there)))
        self.assertEqual(self.log('grok')[-1], ['--session-id', v['conversation_id']]); self.assertEqual(self.live('box'), {'g'})
        self.ds('move', 'g', '--to', 'local', '--yes')                             # back over the code it left, with another conversation ID
        self.assertEqual(self.live('local'), {'api', 'g'}); self.assertEqual((w / 'README').read_text(), 'uncommitted\n')

    def test_pi_session_moves_with_its_code_and_back(self):
        self.ds('p', '--pi', '--wt', '--folder', 'shop', '--detach'); self.wait_log('pi', 1)
        cid, w = self.record('p')['conversation_id'], self.dev / 'shop-wt-p'
        first = pi_write(self.home, w, cid, *pi_talk('PELICAN.')); before = first.read_bytes()
        (w / 'README').write_text('uncommitted\n')
        out = self.ds('move', 'p', '--to', 'box', '--yes').stdout
        self.assertIn('code p at', out); self.assertIn('Pi continues a full copy of the conversation there', out)
        there = self.rhome / 'dev/shop-wt-p'; v = self.rec('box', 'p')
        self.assertEqual((there / 'README').read_text(), 'uncommitted\n'); self.assertEqual((v['agent'], v['cwd']), ('pi', str(there)))
        copy, = pi_files(self.rhome, v['conversation_id'])
        self.assertEqual(json.loads(copy.read_text().splitlines()[0])['cwd'], str(there)); self.assertIn('PELICAN.', copy.read_text())
        (there / 'README').write_text('changed there\n')
        self.ds('move', 'p', '--to', 'local', '--yes')
        back = self.record('p'); self.assertEqual(back['cwd'], str(w)); self.assertEqual((w / 'README').read_text(), 'changed there\n')
        self.assertEqual(len({cid, v['conversation_id'], back['conversation_id']}), 3); self.assertEqual(first.read_bytes(), before)
        self.assertIn('PELICAN.', pi_files(self.home, back['conversation_id'])[0].read_text())

    def test_codex_session_moves_with_its_code_and_back(self):
        self.ds('x', '--codex', '--wt', '--folder', 'shop', '--detach'); w = self.dev / 'shop-wt-x'
        cid = Codex.cid(self, 'x'); codex_write(self.home, cid, *codex_talk('PELICAN.')); (w / 'README').write_text('uncommitted\n')
        out = self.ds('move', 'x', '--to', 'box', '--yes').stdout
        self.assertIn('code x at', out); self.assertIn('Codex gets a transcript', out)
        there = self.rhome / 'dev/shop-wt-x'; Codex.cid(self, 'x', self.rhome / '.local/share/dev-session')
        self.assertEqual((there / 'README').read_text(), 'uncommitted\n'); (there / 'README').write_text('changed there\n')
        self.ds('move', 'x', '--to', 'local', '--yes')                             # into the worktree it left
        self.assertEqual(self.record('x')['cwd'], str(w)); self.assertEqual((w / 'README').read_text(), 'changed there\n')

    def test_agy_session_moves_with_its_code_and_back(self):
        self.ds('x', '--agy', '--wt', '--folder', 'shop', '--detach'); w = self.dev / 'shop-wt-x'; self.wait_log('agy', 1)
        cid = self.record('x')['conversation_id']; agy_write(self.home, cid, *agy_talk('PELICAN.')); (w / 'README').write_text('uncommitted\n')
        out = self.ds('move', 'x', '--to', 'box', '--yes').stdout
        self.assertIn('code x at', out); self.assertIn('Antigravity gets a transcript', out)
        there = self.rhome / 'dev/shop-wt-x'; self.assertEqual(self.rec('box', 'x')['cwd'], str(there))
        self.assertEqual((there / 'README').read_text(), 'uncommitted\n'); (there / 'README').write_text('changed there\n')
        self.ds('move', 'x', '--to', 'local', '--yes')                             # into the worktree it left
        self.assertEqual(self.record('x')['cwd'], str(w)); self.assertEqual((w / 'README').read_text(), 'changed there\n')

    def test_other_worktrees_inside_the_folder_stay(self):
        self.g('local', 'worktree', 'add', '-q', '-b', 'inner', str(self.wt('local') / 'trees/inner'))
        self.move('box'); self.assert_there('local', 'box'); self.assertFalse((self.wt('box') / 'trees').exists())
        self.assertTrue((self.wt('local') / 'trees/inner/README').exists())

    def test_refused_before_it_is_closed(self):
        pane = self.tmux('list-panes', '-t', '=api:', '-F', '#{pane_pid}').stdout
        shop, w = self.rhome / 'dev/shop', self.wt('box')
        def refused(text, to='box'):
            self.failed(text, to); self.assertEqual(self.tmux('list-panes', '-t', '=api:', '-F', '#{pane_pid}').stdout, pane)      # never closed
        self.sh('git', 'worktree', 'add', '-q', '-b', 'api', str(self.rhome / 'dev/elsewhere'), cwd=shop); refused('already checked out')
        self.sh('git', 'worktree', 'move', str(self.rhome / 'dev/elsewhere'), str(w), cwd=shop)
        (w / 'README').write_text('theirs\n'); refused('uncommitted changes')
        self.sh('git', 'commit', '-qam', 'theirs', cwd=w); refused('has commits that this one does not')
        self.sh('git', 'checkout', '-q', '-b', 'other', cwd=w); refused('is on branch other, and api is on branch api')
        self.sh('git', 'worktree', 'remove', '--force', str(w), cwd=shop); w.mkdir(); (w / 'x').write_text('x'); refused('something else')
        merge = pathlib.Path(self.g('local', 'rev-parse', '--path-format=absolute', '--git-path', 'MERGE_HEAD'))
        merge.write_text(self.g('local', 'rev-parse', 'HEAD') + '\n'); r = self.move('second', ok=False); self.assertIn('not finished', r.stderr); merge.unlink()
        (self.home2 / 'dev/shop').rename(self.home2 / 'shop-away')
        r = self.move('second', ok=False); self.assertIn('Clone it there once', r.stderr); self.assertIn('api', self.live('local'))

    def break_git(self, word, home):
        """The next git command with this word, on the machine with this home, does its work and then fails."""
        real, stub, hit = shutil.which('git', path=self.env['PATH']), self.tmp / 'stubs/git', self.logs / 'git-failed'
        stub.write_text('#!/bin/bash\nif [ "$HOME" = "%s" ] && [ ! -e "%s" ]; then for x in "$@"; do if [ "$x" = "%s" ]; then\n'
                        '  touch "%s"; %s "$@" >/dev/null 2>&1; echo "broken on purpose" >&2; exit 1; fi; done; fi\nexec %s "$@"\n' % (home, hit, word, hit, real, real))
        stub.chmod(0o755)
        def repair(): stub.unlink(); self.assertTrue(hit.exists(), 'git %s was not used' % word); hit.unlink()
        return repair

    def test_failure_at_every_step_leaves_both_machines_as_they_were(self):
        fault, run = self.logs / 'ssh-fault', 'HOME="$REMOTE_HOME" TMUX_TMPDIR="$REMOTE_TMUX_TMPDIR" sh -c "${cmd[*]}"'
        broken = self.rhome / 'claude-broken'
        def ssh(text): fault.write_text(text); return fault.unlink
        def claude(): broken.touch(); return broken.unlink
        for step, start in (('look', lambda: self.break_git('rev-list', self.home)),
                            ('check', lambda: ssh('case "${cmd[*]}" in *"_move check"*) exit 255;; esac\n')),
                            ('send', lambda: self.break_git('pack-objects', self.home)),
                            ('cut off', lambda: ssh('case "${cmd[*]}" in *"_move receive"*) head -c 900 | %s >/dev/null; exit 255;; esac\n' % run)),
                            *((w, lambda w=w: self.break_git(w, self.rhome)) for w in ('index-pack', 'update-ref', 'add', '-u', 'update-index')),
                            ('claude', claude)):
            with self.subTest(step):
                repair = start(); r = self.failed(''); repair()
                self.assertNotIn('could be taken back', r.stderr)
        self.move('box'); self.assert_there('local', 'box')                        # and then it works

    def test_failed_move_into_an_existing_folder(self):
        """Coming back over the folder it left: everything there is put back too."""
        self.move('box'); w = self.wt('box')
        (w / 'run').unlink(); (w / 'later').write_text('x'); self.g('box', 'add', '-A'); self.g('box', 'commit', '-qm', 'later')
        broken = self.home / 'claude-broken'
        def claude(): broken.touch(); return broken.unlink
        before = self.state('local'), self.state('box')
        for step, start in (*((x, lambda x=x: self.break_git(x, self.home)) for x in ('index-pack', 'update-ref', 'read-tree', '-u')), ('claude', claude)):
            with self.subTest(step):
                repair = start(); r = self.move('local', ok=False); repair()
                self.assertIn('running on box again', r.stderr); self.assertNotIn('could be taken back', r.stderr)
                self.assertEqual(self.state('local'), before[0], r.stderr); self.assertEqual(self.state('box'), before[1], r.stderr)
        self.move('local'); self.assert_there('box', 'local')


def pi_files(home, cid):
    return sorted((home / '.pi/agent/sessions').glob('*/*_%s.jsonl' % cid))

def pi_write(home, cwd, cid, *entries, folder=None):
    """pi's saved conversation: the header, then entries. One without an id gets one, below the entry before it."""
    last, lines = None, [json.dumps(dict(type='session', version=3, id=cid, cwd=str(cwd)))]
    for i, e in enumerate(entries):
        if isinstance(e, dict):
            e = dict(dict(id='e%d' % i, parentId=last), **e); last = e['id']; e = json.dumps(e)
        lines.append(e)
    d = folder or home / '.pi/agent/sessions' / ('--%s--' % str(cwd)[1:].replace('/', '-')); d.mkdir(parents=True, exist_ok=True)
    f = d / ('2026-01-01T00-00-00-000Z_%s.jsonl' % cid); f.write_text('\n'.join(lines) + '\n')
    return f

def pi_msg(role, *blocks, **kw):
    return dict(type='message', message=dict(role=role, content=[dict(type='text', text=b) if isinstance(b, str) else b for b in blocks], **kw))

def pi_talk(word):
    return (pi_msg('system', 'SYSTEM PROMPT'), pi_msg('user', 'Remember %s' % word),
            pi_msg('assistant', dict(type='thinking', thinking='SECRET THOUGHT'), dict(type='toolCall', id='c1', name='bash', arguments=dict(command='echo hi'))),
            pi_msg('toolResult', 'hi\nmore', toolCallId='c1', toolName='bash', isError=False), pi_msg('assistant', 'Noted %s' % word))


class Pi(Env):
    """Pi as an agent: start, resume, where its conversations are, and how they are read."""
    def start(self, *args):
        self.ds('p', '--pi', *args, '--detach')
        self.wait_log('pi', 1)
        return self.record('p')['conversation_id']

    def restart(self, env=None):
        """Stop and start: the arguments pi gets."""
        count = len(self.log('pi')); self.ds('stop', 'p', '--yes'); self.ds('p', '--detach', env=env)
        return self.wait_log('pi', count + 1)[-1]

    def turns(self, cid, agent='pi', **env):
        code = ('import importlib.machinery as m, importlib.util as u, json, sys; l = m.SourceFileLoader("ds", sys.argv[1]);'
                's = u.module_from_spec(u.spec_from_loader("ds", l)); l.exec_module(s); print(json.dumps(s.AGENTS[sys.argv[3]].turns(sys.argv[2])))')
        return json.loads(Pi.run_python(self, code, str(BIN), cid, agent, **env))

    def run_python(self, code, *args, **env):
        return subprocess.run([sys.executable, '-B', '-c', code, *args], env=dict(self.env, **env), check=True, capture_output=True, text=True).stdout

    def test_start_stop_and_resume(self):
        cid = self.start('--folder', 'my project'); uuid.UUID(cid)
        self.assertEqual(self.log('pi'), [['--name', 'p', '--session-id', cid]])
        self.assertEqual(self.restart(), ['--name', 'p', '--session-id', cid])       # never used: nothing saved
        self.assertEqual(pi_files(self.home, cid), [])
        f = pi_write(self.home, self.dev / 'my project', cid, *pi_talk('PELICAN.')); before = f.read_bytes()
        self.assertEqual(self.restart(), ['--session', str(f)])
        wait_for(lambda: (self.logs / 'pi-ready').read_text().split() == [cid] * 3, what='pi opened the conversation')
        self.assertEqual(f.read_bytes(), before)

    def test_restored_after_a_reboot(self):
        cid = self.start(); f = pi_write(self.home, self.dev / 'p', cid, *pi_talk('PELICAN.'))
        self.kill_server(); self.ds('restore')
        wait_for(lambda: 'Pi was stopped by a reboot' in self.tmux('capture-pane', '-p', '-t', '=p:').stdout, what='placeholder')
        self.assertEqual(len(self.log('pi')), 1)
        self.ds('p', '--detach'); self.assertEqual(self.wait_log('pi', 2)[-1], ['--session', str(f)])

    def test_other_places_for_conversations(self):
        cid = self.start(); self.assertEqual(self.restart()[0], '--name'); work = self.dev / 'p'
        own = self.tmp / 'own sessions'; f = pi_write(self.home, work, cid, *pi_talk('ONE.'), folder=own)
        self.assertEqual(self.restart(dict(self.env, PI_CODING_AGENT_SESSION_DIR=str(own))), ['--session', str(f)])
        (self.home / '.pi/agent').mkdir(parents=True, exist_ok=True); settings = self.home / '.pi/agent/settings.json'
        settings.write_text('not json'); self.assertEqual(self.restart()[0], '--name')
        settings.write_text(json.dumps(dict(sessionDir=str(own)))); self.assertEqual(self.restart(), ['--session', str(f)])
        settings.unlink(); rel = pi_write(self.home, work, cid, *pi_talk('TWO.'), folder=work / '.pi/talks')
        (work / '.pi/settings.json').write_text(json.dumps(dict(sessionDir='.pi/talks'))); self.assertEqual(self.restart(), ['--session', str(rel)])
        (work / '.pi/settings.json').unlink(); agent = self.tmp / 'pi-home'
        f = pi_write(self.home, work, cid, *pi_talk('THREE.'), folder=agent / 'sessions/--x--')
        self.assertEqual(self.restart(dict(self.env, PI_CODING_AGENT_DIR=str(agent))), ['--session', str(f)])

    def test_a_file_pi_cannot_open_does_not_count(self):
        cid = self.start(); f = pi_write(self.home, self.dev / 'p', cid, *pi_talk('PELICAN.'))
        f.write_text('broken\n'); self.assertEqual(self.restart(), ['--name', 'p', '--session-id', cid])
        f.write_text(''); self.assertEqual(self.restart(), ['--name', 'p', '--session-id', cid])

    def test_adopt_and_set_id(self):
        self.tmux('new-session', '-d', '-s', 'old', '-c', str(self.dev)); self.ds('adopt', 'old', '--pi'); self.ds('stop', 'old', '--yes')
        self.assertIn('No Pi conversation ID', self.ds('old', '--detach', ok=False).stderr)
        f = pi_write(self.home, self.dev, 'my-talk', *pi_talk('PELICAN.'))
        self.ds('set-id', 'old', '--id', 'my-talk'); self.ds('old', '--detach')
        self.assertEqual(self.wait_log('pi', 1)[-1], ['--session', str(f)])

    def test_doctor_finds_pi_where_its_installer_puts_it(self):
        self.assertRegex(self.ds('doctor').stdout, r'(?m)^pi +%s$' % re.escape(str(self.tmp / 'stubs/pi')))
        bin_ = self.home / '.pi/agent/bin'; bin_.mkdir(parents=True); shutil.move(str(self.tmp / 'stubs/pi'), str(bin_ / 'pi'))
        path = os.pathsep.join(d for d in self.env['PATH'].split(os.pathsep) if not os.access(os.path.join(d, 'pi'), os.X_OK))
        env = dict(self.env, PATH=path)
        self.assertRegex(self.ds('doctor', env=env).stdout, r'(?m)^pi +%s$' % re.escape(str(bin_ / 'pi')))
        # A tmux server from before pi was installed doesn't have that folder on its PATH.
        subprocess.run(['tmux', 'new-session', '-d', '-s', 'old'], env=env, check=True, cwd=self.home)
        self.ds('p', '--pi', '--detach', env=env); self.wait_log('pi', 1); self.assertIn('p', self.sessions())

    def test_turns_follow_the_active_branch(self):
        cid = str(uuid.uuid4())
        pi_write(self.home, self.dev, cid,
                 dict(type='model_change', modelId='m'), pi_msg('system', 'SYSTEM PROMPT'), pi_msg('user', 'First.'),
                 dict(pi_msg('assistant', 'Fork here.'), id='here'),
                 pi_msg('user', 'ABANDONED.'), pi_msg('assistant', 'ABANDONED TOO.'),
                 dict(type='branch_summary', parentId='here', fromId='e5', summary='We tried otters.'),
                 pi_msg('user', '<skill name="tidy" location="/x">\nSKILL TEXT\n</skill>\n\nthe desk'),
                 '{broken', '[1]', '"text"',
                 pi_msg('assistant', dict(type='thinking', thinking='SECRET'), 'Working.', dict(type='toolCall', id='c1', name='bash', arguments=dict(command='ls')),
                        dict(type='toolCall', id='c2', name='read', arguments=dict(path='notes.txt'))),
                 pi_msg('toolResult', 'No such file', toolCallId='c2', isError=True), pi_msg('toolResult', 'a\nb', toolCallId='c1'),
                 dict(type='compaction', summary='COMPACTED', firstKeptEntryId='here'),
                 dict(type='message', message=dict(role='bashExecution', command='make', output='done\n', exitCode=0)),
                 dict(type='message', message=dict(role='bashExecution', command='hidden', output='x', exitCode=0, excludeFromContext=True)),
                 dict(type='custom_message', customType='x', content='INJECTED'), dict(type='unheard_of', what=1),
                 dict(type='message', message=dict(role='user', content='Plain text.')), dict(type='label', targetId='here', label='x'))
        self.assertEqual(self.turns(cid), [
            dict(role='user', text='First.'),
            dict(role='assistant', text='Fork here.\n\n(Summary of another branch of the conversation) We tried otters.'),
            dict(role='user', text='/skill:tidy the desk'), dict(role='assistant', text='Working.'),
            dict(role='tools', text='bash: ls → a\nread: notes.txt → error: No such file\n!: make → done'),
            dict(role='user', text='Plain text.')])

    def test_turns_of_broken_and_old_files(self):
        one, two, three = (str(uuid.uuid4()) for _ in range(3))
        f = pi_write(self.home, self.dev, one, *(pi_msg('user' if i % 2 else 'assistant', 'turn %d' % i) for i in range(6)))
        lines = f.read_text().splitlines(); lines[3] = lines[3][:20]; f.write_text('\n'.join(lines))        # a line that was cut off
        self.assertEqual([t['text'] for t in self.turns(one)], ['turn 0', 'turn 1\n\nturn 3', 'turn 4', 'turn 5'])
        d = f.parent / ('x_%s.jsonl' % two)                                           # from before pi had branches
        d.write_text('\n'.join(json.dumps(x) for x in (dict(type='session', id=two), dict(type='message', message=dict(role='user', content='Hi')),
                                                        dict(type='message', message=dict(role='assistant', content=[dict(type='text', text='Hello')])))))
        self.assertEqual([t['text'] for t in self.turns(two)], ['Hi', 'Hello'])
        pi_write(self.home, self.dev, three, dict(pi_msg('user', 'loop'), id='a', parentId='b'), dict(pi_msg('assistant', 'pool'), id='b', parentId='a'))
        self.assertEqual([t['text'] for t in self.turns(three)], ['loop', 'pool'])      # entries that name each other
        self.assertIsNone(self.turns(str(uuid.uuid4())))

    def test_our_own_command_is_shown_as_typed(self):
        text = (ROOT / 'skills/dev-session/SKILL.md').read_text().split('---\n', 2)[2].replace('$ARGUMENTS', 'switch-agent grok')
        cid = str(uuid.uuid4()); pi_write(self.home, self.dev, cid, pi_msg('user', text))
        self.assertEqual(self.turns(cid), [dict(role='user', text='/dev-session switch-agent grok')])


class PiSwitch(SwitchAgent):
    """switch-agent with Pi, in every direction."""
    for _t in [t for t in dir(SwitchAgent) if t.startswith('test_')]: locals()[_t] = None      # those don't run again here
    del _t

    def switched(self, agent, count):
        self.ds('switch-agent', agent, 'work')
        return wait_for(lambda: len(self.calls(agent)) >= count and self.calls(agent), what=agent)[-1]

    def pi_file(self): return pi_files(self.home, self.record('work')['conversation_id'])[0]

    def add(self, f, *messages):
        with f.open('a') as x:
            for m in messages:
                last = json.loads(f.read_text().splitlines()[-1])['id']
                x.write(json.dumps(dict(m, id=uuid.uuid4().hex[:8], parentId=last)) + '\n'); x.flush()

    def test_claude_to_pi_and_back_and_again(self):
        cid = self.start_claude(); self.claude_said(cid, ('user', 'Remember PELICAN.'), ('assistant', 'Noted.'))
        argv = self.switched('pi', 1); pid = self.record('work')['conversation_id']
        self.assertEqual(argv[:5], ['--name', 'work', '--session-id', pid, '--'])
        text = self.handoff(argv); self.assertIn('from Claude Code to Pi', text); self.assertIn('Remember PELICAN.', text)
        wait_for(lambda: pi_files(self.home, pid), what='the first message saved')
        self.add(self.pi_file(), pi_msg('assistant', 'Summary.'), pi_msg('user', 'Now OTTER.'),
                 pi_msg('assistant', dict(type='toolCall', id='1', name='edit', arguments=dict(path='notes.txt'))), pi_msg('toolResult', 'ok', toolCallId='1'))
        f = self.pi_file(); before = f.read_bytes()
        argv = self.switched('claude', 2); self.assertEqual(argv[:2], ['--resume', cid])
        text = self.handoff(argv); self.assertIn('Now OTTER.', text); self.assertIn('- edit: notes.txt → ok', text)
        for old in ('Remember PELICAN.', 'taking over'): self.assertNotIn(old, text)
        self.assertEqual(f.read_bytes(), before)                            # only read
        self.claude_said(cid, ('user', 'Remember PELICAN.'), ('assistant', 'Noted.'), ('user', '%s back' % self.HANDOFF), ('assistant', 'And HERON.'))
        argv = self.switched('pi', 2); self.assertEqual(argv[:3], ['--session', str(f), '--'])         # its own conversation
        text = self.handoff(argv); self.assertIn('And HERON.', text); self.assertNotIn('OTTER', text)

    def test_grok_to_pi_and_back(self):
        self.ds('work', '--grok', '--detach'); self.wait_log('grok', 1); gid = self.record('work')['conversation_id']
        self.grok_said(gid, '## User\n\nRemember KITE.\n')
        self.assertIn('Remember KITE.', self.handoff(self.switched('pi', 1)))
        pid = self.record('work')['conversation_id']; wait_for(lambda: pi_files(self.home, pid), what='the first message saved')
        self.add(self.pi_file(), pi_msg('assistant', 'Saw KITE, and a WREN.'))
        argv = self.switched('grok', 2); self.assertEqual(argv[:2], ['--resume', gid]); self.assertIn('a WREN.', self.handoff(argv))

    def test_waits_for_the_last_lines(self):
        self.ds('work', '--pi', '--detach'); cid = self.record('work')['conversation_id']
        wait_for(lambda: (self.logs / 'pi-ready').exists(), what='pi')
        pi_write(self.home, self.dev / 'work', cid, pi_msg('user', 'Remember KITE.')); self.ds('stop', 'work', '--yes'); self.ds('work', '--detach')
        wait_for(lambda: len((self.logs / 'pi-ready').read_text().split()) >= 2, what='pi again'); (self.logs / 'pi-last-words').touch()
        self.assertIn('Last words.', self.handoff(self.switched('claude', 1)))

    def test_pi_that_does_not_start_puts_the_old_one_back(self):
        cid = self.start_claude(); self.claude_said(cid, ('user', 'x')); before = self.record('work'); (self.logs / 'pi-fails').touch()
        self.env['DEV_SESSION_HANDOFF_SECONDS'] = '30'                       # it ends as soon as the agent stops; a busy computer needs longer
        self.assertIn('Pi stopped as soon as it started', self.ds('switch-agent', 'pi', 'work', ok=False).stderr)
        self.assertEqual(self.record('work'), before)


class PiMove(Move):
    """move of a Pi session: pi forks the copy into the folder there, under a new ID."""
    for _t in [t for t in dir(Move) if t.startswith('test_')]: locals()[_t] = None             # those don't run again here
    del _t

    def begin(self, folder='api', save=True):
        for k in self.homes: (self.homes[k][2] / folder).mkdir()
        self.ds('api', '--pi', '--folder', folder, '--detach'); self.wait_log('pi', 1)
        cid = self.rec('local')['conversation_id']
        if save: pi_write(self.home, self.dev / folder, cid, *pi_talk('PELICAN.'))
        return cid

    def test_there_and_back_in_a_folder_with_spaces(self):
        cid = self.begin('my project'); first, = pi_files(self.home, cid); before = first.read_bytes()
        out = self.ds('move', 'api', '--to', 'box', ok=False).stdout
        self.assertIn('Note: Pi continues a full copy of the conversation there', out); self.assertNotIn('transcript', out)
        self.ds('move', 'api', '--to', 'box', '--yes')
        v = self.rec('box'); new = v['conversation_id']; self.assertNotEqual(new, cid)
        self.assertEqual((v['agent'], v['cwd'], self.live('box'), self.live('local'), self.rec('local')), ('pi', str(self.rhome / 'dev/my project'), {'api'}, set(), None))
        copy, = pi_files(self.rhome, new); self.assertEqual(self.wait_log('pi', 3)[-1], ['--session', str(copy)])
        head, *rest = copy.read_text().splitlines()
        self.assertEqual((json.loads(head)['id'], json.loads(head)['cwd']), (new, v['cwd'])); self.assertEqual(rest, before.decode().splitlines()[1:])
        with copy.open('a') as f: f.write(json.dumps(dict(pi_msg('user', 'And OTTER.'), id='late', parentId='e4')) + '\n')
        self.ds('move', 'api', '--to', 'local', '--yes')
        v = self.rec('local'); back, = pi_files(self.home, v['conversation_id'])
        self.assertEqual(len({cid, new, v['conversation_id']}), 3); self.assertIn('And OTTER.', back.read_text()); self.assertIn('PELICAN.', back.read_text())
        self.assertEqual(json.loads(back.read_text().splitlines()[0])['cwd'], str(self.dev / 'my project'))
        self.assertEqual(first.read_bytes(), before)                        # the older one is still there as it was
        self.ds('stop', 'api', '--yes'); count = len(self.log('pi')); self.ds('api', '--detach')
        self.assertEqual(self.wait_log('pi', count + 1)[-1], ['--session', str(back)])

    def test_never_saved_conversation_starts_fresh_there(self):
        self.begin(save=False)
        self.assertIn('no saved conversation was found, so Pi starts a new one', self.ds('move', 'api', '--to', 'box', '--yes').stdout)
        self.assertEqual(self.wait_log('pi', 2)[-1], ['--name', 'api', '--session-id', self.rec('box')['conversation_id']])

    def test_waits_for_the_last_lines(self):
        # pi hides its arguments, so that it has ended shows only in its process.
        self.begin(); self.ds('stop', 'api', '--yes'); self.ds('api', '--detach')
        wait_for(lambda: len((self.logs / 'pi-ready').read_text().split()) >= 2, what='pi')
        (self.logs / 'pi-last-words').touch()
        self.ds('move', 'api', '--to', 'box', '--yes')
        self.assertIn('Last words.', pi_files(self.rhome, self.rec('box')['conversation_id'])[0].read_text())

    def test_goes_back_when_pi_does_not_work_there(self):
        cid = self.begin(); (self.rhome / 'pi-broken').touch()
        r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False)
        self.assertIn('pi could not copy the conversation: pi is broken', r.stderr); self.assert_not_moved(cid, r)
        self.assertEqual(list((self.rhome / '.pi').glob('**/*.jsonl')), [])

    def test_copy_is_taken_back_when_pi_stops_after_it(self):
        cid = self.begin(); stub = self.tmp / 'stubs/pi'
        stub.write_text(stub.read_text().replace("signal.signal(signal.SIGHUP, close)", "os.environ['HOME'].endswith('rhome') and sys.exit(1)\nsignal.signal(signal.SIGHUP, close)"))
        r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False)
        self.assertIn('Pi stopped right after it was started', r.stderr); self.assert_not_moved(cid, r)
        self.assertEqual(list((self.rhome / '.pi').glob('**/*.jsonl')), []); self.assertTrue(pi_files(self.home, cid))


def codex_files(home, cid):
    return sorted((home / '.codex/sessions').glob('*/*/*/rollout-*-%s.jsonl' % cid))

def codex_write(home, cid, *items):
    """A saved conversation as the stub reads it: each item in a turn of its own, as the app server gives them."""
    d = home / '.codex/sessions/2026/01/02'; d.mkdir(parents=True, exist_ok=True)
    f = d / ('rollout-2026-01-02T00-00-00-%s.jsonl' % cid)
    old = f.read_text() if f.exists() else json.dumps(dict(type='session_meta')) + '\n'
    f.write_text(old + ''.join(json.dumps(dict(items=[dict(id='i%d' % i, **x)])) + '\n' for i, x in enumerate(items)))
    return f

def codex_user(text): return dict(type='userMessage', content=[dict(type='text', text=text, text_elements=[])])
def codex_says(text): return dict(type='agentMessage', text=text)
def codex_ran(command, output, code=0, **kw):
    return dict(type='commandExecution', command=shlex.join(['/bin/zsh', '-lc', command]), aggregatedOutput=output, exitCode=code, **kw)

def codex_talk(word):
    return codex_user('Remember %s' % word), dict(type='reasoning', summary=['SECRET THOUGHT'], content=[]), codex_ran('echo hi', 'hi\nmore'), codex_says('Noted %s' % word)

FRESH = ['--no-daemon']                                  # how codex is started, without a message
def resumed(cid): return ['resume', cid, '--no-daemon']


class Codex(Env):
    """Codex as an agent. It chooses the ID of a conversation itself, so dev-session finds out which one its process has."""
    def cid(self, name='c', data=None):
        """The conversation ID, once it is recorded."""
        f = (data or self.data) / (name + '.json')
        return wait_for(lambda: f.exists() and json.loads(f.read_text())['conversation_id'], what='the conversation ID of %s' % name)

    def ready(self, count=1):
        return wait_for(lambda: (self.logs / 'codex-ready').exists() and len((self.logs / 'codex-ready').read_text().split()) >= count
                        and (self.logs / 'codex-ready').read_text().split(), what='codex %d' % count)

    def start(self, *args):
        self.ds('c', '--codex', *args, '--detach')
        return self.cid()

    def restart(self, env=None):
        count = len(self.log('codex')); self.ds('stop', 'c', '--yes'); r = self.ds('c', '--detach', env=env)
        return self.wait_log('codex', count + 1)[-1], r

    def turns(self, cid, **env):
        return Pi.turns(self, cid, agent='codex', **env)

    def watchers(self):
        """The background processes of this test that look for an ID."""
        started = [repr(json.loads(f.read_text()).get('agent_started')) for f in self.data.glob('*.json')]
        out = subprocess.run(['ps', '-axww', '-o', 'args='], capture_output=True, text=True).stdout.splitlines()
        return [x for x in out if any(x.endswith('_watch-id ' + t) for t in started)]

    def test_start_stop_and_resume(self):
        cid = self.start('--folder', 'my project'); self.assertEqual(self.ready(), [cid])
        self.assertEqual(self.log('codex'), [FRESH]); self.assertEqual(self.record('c')['cwd'], str(self.dev / 'my project'))
        argv, r = self.restart(); self.assertEqual((argv, r.stderr), (FRESH, ''))               # never used: nothing saved
        new = wait_for(lambda: self.record('c')['conversation_id'] != cid and self.record('c')['conversation_id'], what='a new ID')
        self.assertEqual(self.ready(2)[-1], new)
        f = codex_write(self.home, new, *codex_talk('PELICAN.')); before = f.read_bytes()
        self.assertEqual(self.restart()[0], resumed(new)); self.assertEqual(self.ready(3)[-1], new)
        self.assertEqual((f.read_bytes(), self.record('c')['conversation_id']), (before, new))
        wait_for(lambda: not self.watchers(), what='the end of the search')

    def test_several_in_the_same_folder_at_once(self):
        names = ['c%d' % i for i in range(4)]
        ps = [subprocess.Popen([sys.executable, str(BIN), n, '--codex', '--folder', 'same', '--detach'], env=self.env, cwd=self.home,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for n in names]
        self.assertEqual([p.wait() for p in ps], [0] * 4)
        ids = {n: self.cid(n) for n in names}; self.assertEqual(set(ids.values()), set(self.ready(4)))
        for n in names:                                                                         # each the one its own process has locked
            pid = self.tmux('list-panes', '-t', '=%s:' % n, '-F', '#{pane_pid}').stdout.strip()
            held = subprocess.run(['lsof', '-p', pid], capture_output=True, text=True).stdout if sys.platform == 'darwin' else \
                ' '.join(os.readlink(x) for x in pathlib.Path('/proc', pid, 'fd').iterdir() if x.is_symlink())
            self.assertIn(ids[n], held)

    def test_id_is_found_after_a_late_sign_in_and_a_rename(self):
        (self.logs / 'codex-login').touch(); self.ds('c', '--codex', '--detach'); self.wait_log('codex', 1)
        r = self.ds('switch-agent', 'claude', 'c', ok=False); self.assertIn('Codex has not started a conversation in c yet', r.stderr)
        self.ds('rename', 'c', 'd'); self.assertEqual(len(self.watchers()), 1)
        self.assertIsNone(self.record('d')['conversation_id'])
        (self.logs / 'codex-login').unlink(); self.assertEqual([self.cid('d')], self.ready())
        wait_for(lambda: not self.watchers(), what='the end of the search')

    def test_search_goes_on_while_the_session_is_renamed(self):
        # The search itself, without its pauses and without tmux, while the record changes its name all the time.
        load = ('import importlib.machinery as m, importlib.util as u, sys; l = m.SourceFileLoader("ds", sys.argv[1]);'
                's = u.module_from_spec(u.spec_from_loader("ds", l)); l.exec_module(s);')
        search = 's.exists = lambda n: s.record(n).exists(); s.find_id = lambda n: None; s.time.sleep = lambda x: None; print(flush=True); s.keep_looking(1.5)'
        rename = ('names = ["c", "d"]\nfor _ in range(500):\n    with s.Lock(): s.record(names[0]).replace(s.record(names[1]))\n    names.reverse()')
        self.data.mkdir(parents=True); (self.data / '.lock').touch()
        (self.data / 'c.json').write_text(json.dumps(dict(agent='codex', agent_started=1.5, conversation_id=None)))
        with subprocess.Popen([sys.executable, '-B', '-c', load + search, str(BIN)], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
            p.stdout.readline()                                                                 # it has begun
            subprocess.run([sys.executable, '-B', '-c', load + '\n' + rename, str(BIN)], env=self.env, check=True)
            running = p.poll() is None; p.kill(); self.assertTrue(running, p.stderr.read())

    def test_search_ends_with_the_session(self):
        (self.logs / 'codex-login').touch(); self.ds('c', '--codex', '--detach'); self.wait_log('codex', 1)
        wait_for(self.watchers, what='the search'); self.ds('stop', 'c', '--yes'); wait_for(lambda: not self.watchers(), what='the end of the search')
        (self.logs / 'codex-login').unlink()
        r = self.ds('c', '--detach'); self.assertIn('No Codex conversation is recorded for c, so it starts a new one', r.stderr)
        self.assertEqual(self.ready()[-1], self.cid())

    def test_search_leaves_nothing_behind(self):
        (self.logs / 'codex-login').touch(); self.ds('c', '--codex', '--detach'); self.wait_log('codex', 1)
        search, = wait_for(self.watchers, what='the search')
        def running(): return search in subprocess.run(['ps', '-axww', '-o', 'args='], capture_output=True, text=True).stdout.splitlines()
        self.assertTrue(running())
        shutil.rmtree(self.data); self.kill_server(); wait_for(lambda: not running(), what='the end of the search')
        self.assertFalse(self.data.exists())                                                    # as after uninstall --purge

    def test_started_by_npm_and_with_other_locks_open(self):
        old = '01900000-0000-7000-8000-000000000001'                                            # made long before: never its own
        (self.logs / 'codex-below').touch(); (self.logs / 'codex-opens').write_text(old)
        self.assertEqual([self.start()], self.ready())

    def test_codex_in_a_split_does_not_count(self):
        (self.logs / 'codex-login').touch(); self.ds('c', '--codex', '--detach'); self.wait_log('codex', 1)
        other = self.tmp / 'logs2'; other.mkdir()                                               # the one in the split need not sign in
        self.tmux('split-window', '-b', '-t', '=c:', '-e', 'STUB_LOG=%s' % other, 'exec codex --no-daemon')
        wait_for((other / 'codex-ready').exists, what='codex in the split')
        self.assertIn('has not started a conversation', self.ds('switch-agent', 'claude', 'c', ok=False).stderr)
        (self.logs / 'codex-login').unlink(); self.assertEqual([self.cid()], self.ready())

    def test_restored_after_a_reboot(self):
        cid = self.start(); codex_write(self.home, cid, *codex_talk('PELICAN.'))
        self.kill_server(); self.ds('restore')
        wait_for(lambda: 'Codex was stopped by a reboot' in self.tmux('capture-pane', '-p', '-t', '=c:').stdout, what='placeholder')
        self.assertEqual(len(self.log('codex')), 1)
        self.ds('c', '--detach'); self.assertEqual(self.wait_log('codex', 2)[-1], resumed(cid))

    def test_archived_compressed_and_moved_conversations_are_resumed(self):
        cid = self.start(); f = codex_write(self.home, cid, *codex_talk('PELICAN.'))
        f = f.rename(f.with_name(f.name + '.zst')); self.assertEqual(self.restart()[0], resumed(cid))
        (self.home / '.codex/archived_sessions').mkdir(); f.rename(self.home / '.codex/archived_sessions' / f.name)
        self.assertEqual(self.restart()[0], resumed(cid))
        (self.home / '.codex').rename(self.tmp / 'codex-home'); self.env['CODEX_HOME'] = str(self.tmp / 'codex-home')
        self.kill_server(); self.ds('c', '--detach'); self.assertEqual(self.wait_log('codex', 4)[-1], resumed(cid))

    def test_adopt_and_set_id(self):
        self.tmux('new-session', '-d', '-s', 'old', '-c', str(self.dev)); self.ds('adopt', 'old', '--codex'); self.ds('stop', 'old', '--yes')
        self.assertIn('No Codex conversation ID recorded for old', self.ds('old', '--detach', ok=False).stderr)
        cid = '01900000-0000-7000-8000-000000000002'; codex_write(self.home, cid, *codex_talk('PELICAN.'))
        self.ds('set-id', 'old', '--id', cid); self.ds('old', '--detach'); self.assertEqual(self.wait_log('codex', 1)[-1], resumed(cid))

    def test_doctor(self):
        self.assertRegex(self.ds('doctor').stdout, r'(?m)^codex +%s$' % re.escape(str(self.tmp / 'stubs/codex')))

    def test_turns(self):
        cid = str(uuid.uuid4()); self.assertIsNone(self.turns(cid))
        f = codex_write(self.home, cid, codex_user('First.'), *codex_talk('PELICAN.')[1:], codex_user('$ds list'),
                    codex_ran('ls nofile', 'No such file\n', 1), codex_ran('make', 'done', source='userShell'),
                    dict(type='fileChange', status='completed', changes=[dict(path='a.txt'), dict(path='b.txt')]),
                    dict(type='fileChange', status='declined', changes=[dict(path='c.txt')]),
                    dict(type='mcpToolCall', server='docs', tool='find', arguments=dict(query='otters'), result=dict(content=[dict(type='text', text='two')]), error=None),
                    dict(type='mcpToolCall', server='docs', tool='get', arguments={}, result=None, error=dict(message='gone')),
                    dict(type='webSearch', query='herons'), dict(type='contextCompaction'), dict(type='unheard_of', what=1),
                    dict(type='plan', text='The plan.'), codex_says('Done.')); before = f.read_bytes()
        self.assertEqual(self.turns(cid), [
            dict(role='user', text='First.'), dict(role='tools', text='shell: echo hi → hi'), dict(role='assistant', text='Noted PELICAN.'),
            dict(role='user', text='$ds list'),
            dict(role='tools', text='shell: ls nofile → error: No such file\n!: make → done\nedit: a.txt, b.txt\nedit: c.txt → error: declined\n'
                                    'docs.find: otters → two\ndocs.get → error: gone\nweb search: herons'),
            dict(role='assistant', text='The plan.\n\nDone.')])
        self.assertEqual(f.read_bytes(), before)
        (self.logs / 'codex-unreadable').touch(); self.assertIsNone(self.turns(cid))


class CodexSwitch(SwitchAgent):
    """switch-agent with Codex, in every direction."""
    for _t in [t for t in dir(SwitchAgent) if t.startswith('test_')]: locals()[_t] = None      # those don't run again here
    del _t
    switched, cid = PiSwitch.switched, Codex.cid

    def test_claude_to_codex_and_back_and_again(self):
        cid = self.start_claude(); self.claude_said(cid, ('user', 'Remember PELICAN.'), ('assistant', 'Noted.'))
        argv = self.switched('codex', 1); self.assertEqual(argv[:2], ['--no-daemon', '--'])
        text = self.handoff(argv); self.assertIn('from Claude Code to Codex', text); self.assertIn('Remember PELICAN.', text)
        xid = self.cid('work'); f, = wait_for(lambda: codex_files(self.home, xid), what='the first message saved')
        codex_write(self.home, xid, codex_says('Summary.'), codex_user('Now OTTER.'), codex_ran('cat notes.txt', 'ok')); before = f.read_bytes()
        argv = self.switched('claude', 2); self.assertEqual(argv[:2], ['--resume', cid])
        text = self.handoff(argv); self.assertIn('Now OTTER.', text); self.assertIn('- shell: cat notes.txt → ok', text)
        for old in ('Remember PELICAN.', 'taking over'): self.assertNotIn(old, text)
        self.assertEqual(f.read_bytes(), before)                            # only read
        self.claude_said(cid, ('user', 'Remember PELICAN.'), ('assistant', 'Noted.'), ('user', '%s back' % self.HANDOFF), ('assistant', 'And HERON.'))
        argv = self.switched('codex', 2); self.assertEqual(argv[:4], [*resumed(xid), '--'])            # its own conversation
        text = self.handoff(argv); self.assertIn('And HERON.', text); self.assertNotIn('OTTER', text)
        self.assertEqual(self.record('work')['conversation_id'], xid)

    def test_grok_to_codex_and_back(self):
        self.ds('work', '--grok', '--detach'); self.wait_log('grok', 1); gid = self.record('work')['conversation_id']
        self.grok_said(gid, '## User\n\nRemember KITE.\n')
        self.assertIn('Remember KITE.', self.handoff(self.switched('codex', 1)))
        xid = self.cid('work'); wait_for(lambda: codex_files(self.home, xid), what='the first message saved')
        codex_write(self.home, xid, codex_says('Saw KITE, and a WREN.'))
        argv = self.switched('grok', 2); self.assertEqual(argv[:2], ['--resume', gid]); self.assertIn('a WREN.', self.handoff(argv))

    def test_from_inside_at_once(self):
        # Codex itself runs the command, perhaps before the background search has recorded its conversation.
        out = self.tmp / 'out'
        (self.logs / 'codex-runs').write_text('%s %s switch-agent claude > %s 2>&1\n' % (sys.executable, BIN, out))
        self.ds('work', '--codex', '--detach')
        wait_for(lambda: self.record('work')['agent'] == 'claude', what='the switch')
        self.assertIn('Switching work from Codex to Claude Code', out.read_text()); self.assertEqual(self.record('work')['conversations'], {'codex': Codex.ready(self)[0]})

    def test_waits_for_the_last_lines(self):
        self.ds('work', '--codex', '--detach'); codex_write(self.home, self.cid('work'), codex_user('Remember KITE.')); (self.logs / 'codex-last-words').touch()
        Codex.ready(self); self.assertIn('Last words.', self.handoff(self.switched('claude', 1)))

    def test_codex_that_does_not_start_puts_the_old_one_back(self):
        cid = self.start_claude(); self.claude_said(cid, ('user', 'x')); before = self.record('work'); (self.logs / 'codex-fails').touch()
        self.env['DEV_SESSION_HANDOFF_SECONDS'] = '30'                       # it ends as soon as the agent stops; a busy computer needs longer
        self.assertIn('Codex stopped as soon as it started', self.ds('switch-agent', 'codex', 'work', ok=False).stderr)
        self.assertEqual(self.record('work'), before)

    def test_codex_is_put_back_when_the_other_does_not_start(self):
        self.ds('work', '--codex', '--detach'); old = self.cid('work'); (self.logs / 'claude-fails').touch()      # never used, so it gets a new ID
        self.env['DEV_SESSION_HANDOFF_SECONDS'] = '30'
        self.assertIn('Claude Code stopped as soon as it started', self.ds('switch-agent', 'claude', 'work', ok=False).stderr)
        self.assertEqual(self.wait_log('codex', 2)[-1], FRESH); new = self.cid('work')
        self.assertNotEqual(new, old); self.assertEqual(Codex.ready(self, 2)[-1], new)


class CodexMove(Move):
    """move of a Codex session: a new conversation there, with a transcript."""
    for _t in [t for t in dir(Move) if t.startswith('test_')]: locals()[_t] = None             # those don't run again here
    del _t
    cid = Codex.cid

    def begin(self, save=True):
        for k in self.homes: (self.homes[k][2] / 'api').mkdir()
        self.ds('api', '--codex', '--folder', 'api', '--detach'); cid = self.cid('api')
        if save: codex_write(self.home, cid, *codex_talk('PELICAN.'))
        return cid

    def test_there_and_back(self):
        cid = self.begin(); first, = codex_files(self.home, cid); before = first.read_bytes()
        out = self.ds('move', 'api', '--to', 'box', ok=False).stdout; self.assertIn('Codex gets a transcript of the conversation', out)
        self.ds('move', 'api', '--to', 'box', '--yes'); new = self.cid('api', self.rhome / '.local/share/dev-session')
        self.assertNotEqual(new, cid); self.assertEqual((self.live('box'), self.live('local'), self.rec('local')), ({'api'}, set(), None))
        argv = self.wait_log('codex', 2)[-1]; self.assertEqual(argv[:2], ['--no-daemon', '--'])
        text = pathlib.Path(re.search(r'The conversation so far is in (\S+)\. Read', argv[-1])[1]).read_text()
        self.assertIn('Remember PELICAN.', text); self.assertIn('- shell: echo hi → hi', text); self.assertNotIn('SECRET', text)
        wait_for(lambda: codex_files(self.rhome, new), what='the first message saved'); codex_write(self.rhome, new, codex_says('And OTTER.'))
        self.ds('move', 'api', '--to', 'local', '--yes'); back = self.cid('api'); self.assertEqual(len({cid, new, back}), 3)
        text = pathlib.Path(re.search(r'is in (\S+)\. Read', self.wait_log('codex', 3)[-1][-1])[1]).read_text()
        self.assertIn('And OTTER.', text); self.assertEqual(first.read_bytes(), before)

    def test_never_saved_conversation_starts_fresh_there(self):
        self.begin(save=False)
        self.assertIn('no saved conversation was found, so Codex starts a new one', self.ds('move', 'api', '--to', 'box', '--yes').stdout)
        self.assertEqual(self.wait_log('codex', 2)[-1], FRESH)

    def test_goes_back_when_codex_does_not_work_there(self):
        cid = self.begin(); (self.rhome / 'codex-broken').touch()
        r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False)
        self.assertIn('Codex stopped right after it was started', r.stderr); self.assert_not_moved(cid, r)
        self.assertEqual(self.log('codex')[-1], resumed(cid))
def agy_log(home, cid): return home / '.gemini/antigravity-cli/brain' / cid / '.system_generated/logs/transcript_full.jsonl'

def agy_write(home, cid, *steps):
    """What was said in a conversation, as agy logs it. A step without a step_index gets the next one."""
    f = agy_log(home, cid); f.parent.mkdir(parents=True, exist_ok=True)
    old = f.read_text().splitlines() if f.exists() else []
    f.write_text(''.join(x + '\n' for x in old) + ''.join(json.dumps(dict(dict(step_index=len(old) + i, status='DONE'), **d)) + '\n' for i, d in enumerate(steps)))
    return f

def agy_user(text, **kw):
    return dict(source='USER_EXPLICIT', type='USER_INPUT', content='<USER_REQUEST>\n%s\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nSECRET TIME\n</ADDITIONAL_METADATA>' % text, **kw)
def agy_says(text, *calls, **kw):
    return dict(source='MODEL', type='PLANNER_RESPONSE', content=text, **(dict(tool_calls=[dict(name=n, args=a) for n, a in calls]) if calls else {}), **kw)
def agy_result(text, **kw):
    return dict(source='MODEL', type='GENERIC', content='Created At: 2026-01-01T00:00:00Z\nCompleted At: 2026-01-01T00:00:01Z\n' + text, **kw)
def agy_ran(text, code=0, **kw): return agy_result('Command exited with code %d.\n\nCommand output:\n%s' % (code, text), **kw)
def agy_run(command): return 'run_command', dict(CommandLine=command, toolSummary='A summary', WaitMsBeforeAsync=5000)

def agy_talk(word):
    return agy_user('Remember %s' % word), dict(source='SYSTEM', type='SYSTEM_MESSAGE', content='SECRET SYSTEM'), agy_says('', agy_run('echo hi')), agy_ran('hi\r\nmore'), agy_says('Noted %s' % word)

def continued(cid): return ['--conversation', cid]


class Agy(Env):
    """Antigravity as an agent. It makes the conversation before it starts, and dev-session records the ID it gives."""
    def made(self):
        """[ID, folder] of each conversation agy made when asked."""
        f = self.logs / 'agy-made'
        return [x.split(' ', 1) for x in f.read_text().splitlines()] if f.exists() else []

    def restart(self):
        count = len(self.log('agy')); self.ds('stop', 'a', '--yes'); self.ds('a', '--detach')
        return self.wait_log('agy', count + 1)[-1]

    def turns(self, cid):
        code = ('import importlib.machinery as m, importlib.util as u, json, sys; l = m.SourceFileLoader("ds", sys.argv[1]);'
                's = u.module_from_spec(u.spec_from_loader("ds", l)); l.exec_module(s); print(json.dumps(s.AGENTS["agy"].turns(sys.argv[2])))')
        return json.loads(subprocess.run([sys.executable, '-B', '-c', code, str(BIN), cid], env=self.env, check=True, capture_output=True, text=True).stdout)

    def test_start_stop_and_resume(self):
        self.ds('a', '--agy', '--folder', 'my project', '--detach'); self.wait_log('agy', 1)
        (cid, folder), = self.made(); self.assertEqual((self.record('a')['conversation_id'], folder), (cid, str(self.dev / 'my project')))
        self.assertEqual(self.log('agy'), [continued(cid)])
        self.assertEqual(self.restart(), continued(cid))                                # never used, but agy has it
        f = agy_write(self.home, cid, *agy_talk('PELICAN.')); before = f.read_bytes()
        self.assertEqual(self.restart(), continued(cid))
        self.assertEqual((f.read_bytes(), self.record('a')['conversation_id'], len(self.made())), (before, cid, 1))

    def test_opened_again_while_the_old_one_is_closing(self):
        self.ds('a', '--agy', '--detach'); wait_for((self.logs / 'agy-ready').exists, what='agy'); (self.logs / 'agy-last-words').touch()
        self.restart(); wait_for(lambda: len((self.logs / 'agy-ready').read_text().split()) == 2, what='agy again')
        self.assertFalse((self.logs / 'agy-already-open').exists())
        (self.logs / 'agy-last-words').unlink()                                         # or it writes while the test is cleaned up

    def test_several_in_the_same_folder_at_once(self):
        names = ['a%d' % i for i in range(4)]
        ps = [subprocess.Popen([sys.executable, str(BIN), n, '--agy', '--folder', 'same', '--detach'], env=self.env, cwd=self.home,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for n in names]
        self.assertEqual([p.wait() for p in ps], [0] * 4)
        ids = {n: self.record(n)['conversation_id'] for n in names}
        self.assertEqual(len(set(ids.values())), 4); self.assertEqual(sorted(x for x, _ in self.made()), sorted(ids.values()))
        self.assertEqual(sorted(self.wait_log('agy', 4)), sorted(map(continued, ids.values())))

    def test_restored_after_a_reboot(self):
        self.ds('a', '--agy', '--detach'); self.wait_log('agy', 1); cid = self.record('a')['conversation_id']
        self.kill_server(); self.ds('restore')
        wait_for(lambda: 'Agy was stopped by a reboot' in self.tmux('capture-pane', '-p', '-t', '=a:').stdout, what='placeholder')
        self.assertEqual(len(self.log('agy')), 1)
        self.ds('a', '--detach'); self.assertEqual(self.wait_log('agy', 2)[-1], continued(cid))

    def test_deleted_conversation_starts_a_new_one(self):
        self.ds('a', '--agy', '--detach'); self.wait_log('agy', 1); cid = self.record('a')['conversation_id']
        (self.home / '.gemini/antigravity-cli/conversations' / (cid + '.db')).unlink()
        argv = self.restart(); new = self.record('a')['conversation_id']
        self.assertNotEqual(new, cid); self.assertEqual(argv, continued(new)); self.assertEqual(self.made()[-1][0], new)

    def test_not_signed_in_or_no_answer(self):
        for fault, text in (('agy-signed-out', 'Antigravity is not signed in on'), ('agy-acp-hangs-up', 'agy could not start a conversation')):
            (self.logs / fault).touch(); self.assertIn(text, self.ds('a', '--agy', '--detach', ok=False).stderr); (self.logs / fault).unlink()
            self.assertFalse((self.data / 'a.json').exists()); self.assertEqual((self.sessions(), self.log('agy')), (set(), []))
        self.ds('a', '--agy', '--detach'); self.assertEqual(self.wait_log('agy', 1), [continued(self.record('a')['conversation_id'])])

    def test_adopt_and_set_id(self):
        self.ds('a', '--agy', '--detach'); self.wait_log('agy', 1); cid = self.record('a')['conversation_id']; self.ds('rm', 'a', '--yes')
        self.tmux('new-session', '-d', '-s', 'old', '-c', str(self.dev)); self.ds('adopt', 'old', '--agy'); self.ds('stop', 'old', '--yes')
        self.assertIn('No Antigravity conversation ID recorded for old', self.ds('old', '--detach', ok=False).stderr)
        self.ds('set-id', 'old', '--id', cid[:8]); self.assertIn('It needs the full ID', self.ds('old', '--detach', ok=False).stderr)
        self.ds('set-id', 'old', '--id', cid); self.ds('old', '--detach'); self.assertEqual(self.wait_log('agy', 2)[-1], continued(cid))

    def test_doctor(self):
        self.assertRegex(self.ds('doctor').stdout, r'(?m)^agy +%s$' % re.escape(str(self.tmp / 'stubs/agy')))

    def test_turns(self):
        self.assertIsNone(self.turns(str(uuid.uuid4())))
        self.ds('a', '--agy', '--detach'); self.wait_log('agy', 1); cid = self.record('a')['conversation_id']
        self.assertEqual(self.turns(cid), [])                                           # nothing said yet
        f = agy_write(self.home, cid, agy_user('First.'), *agy_talk('PELICAN.')[1:],    # steps 0 to 4
                      agy_user('Wrong.'), agy_says('Wrong answer.'), agy_user('/ds list', step_index=5),          # after /rewind
                      agy_says('Looking.', agy_run('ls nofile'), ('write_file', {}), ('read_file', dict(Path='/a.txt')), agy_run('false'), step_index=6),
                      agy_result('Error invalid tool call', step_index=8, status='INVALID', error='invalid arguments:\n- no path'),
                      agy_ran('No such file\r\n', 1, step_index=7), agy_result('The text.', step_index=9), agy_ran('', 3, step_index=10),
                      dict(step_index=11, source='SYSTEM', type='CHECKPOINT', content='SECRET SUMMARY'), agy_says('Done.', step_index=12))
        with f.open('a') as x: x.write('{"step_index": 13, "sou')                       # a line it is still writing
        before = f.read_bytes()
        self.assertEqual(self.turns(cid), [
            dict(role='user', text='First.'), dict(role='tools', text='run_command: echo hi → hi'), dict(role='assistant', text='Noted PELICAN.'),
            dict(role='user', text='/ds list'), dict(role='assistant', text='Looking.'),
            dict(role='tools', text='run_command: ls nofile → error: No such file\nwrite_file → error: invalid arguments:\nread_file: /a.txt → The text.\n'
                                    'run_command: false → error: Command exited with code 3.'),
            dict(role='assistant', text='Done.')])
        self.assertEqual(f.read_bytes(), before)
        f.unlink()                                                                      # something was said, but its log is gone
        with contextlib.closing(sqlite3.connect(str(self.home / '.gemini/antigravity-cli/conversations' / (cid + '.db')))) as c: c.execute('insert into steps values (0)'); c.commit()
        self.assertIsNone(self.turns(cid))


class AgySwitch(SwitchAgent):
    """switch-agent with Antigravity, in every direction."""
    for _t in [t for t in dir(SwitchAgent) if t.startswith('test_')]: locals()[_t] = None      # those don't run again here
    del _t
    switched = PiSwitch.switched

    def prompt(self, argv, cid):
        """The first message, of an agy that continues cid."""
        self.assertEqual(argv[:2], continued(cid)); self.assertEqual(len(argv), 3); self.assertTrue(argv[2].startswith('--prompt-interactive='), argv)
        return [argv[2].split('=', 1)[1]]

    def test_claude_to_agy_and_back_and_again(self):
        cid = self.start_claude(); self.claude_said(cid, ('user', 'Remember PELICAN.'), ('assistant', 'Noted.'))
        argv = self.switched('agy', 1); gid = self.record('work')['conversation_id']
        text = self.handoff(self.prompt(argv, gid)); self.assertIn('from Claude Code to Antigravity', text); self.assertIn('Remember PELICAN.', text)
        f = agy_log(self.home, gid); wait_for(f.exists, what='the first message saved')
        agy_write(self.home, gid, agy_says('Summary.'), agy_user('Now OTTER.'), agy_says('', agy_run('cat notes.txt')), agy_ran('ok')); before = f.read_bytes()
        argv = self.switched('claude', 2); self.assertEqual(argv[:2], ['--resume', cid])
        text = self.handoff(argv); self.assertIn('Now OTTER.', text); self.assertIn('- run_command: cat notes.txt → ok', text)
        for old in ('Remember PELICAN.', 'taking over', 'SECRET'): self.assertNotIn(old, text)
        self.assertEqual(f.read_bytes(), before)                            # only read
        self.claude_said(cid, ('user', 'Remember PELICAN.'), ('assistant', 'Noted.'), ('user', '%s back' % self.HANDOFF), ('assistant', 'And HERON.'))
        text = self.handoff(self.prompt(self.switched('agy', 2), gid))      # its own conversation
        self.assertIn('And HERON.', text); self.assertNotIn('OTTER', text); self.assertEqual(self.record('work')['conversation_id'], gid)

    def test_grok_to_agy_and_back(self):
        self.ds('work', '--grok', '--detach'); self.wait_log('grok', 1); old = self.record('work')['conversation_id']
        self.grok_said(old, '## User\n\nRemember KITE.\n')
        argv = self.switched('agy', 1); gid = self.record('work')['conversation_id']; self.assertIn('Remember KITE.', self.handoff(self.prompt(argv, gid)))
        wait_for(agy_log(self.home, gid).exists, what='the first message saved'); agy_write(self.home, gid, agy_says('Saw KITE, and a WREN.'))
        argv = self.switched('grok', 2); self.assertEqual(argv[:2], ['--resume', old]); self.assertIn('a WREN.', self.handoff(argv))

    def test_waits_for_the_last_lines(self):
        self.ds('work', '--agy', '--detach'); agy_write(self.home, self.record('work')['conversation_id'], agy_user('Remember KITE.'))
        wait_for((self.logs / 'agy-ready').exists, what='agy'); (self.logs / 'agy-last-words').touch()
        self.assertIn('Last words.', self.handoff(self.switched('claude', 1)))

    def test_agy_that_does_not_start_puts_the_old_one_back(self):
        cid = self.start_claude(); self.claude_said(cid, ('user', 'x')); before = self.record('work')
        self.env['DEV_SESSION_HANDOFF_SECONDS'] = '30'                       # it ends as soon as the agent stops; a busy computer needs longer
        for i, (fault, text) in enumerate((('agy-fails', 'Antigravity stopped as soon as it started'), ('agy-signed-out', 'Antigravity is not signed in on'))):
            (self.logs / fault).touch(); self.assertIn(text, self.ds('switch-agent', 'agy', 'work', ok=False).stderr); (self.logs / fault).unlink()
            self.assertEqual(self.wait_log('claude', i + 2)[-1], ['--resume', cid]); self.assertEqual(self.record('work'), before)


class AgyMove(Move):
    """move of an Antigravity session: a new conversation there, with a transcript."""
    for _t in [t for t in dir(Move) if t.startswith('test_')]: locals()[_t] = None             # those don't run again here
    del _t

    def begin(self, save=True):
        for k in self.homes: (self.homes[k][2] / 'api').mkdir()
        self.ds('api', '--agy', '--folder', 'api', '--detach'); self.wait_log('agy', 1); cid = self.rec('local')['conversation_id']
        if save: agy_write(self.home, cid, *agy_talk('PELICAN.'))
        return cid

    def test_there_and_back(self):
        cid = self.begin(); first = agy_log(self.home, cid); before = first.read_bytes()
        out = self.ds('move', 'api', '--to', 'box', ok=False).stdout; self.assertIn('Antigravity gets a transcript of the conversation', out)
        self.ds('move', 'api', '--to', 'box', '--yes'); new = self.rec('box')['conversation_id']
        self.assertNotEqual(new, cid); self.assertEqual((self.live('box'), self.live('local'), self.rec('local')), ({'api'}, set(), None))
        argv = self.wait_log('agy', 2)[-1]; self.assertEqual(argv[:2], continued(new))
        text = pathlib.Path(re.search(r'The conversation so far is in (\S+)\. Read', argv[-1])[1]).read_text()
        self.assertIn('Remember PELICAN.', text); self.assertIn('- run_command: echo hi → hi', text); self.assertNotIn('SECRET', text)
        wait_for(agy_log(self.rhome, new).exists, what='the first message saved'); agy_write(self.rhome, new, agy_says('And OTTER.'))
        self.ds('move', 'api', '--to', 'local', '--yes'); back = self.rec('local')['conversation_id']; self.assertEqual(len({cid, new, back}), 3)
        text = pathlib.Path(re.search(r'is in (\S+)\. Read', self.wait_log('agy', 3)[-1][-1])[1]).read_text()
        self.assertIn('And OTTER.', text); self.assertEqual(first.read_bytes(), before)

    def test_never_used_conversation_starts_fresh_there(self):
        self.begin(save=False); self.ds('move', 'api', '--to', 'box', '--yes')
        self.assertEqual(self.wait_log('agy', 2)[-1], continued(self.rec('box')['conversation_id']))

    def test_goes_back_when_agy_does_not_work_there(self):
        cid = self.begin(); count = 1
        for fault, text in (('agy-broken', 'Antigravity stopped right after it was started'), ('agy-signed-out', 'Antigravity is not signed in on')):
            (self.rhome / fault).touch(); r = self.ds('move', 'api', '--to', 'box', '--yes', ok=False); (self.rhome / fault).unlink()
            self.assertIn(text, r.stderr); self.assert_not_moved(cid, r)
            count += 2 if fault == 'agy-broken' else 1; self.assertEqual(self.wait_log('agy', count)[-1], continued(cid))


class InstallUpgrade(Env):
    def test_setup_installs_restore_hook_and_is_idempotent(self):
        _, work = self.checkout()
        (self.home / '.tmux.conf').write_text('set -g history-limit 5000\n')
        if sys.platform == 'darwin':
            agents = self.home / 'Library/LaunchAgents'; agents.mkdir(parents=True)
            (agents / 'com.tmux-session-manager.backup.plist').write_text('old')   # from earlier versions
        self.sh('bash', str(work / 'setup.sh'), '--yes')
        self.sh('bash', str(work / 'setup.sh'))
        conf = (self.home / '.tmux.conf').read_text()
        self.assertTrue(conf.endswith('<<<\nset -g history-limit 5000\n'), conf)   # dev-session's lines first, so the user's win
        self.assertEqual(conf.count('tmux-session-manager/tmux.conf"'), 1)
        self.assertEqual(len(list(self.home.glob('.tmux.conf.backup.*'))), 1)
        if sys.platform == 'darwin':
            self.assertEqual(sorted(p.name for p in agents.iterdir()), ['com.tmux-session-manager.restore.plist'])
        else:
            units = self.home / '.config/systemd/user'
            self.assertEqual(sorted(p.name for p in units.iterdir()), ['tmux-session-manager-restore.service'])
            self.assertIn(['--user', 'enable', 'tmux-session-manager-restore.service'], self.log('systemctl'))

    def test_setup_installs_slash_command_skills(self):
        _, work = self.checkout()
        skills = self.home / '.claude/skills'
        self.sh('bash', str(work / 'setup.sh'), '--yes')
        self.sh('bash', str(work / 'setup.sh'))
        src = (work / 'skills/dev-session/SKILL.md').read_text()
        self.assertEqual((skills / 'dev-session/SKILL.md').read_text(), src)
        self.assertEqual((skills / 'ds/SKILL.md').read_text(), src.replace('name: dev-session\n', 'name: ds\n', 1))
        self.assertEqual(sorted(p.name for p in skills.iterdir()), ['dev-session', 'ds'])
        # someone else's /ds is left alone
        (skills / 'ds/SKILL.md').write_text('---\nname: ds\n---\nmine\n')
        out = self.sh('bash', str(work / 'setup.sh'))
        self.assertIn('Skipped /ds', out)
        self.assertEqual((skills / 'ds/SKILL.md').read_text(), '---\nname: ds\n---\nmine\n')

    def test_setup_installs_pi_prompt_templates(self):
        _, work = self.checkout()
        prompts = self.home / '.pi/agent/prompts'
        self.sh('bash', str(work / 'setup.sh'), '--yes')
        self.assertFalse((self.home / '.pi').exists())                  # no pi: nothing for it
        prompts.parent.mkdir(parents=True)                              # installed later: the next upgrade adds them
        for _ in range(2): self.sh('bash', str(work / 'setup.sh'))
        src = (work / 'skills/dev-session/SKILL.md').read_text()
        self.assertEqual((prompts / 'dev-session.md').read_text(), src)
        self.assertEqual((prompts / 'ds.md').read_text(), src.replace('name: dev-session\n', 'name: ds\n', 1))
        self.assertEqual(sorted(p.name for p in prompts.iterdir()), ['dev-session.md', 'ds.md'])
        # pi fills in the arguments here, and nothing else that looks like a placeholder is in the text
        self.assertEqual(re.findall(r'\$(?:\{(?:\d|@|ARG)[^}]*\}|ARGUMENTS|@|\d+)', src), ['$ARGUMENTS'])
        (prompts / 'ds.md').write_text('mine\n')                        # someone else's /ds is left alone
        self.assertIn('Skipped /ds: %s' % (prompts / 'ds.md'), self.sh('bash', str(work / 'setup.sh')))
        self.assertEqual((prompts / 'ds.md').read_text(), 'mine\n')

    def test_setup_installs_codex_skills(self):
        _, work = self.checkout()
        skills = self.home / '.codex/skills'
        self.sh('bash', str(work / 'setup.sh'), '--yes')
        self.assertFalse((self.home / '.codex').exists())               # no codex: nothing for it
        skills.parent.mkdir()                                           # installed later: the next upgrade adds them
        for _ in range(2): self.sh('bash', str(work / 'setup.sh'))
        src = (work / 'skills/dev-session/SKILL.md').read_text()
        self.assertEqual({str(p.relative_to(skills)) for p in skills.rglob('*') if p.is_file()},
                         {s + f for s in ('dev-session/', 'ds/') for f in ('SKILL.md', 'agents/openai.yaml')})
        self.assertEqual((skills / 'ds/SKILL.md').read_text(), src.replace('name: dev-session\n', 'name: ds\n', 1))
        self.assertIn('allow_implicit_invocation: false', (skills / 'ds/agents/openai.yaml').read_text())
        shutil.rmtree(skills / 'ds'); (skills / 'ds').mkdir(); (skills / 'ds/SKILL.md').write_text('mine\n')      # someone else's is left alone
        self.assertIn('Skipped /ds: %s' % (skills / 'ds/SKILL.md'), self.sh('bash', str(work / 'setup.sh')))
        self.assertEqual((skills / 'ds/SKILL.md').read_text(), 'mine\n'); self.assertFalse((skills / 'ds/agents').exists())
    def test_setup_installs_agy_skills(self):
        _, work = self.checkout()
        skills = self.home / '.gemini/antigravity-cli/skills'
        self.sh('bash', str(work / 'setup.sh'), '--yes')
        self.assertFalse((self.home / '.gemini').exists())              # no agy: nothing for it
        skills.parent.mkdir(parents=True)                               # installed later: the next upgrade adds them
        for _ in range(2): self.sh('bash', str(work / 'setup.sh'))
        src = (work / 'skills/dev-session/SKILL.md').read_text()
        self.assertEqual(sorted(str(p.relative_to(skills)) for p in skills.rglob('*') if p.is_file()), ['dev-session/SKILL.md', 'ds/SKILL.md'])
        self.assertEqual((skills / 'ds/SKILL.md').read_text(), src.replace('name: dev-session\n', 'name: ds\n', 1))
        (skills / 'ds/SKILL.md').write_text('mine\n')                   # someone else's /ds is left alone
        self.assertIn('Skipped /ds: %s' % (skills / 'ds/SKILL.md'), self.sh('bash', str(work / 'setup.sh')))
        self.assertEqual((skills / 'ds/SKILL.md').read_text(), 'mine\n')

    def test_setup_rejects_options(self):
        _, work = self.checkout()
        r = subprocess.run(['bash', str(work / 'setup.sh'), '--enable-scheduling'], env=self.env, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.home / '.local/bin/dev-session').exists())
        self.assertIn('unknown option --enable-scheduling', r.stdout)

    def test_upgrade_fast_forwards_and_keeps_sessions(self):
        origin, work, exe = self.install()
        self.ds('survivor', '--detach', exe=exe)
        self.push_change(origin, 'v2\n')
        self.ds('upgrade', exe=exe)
        self.assertEqual((work / 'CHANGE').read_text(), 'v2\n')
        self.assertIn('survivor', self.sessions())

    def test_upgrade_refuses_divergent_history(self):
        origin, work, exe = self.install()
        (work / 'LOCAL').write_text('mine\n')
        self.sh('git', 'add', '.', cwd=work)
        self.sh('git', 'commit', '-qm', 'local', cwd=work)
        before = self.sh('git', 'rev-parse', 'HEAD', cwd=work)
        self.push_change(origin, 'theirs\n')
        self.assertNotEqual(self.ds('upgrade', exe=exe, ok=False).returncode, 0)
        self.assertEqual(self.sh('git', 'rev-parse', 'HEAD', cwd=work), before)

    def test_upgrade_all_pushes_to_machines(self):
        origin, _work, exe = self.install()
        self.ds('machine', 'add', 'box', 'user@box', exe=exe)
        self.push_change(origin, 'v3\n')
        self.ds('upgrade', '--machine', 'all', exe=exe)
        self.assertEqual((self.rhome / '.local/share/tmux-session-manager/src/CHANGE').read_text(), 'v3\n')

    def test_remote_install_refuses_to_upgrade_itself(self):
        _, _, exe = self.install()
        self.ds('machine', 'add', 'box', 'user@box', exe=exe)
        renv = dict(self.env, HOME=str(self.rhome), TMUX_TMPDIR=str(self.rsock))
        r = self.ds('upgrade', exe=self.rhome / '.local/bin/dev-session', env=renv, ok=False)
        self.assertIn('installed by another machine', r.stderr)

    def test_doctor_warns_about_other_snapshot_services(self):
        (self.home / '.tmux/plugins/tmux-resurrect').mkdir(parents=True)
        out = self.ds('doctor').stdout
        self.assertIn('WARNING: other tmux snapshot', out)
        self.assertIn('tmux-resurrect', out)


class Uninstall(MachineHelpers):
    """Install, try, uninstall: the user's tmux setup is as before, in the files and in the running server."""
    CONF = r"""# my tmux
unbind C-b
set -g prefix C-a
bind C-a send-prefix
bind h select-pane -L
bind -n C-S-Left previous-window
set -g base-index 5
set -g mouse off
set -g status-position top
set -g status-style bg=red
set -g status-right "me #S"
set -ga status-right " | $HOME"
set -as terminal-features ",xterm-256color:RGB"
set -ga update-environment MY_VAR
set -g @mine 'a "b" c'
set-hook -ga after-new-window 'display-message "new #{window_id}"'
"""
    def setUp(self):
        super().setUp()
        self.conf = self.home / '.tmux.conf'
        self.cfg = self.home / '.config/tmux-session-manager'
        (self.cfg / 'dev_root').unlink(); self.cfg.rmdir(); self.cfg.parent.rmdir()     # nothing from dev-session yet
        self.exe = self.home / '.local/bin/dev-session'

    def setup_sh(self, work, *args, ok=True, **kw):
        r = subprocess.run(['bash', str(work / 'setup.sh'), *args], env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL, **kw)
        if ok and r.returncode: self.fail(r.stdout + r.stderr)
        return r

    def first_install(self, *args):
        return self.setup_sh(self.checkout_once(), '--yes', *args).stdout

    def checkout_once(self):
        if not hasattr(self, 'work'): _, self.work = self.checkout()
        return self.work

    def uninstall(self, *args):
        return self.ds('uninstall', '--yes', *args, exe=self.exe).stdout

    def start_server(self):
        """The user's own tmux, with a session and a program in it."""
        r = self.tmux('new-session', '-d', '-s', 'work', 'exec sleep 600'); self.assertEqual((r.returncode, r.stderr), (0, ''))

    def server(self):
        """Everything the running server has set."""
        out = {' '.join(c): self.tmux(*c).stdout for c in (
            ('show-options', '-s'), ('show-options', '-g'), ('show-options', '-gw'), ('show-hooks', '-g'), ('show-hooks', '-gw'),
            ('list-keys',), ('list-keys', '-N', '-T', 'prefix'), ('show-options', '-t', 'work:'), ('show-options', '-p', '-t', 'work:'),
            ('show-options', '-w', '-t', 'work:'), ('list-panes', '-a', '-F', '#{session_name} #{pane_id} #{pane_pid} #{pane_dead}'))}
        self.assertIn('work %', out['list-panes -a -F #{session_name} #{pane_id} #{pane_pid} #{pane_dead}'])
        return out

    def files(self):
        """{path: what is there}, for everything in the home folder."""
        return {str(p.relative_to(self.home)): ('link', os.readlink(p)) if p.is_symlink() else 'folder' if p.is_dir() else (p.read_bytes(), p.stat().st_mode)
                for p in sorted(self.home.rglob('*'))}

    def assert_same(self, now, before):
        for k in {**before, **now}:
            with self.subTest(k): self.assertEqual(now.get(k), before.get(k))

    def set_option(self, *a): return self.tmux('show-options', '-v', *a).stdout.strip()

    def old_install(self, conf):
        """What setup.sh left before it kept installed.json: its lines below the user's, and a backup."""
        self.first_install()
        (self.cfg / 'installed.json').unlink()
        if conf is not None: self.conf.write_text(conf)
        else: self.conf.write_text('')                       # it made an empty file first
        for p in self.home.glob('.tmux.conf.backup.*'): p.unlink()
        shutil.copy(self.conf, self.home / '.tmux.conf.backup.1700000000')
        with self.conf.open('a') as f:
            f.write('\nsource-file "%s/tmux.conf"\nsource-file "%s/local.tmux.conf"\n' % (self.cfg, self.cfg))

    def test_round_trip_leaves_files_and_running_tmux_as_they_were(self):
        self.conf.write_text(self.CONF)
        self.start_server()
        files, server = self.files(), self.server()
        out = self.first_install()
        self.assertIn('Your own tmux settings replace these dev-session keys: ', out)
        self.assertRegex(out, r'replace these dev-session keys: .*Ctrl\+B h\b'); self.assertIn('Ctrl+Shift+Left', out)
        self.assertNotIn('Ctrl+B j', out)
        self.assertIn('Your tmux prefix is C-a: press that where dev-session says Ctrl+B.', out)
        # The user's settings win, the rest is dev-session's.
        self.assertEqual([self.set_option('-g', k) for k in ('prefix', 'base-index', 'status-position', 'status')], ['C-a', '5', 'top', '2'])
        self.assertIn('select-pane -L', self.tmux('list-keys', '-T', 'prefix', 'h').stdout)
        self.assertIn('dev-session --popup open', self.tmux('list-keys', '-T', 'prefix', 'j').stdout)
        self.ds('api', '--folder', str(self.dev), '--detach', exe=self.exe)
        self.assertIn('@dev-session-tab-pos', self.tmux('show-options', '-t', 'work:').stdout)
        pid = self.tmux('list-panes', '-t', 'api:', '-F', '#{pane_pid}').stdout
        out = self.uninstall()
        self.assertIn('Uninstalled. Your sessions still run', out)
        self.assertEqual(self.tmux('list-panes', '-t', 'api:', '-F', '#{pane_pid}').stdout, pid)
        self.assertNotIn('dev-session', self.tmux('show-options', '-t', 'api:').stdout)
        self.tmux('kill-session', '-t', '=api')
        self.assert_same(self.server(), server)
        left = {k: v for k, v in self.files().items() if not k.startswith('.local')}     # the session record stays, with its folders
        self.assert_same(left, files)
        self.assertEqual([p.name for p in self.data.glob('*.json')], ['api.json'])

    def test_reload_and_upgrade_give_what_a_new_server_has(self):
        self.conf.write_text(self.CONF)
        self.start_server()
        self.first_install()
        self.ds('api', '--folder', str(self.dev), '--detach', exe=self.exe)
        tabs = self.set_option('-g', '@dev-session-tabs')
        self.setup_sh(self.work)
        self.tmux('run-shell', '%s --reload' % self.exe)
        keys = ('show-options -s', 'show-options -g', 'show-options -gw', 'show-hooks -g', 'list-keys')
        now = self.server()
        self.assertEqual(self.set_option('-g', '@dev-session-tabs'), tabs)
        self.kill_server(); self.start_server()
        self.tmux('set-option', '-g', '@dev-session-tabs', tabs)                          # set when a session starts, not by the config
        new = self.server()
        self.assert_same({k: now[k] for k in keys}, {k: new[k] for k in keys})

    def test_without_a_tmux_conf(self):
        self.start_server()
        files, server = self.files(), self.server()
        self.first_install()
        self.assertTrue(self.conf.exists())
        self.uninstall()
        self.assert_same(self.files(), files); self.assert_same(self.server(), server)

    def test_config_in_the_xdg_folder_still_applies(self):
        xdg = self.home / '.config/tmux'; xdg.mkdir(parents=True); (xdg / 'tmux.conf').write_text(self.CONF)
        self.start_server()
        files, server = self.files(), self.server()
        self.assertIn('Your tmux prefix is C-a', self.first_install())
        self.assertEqual((self.set_option('-g', 'prefix'), self.set_option('-g', 'status')), ('C-a', '2'))
        self.tmux('run-shell', '%s --reload' % self.exe)
        self.assertEqual((self.set_option('-g', 'prefix'), self.set_option('-g', 'status')), ('C-a', '2'))
        self.uninstall()
        self.assert_same(self.files(), files); self.assert_same(self.server(), server)

    def test_tmux_conf_that_is_a_link(self):
        dots = self.home / 'dotfiles'; dots.mkdir()
        (dots / 'tmux.conf').write_text('set -g mouse off'); (dots / 'tmux.conf').chmod(0o600)        # no line end
        self.conf.symlink_to('dotfiles/tmux.conf')
        files = self.files()
        self.first_install()
        self.assertTrue(self.conf.is_symlink()); self.assertIn('source-file', (dots / 'tmux.conf').read_text())
        self.uninstall()
        self.assert_same(self.files(), files)

    def test_edits_after_the_install_stay(self):
        self.conf.write_text('set -g mouse off\n')
        self.start_server()
        self.first_install()
        self.conf.write_text('# new first line\n' + self.conf.read_text().replace('# <<<', 'set -g @inside 1\n# <<<') + '\n\nset -g @late yes')
        self.assertIn('Backups of ~/.tmux.conf that setup made', self.uninstall())
        self.assertEqual(self.conf.read_text(), '# new first line\nset -g @inside 1\nset -g mouse off\n\n\nset -g @late yes')
        self.assertEqual(self.set_option('-g', '@late'), 'yes')

    def test_older_install_without_records(self):
        for conf in ('set -g mouse off\nbind h select-pane -L\n', 'set -g mouse off', '', None):
            with self.subTest(conf):
                self.old_install(conf)
                if conf: self.start_server()
                out = self.uninstall()
                self.assertFalse(self.conf.exists()) if not conf else self.assertEqual(self.conf.read_text(), conf)
                self.assertFalse(self.exe.exists()); self.assertIn('.tmux.conf.backup.1700000000', out)
                if conf: self.assertEqual((self.set_option('-g', 'mouse'), self.set_option('-g', 'status')), ('off', 'on')); self.kill_server()

    def test_upgrade_of_an_older_install(self):
        # Nothing that dev-session sets too: its lines move to the top.
        self.old_install('# mine\nset -g @x 1\n')
        self.assertNotIn('below your own', self.setup_sh(self.work).stdout)
        self.assertTrue(self.conf.read_text().startswith('# >>> dev-session')); self.assertTrue(self.conf.read_text().endswith('<<<\n# mine\nset -g @x 1\n'))
        self.uninstall(); self.assertEqual(self.conf.read_text(), '# mine\nset -g @x 1\n')
        # A setting that dev-session replaces now: the lines stay where they are, and that is said once.
        self.old_install('bind h select-pane -L\n'); before = self.conf.read_text()
        out = self.setup_sh(self.work).stdout
        self.assertIn("dev-session's lines are below your own settings", out); self.assertNotIn('Your own tmux settings replace', out)
        self.assertNotIn('below your own', self.setup_sh(self.work).stdout)
        self.assertEqual(self.conf.read_text(), before)
        self.uninstall(); self.assertEqual(self.conf.read_text(), 'bind h select-pane -L\n')

    def test_records_stay_for_the_next_install_unless_purged(self):
        self.first_install()
        self.ds('--set-root', str(self.dev), exe=self.exe); self.ds('api', '--detach', exe=self.exe)
        (self.cfg / 'local.tmux.conf').write_text('set -g @tweak 1\n')
        (self.cfg / 'machines.json').write_text('{"box": {"host": "user@box"}}')
        out = self.uninstall()
        self.assertIn('dev-session uninstall --machine box', out); self.assertIn('the repository, in %s' % self.work, out)
        self.assertEqual({p.name for p in self.cfg.iterdir()}, {'dev_root', 'local.tmux.conf', 'machines.json'})
        self.assertIn('api', self.sessions())
        self.assertIn('not installed', self.ds('uninstall', '--yes').stdout)
        self.setup_sh(self.work, '--yes')
        self.assertIn('api', self.ds('list', '--json', exe=self.exe).stdout); self.assertEqual(self.set_option('-g', '@tweak'), '1')
        (self.data / 'handoffs').mkdir(); (self.data / 'handoffs/x.md').write_text('said\n')
        self.uninstall('--purge')
        self.assertFalse(self.cfg.exists()); self.assertEqual([p.name for p in self.data.iterdir()], ['handoffs'])
        self.assertIn('api', self.sessions()); self.assertTrue((self.dev / 'api').is_dir()); self.assertEqual(self.set_option('-gq', '@tweak'), '')

    def test_own_files_in_the_way_come_back(self):
        bin_ = self.home / '.local/bin'; bin_.mkdir(parents=True)
        (bin_ / 'tmux-find').write_text('#!/bin/sh\necho mine\n'); (bin_ / 'tmux-find').chmod(0o700)
        (bin_ / 'dev-session').symlink_to('../elsewhere')
        skill = self.home / '.claude/skills/ds/SKILL.md'; skill.parent.mkdir(parents=True); skill.write_text('mine\n')
        files = self.files()
        out = self.first_install()
        self.assertIn('Your own ~/.local/bin/tmux-find is kept in ~/.config/tmux-session-manager/replaced/', out); self.assertIn('Skipped /ds', out)
        self.assertIn('tmux-find --global', (bin_ / 'tmux-find').read_text())
        self.assertNotIn('is kept', self.setup_sh(self.work).stdout)
        self.assertIn('put back your own ~/.local/bin/tmux-find', self.uninstall())
        self.assert_same(self.files(), files)

    def test_with_pi(self):
        # An agent folder with a template of the user's own, and a running Pi session, which uninstall leaves alone.
        prompts = self.home / '.pi/agent/prompts'; prompts.mkdir(parents=True); (prompts / 'review.md').write_text('mine\n')
        self.conf.write_text(self.CONF); self.start_server(); files, server = self.files(), self.server()
        self.assertIn('add the same commands to %s, for Pi' % prompts, self.setup_sh(self.checkout_once(), ok=False).stdout)
        self.first_install()
        self.assertEqual({p.name for p in prompts.iterdir()}, {'review.md', 'dev-session.md', 'ds.md'})
        self.ds('p', '--pi', '--folder', str(self.dev), '--detach', exe=self.exe); self.wait_log('pi', 1)
        pane = ('list-panes', '-t', 'p:', '-F', '#{pane_pid} #{pane_dead}'); pid = self.tmux(*pane).stdout
        out = self.uninstall(); self.assertIn('~/.pi/agent/prompts/ds.md', out); self.assertIn('~/.pi/agent/prompts/dev-session.md', out)
        self.assertEqual(self.tmux(*pane).stdout, pid); os.kill(int(pid.split()[0]), 0)       # the agent itself, still running
        self.tmux('kill-session', '-t', '=p')
        self.assert_same(self.server(), server)
        self.assert_same({k: v for k, v in self.files().items() if not k.startswith('.local')}, files)

    def test_with_agy(self):
        # An agy folder with a skill of the user's own, and a running Antigravity session, which uninstall leaves alone.
        skills = self.home / '.gemini/antigravity-cli/skills'
        (skills / 'review').mkdir(parents=True); (skills / 'review/SKILL.md').write_text('mine\n')
        self.conf.write_text(self.CONF); self.start_server(); files, server = self.files(), self.server()
        self.assertIn('add the same commands to ~/.gemini/antigravity-cli/skills, for Antigravity', self.setup_sh(self.checkout_once(), ok=False).stdout)
        self.first_install(); self.assertEqual({p.name for p in skills.iterdir()}, {'review', 'dev-session', 'ds'})
        self.ds('x', '--agy', '--folder', str(self.dev), '--detach', exe=self.exe); self.wait_log('agy', 1)
        pane = ('list-panes', '-t', 'x:', '-F', '#{pane_pid} #{pane_dead}'); pid = self.tmux(*pane).stdout
        out = self.uninstall(); self.assertIn('~/.gemini/antigravity-cli/skills/ds/SKILL.md', out); self.assertIn('~/.gemini/antigravity-cli/skills/dev-session/SKILL.md', out)
        self.assertEqual(self.tmux(*pane).stdout, pid); os.kill(int(pid.split()[0]), 0)       # the agent itself, still running
        self.tmux('kill-session', '-t', '=x')
        self.assert_same(self.server(), server)
        self.assert_same({k: v for k, v in self.files().items() if not k.startswith(('.local', '.gemini/antigravity-cli/conversations', '.gemini/antigravity-cli/presence'))}, files)

    def test_pi_installed_moved_and_removed_after_the_install(self):
        agent, moved = self.home / '.pi/agent', self.tmp / 'other pi'                         # moved: outside the home folder
        self.assertNotIn('for Pi', self.setup_sh(self.checkout_once(), ok=False).stdout)
        self.first_install(); self.assertFalse((self.home / '.pi').exists())
        agent.mkdir(parents=True)
        self.ds('upgrade', exe=self.exe)                                                     # pi came later
        self.assertEqual({p.name for p in (agent / 'prompts').iterdir()}, {'dev-session.md', 'ds.md'})
        moved.mkdir(); self.env['PI_CODING_AGENT_DIR'] = str(moved); self.ds('upgrade', exe=self.exe)
        theirs = moved / 'prompts/ds.md'; theirs.write_text(theirs.read_text() + 'my note\n')
        out = self.setup_sh(self.work).stdout; self.assertIn('%s was changed since it was installed' % theirs, out)
        theirs.write_text('mine\n'); self.assertIn('Skipped /ds: %s' % theirs, self.setup_sh(self.work).stdout)
        del self.env['PI_CODING_AGENT_DIR']
        out = self.uninstall()                                                              # finds both places
        self.assertIn("%s, which is not dev-session's" % theirs, out)
        self.assertEqual([p.name for p in (moved / 'prompts').iterdir()], ['ds.md']); self.assertEqual(theirs.read_text(), 'mine\n')
        self.assertEqual(list(agent.iterdir()), [])                                         # prompts/ was made by setup
        self.setup_sh(self.work, '--yes'); shutil.rmtree(self.home / '.pi')
        self.assertNotIn('.pi', self.uninstall()); self.assertFalse((self.home / '.pi').exists()); self.assertFalse(self.exe.exists())

    def test_with_codex(self):
        # A Codex folder with a skill of the user's own, and a running Codex session, which uninstall leaves alone.
        skills, moved = self.home / '.codex/skills', self.tmp / 'other codex'
        (skills / 'review').mkdir(parents=True); (skills / 'review/SKILL.md').write_text('mine\n')
        self.conf.write_text(self.CONF); self.start_server(); files, server = self.files(), self.server()
        self.assertIn('add the same commands to %s, for Codex' % skills, self.setup_sh(self.checkout_once(), ok=False).stdout)
        self.first_install(); self.assertEqual({p.name for p in skills.iterdir()}, {'review', 'dev-session', 'ds'})
        moved.mkdir(); self.ds('upgrade', exe=self.exe, env=dict(self.env, CODEX_HOME=str(moved))); self.assertTrue((moved / 'skills/ds/agents/openai.yaml').exists())
        self.ds('x', '--codex', '--folder', str(self.dev), '--detach', exe=self.exe); Codex.cid(self, 'x')
        pane = ('list-panes', '-t', 'x:', '-F', '#{pane_pid} #{pane_dead}'); pid = self.tmux(*pane).stdout
        out = self.uninstall(); self.assertIn('~/.codex/skills/ds/SKILL.md', out); self.assertIn('~/.codex/skills/dev-session/agents/openai.yaml', out)
        self.assertEqual(self.tmux(*pane).stdout, pid); os.kill(int(pid.split()[0]), 0)       # the agent itself, still running
        self.tmux('kill-session', '-t', '=x'); self.assertEqual(list(moved.iterdir()), [])
        self.assert_same(self.server(), server)
        self.assert_same({k: v for k, v in self.files().items() if not k.startswith(('.local', '.codex/thread-writer-locks'))}, files)

    def test_file_the_user_put_there_since_stays(self):
        self.first_install()
        mine = self.home / '.local/bin/tmux-find'; mine.unlink(); mine.write_text('mine\n')
        keys = self.cfg / 'keys.txt'; keys.write_text(keys.read_text() + 'my note\n')
        out = self.uninstall()
        self.assertIn("~/.local/bin/tmux-find, which is not dev-session's", out); self.assertEqual(mine.read_text(), 'mine\n')
        self.assertIn('keys.txt was changed since it was installed', out)
        self.assertTrue(any('my note' in p.read_text() for p in (self.cfg / 'replaced').iterdir()))

    def test_asks_first(self):
        self.first_install()
        before = self.files()
        r = self.ds('uninstall', exe=self.exe, ok=False)
        self.assertEqual(r.returncode, 1); self.assertIn('add --yes', r.stderr); self.assertIn('It will:', r.stdout); self.assertIn('It leaves:', r.stdout)
        p, master, screen = self.start_tty('uninstall', exe=self.exe)
        wait_for(lambda: 'Uninstall? [y/N]' in screen(), what='question'); self.key(master, 'n\r'); p.wait(20)
        self.assertEqual(self.files(), before)
        p, master, screen = self.start_tty('uninstall', exe=self.exe)
        wait_for(lambda: 'Uninstall? [y/N]' in screen(), what='question'); self.key(master, 'y\r')
        self.assertEqual(p.wait(60), 0, screen()); self.assertFalse(self.exe.exists())
        self.assertIn('--purge is only for uninstall', self.ds('list', '--purge', ok=False).stderr)

    def test_login_hook_is_removed_but_never_stopped(self):
        self.first_install()
        self.assertEqual(len([p for p in self.files() if 'tmux-session-manager' in p and ('LaunchAgents' in p or 'systemd' in p)]), 1)
        self.uninstall()
        self.assertEqual([p for p in self.files() if 'LaunchAgents' in p or 'systemd' in p], [])
        if sys.platform == 'darwin': self.assertEqual(self.log('launchctl')[-1][0], 'bootout')
        else:
            self.assertIn(['--user', 'disable', 'tmux-session-manager-restore.service'], self.log('systemctl'))
            self.assertFalse([c for c in self.log('systemctl') if 'stop' in c or ('--now' in c and 'tmux-session-manager-restore.service' in c)])

    def test_sessions_nobody_is_attached_to_stay(self):
        """The user's own destroy-unattached, which an older install replaced, must not close what runs now."""
        self.old_install('set -g destroy-unattached on\n')
        self.ds('api', '--folder', str(self.dev), '--detach', exe=self.exe)
        self.uninstall()
        self.assertIn('api', self.sessions()); self.assertEqual(self.set_option('-g', 'destroy-unattached'), 'on')

    def test_first_install_asks_and_later_ones_do_not(self):
        _, work = self.checkout()
        r = self.setup_sh(work, ok=False)
        self.assertEqual(r.returncode, 1); self.assertIn('It will:', r.stdout); self.assertIn('setup.sh --yes', r.stdout)
        self.assertEqual(self.files(), {})
        for answer, code in (('n\r', 1), ('y\r', 0)):
            master, slave = pty.openpty()
            p = subprocess.Popen(['bash', str(work / 'setup.sh')], env=self.env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True); os.close(slave)
            out = []
            def read(fd=master, out=out):
                while True:
                    try: data = os.read(fd, 4096)
                    except OSError: return
                    if not data: return
                    out.append(data.decode(errors='replace'))
            t = threading.Thread(target=read, daemon=True); t.start()
            wait_for(lambda out=out: 'Install? [y/N]' in ''.join(out), what='question'); os.write(master, answer.encode())
            self.assertEqual(p.wait(60), code, ''.join(out)); t.join(5); os.close(master)
            self.assertEqual(self.exe.exists(), code == 0)
        self.assertNotIn('It will:', self.setup_sh(work).stdout)
        self.assertNotIn('It will:', self.ds('upgrade', exe=self.exe).stdout)

    def test_on_another_machine(self):
        self.first_install()
        (self.rhome / '.config/tmux-session-manager/dev_root').unlink()
        (self.rhome / '.tmux.conf').write_text('set -g mouse off\n')
        self.ds('machine', 'add', 'box', 'user@box', exe=self.exe)
        self.assertTrue((self.rhome / '.local/bin/dev-session').exists())
        r = self.ds('uninstall', '--machine', 'box', exe=self.exe, ok=False)
        self.assertIn('add --yes', r.stdout + r.stderr); self.assertTrue((self.rhome / '.local/bin/dev-session').exists())
        listed = self.home / '.config/tmux-session-manager/machines.json'
        self.assertIn('box', json.loads(listed.read_text()))            # nothing was removed, so it stays
        r = self.ds('uninstall', '--machine', 'box', '--yes', exe=self.exe)
        self.assertIn('dev-session machine add box user@box', r.stdout); self.assertEqual(json.loads(listed.read_text()), {})
        self.assertEqual((self.rhome / '.tmux.conf').read_text(), 'set -g mouse off\n')
        self.assertEqual([str(p) for p in self.rhome.rglob('*') if 'dev-session' in p.name or ('tmux-session-manager' in p.name and p.name != 'tmux-session-manager')], [])
        self.assertFalse((self.rhome / '.local/share/tmux-session-manager').exists())
        self.assertTrue(self.exe.exists())

    def test_machine_where_it_is_already_gone(self):
        self.first_install()
        self.ds('machine', 'add', 'box', 'user@box', exe=self.exe)
        (self.rhome / '.local/bin/dev-session').unlink()
        listed = self.home / '.config/tmux-session-manager/machines.json'; m = json.loads(listed.read_text())
        m['box']['run_as'] = 'me'; listed.write_text(json.dumps(m))
        r = self.ds('uninstall', '--machine', 'box', exe=self.exe)
        self.assertIn('box is no longer in your list', r.stdout); self.assertIn('machine add box user@box --run-as me', r.stdout)
        self.assertEqual(json.loads((self.home / '.config/tmux-session-manager/machines.json').read_text()), {})

    def test_machine_that_is_too_old_to_uninstall(self):
        self.first_install()
        self.ds('machine', 'add', 'box', 'user@box', exe=self.exe)
        (self.rhome / '.local/bin/dev-session').write_text('#!/bin/sh\necho "usage: dev-session"; echo "$@" >> "$STUB_LOG/old"\n')
        r = self.ds('uninstall', '--machine', 'box', '--yes', exe=self.exe, ok=False)
        self.assertIn('dev-session upgrade --machine box', r.stderr); self.assertEqual((self.logs / 'old').read_text(), '--help\n')

    def test_server_with_a_config_of_its_own(self):
        """tmux -f FILE doesn't read ~/.tmux.conf."""
        mine = self.home / 'my.conf'; mine.write_text(self.CONF)
        r = self.tmux('-f', str(mine), 'new-session', '-d', '-s', 'work', 'exec sleep 600'); self.assertEqual(r.returncode, 0, r.stderr)
        server = self.server()
        self.first_install(); self.assertEqual((self.set_option('-g', 'prefix'), self.set_option('-g', 'status')), ('C-a', '2'))
        self.uninstall(); self.assert_same(self.server(), server)

    def test_programs_it_installed_are_named(self):
        out = self.first_install(); self.assertNotIn('It installed', self.ds('uninstall', exe=self.exe, ok=False).stdout)
        self.sh(sys.executable, str(self.exe), '_setup', str(self.work), 'tmux')
        self.assertIn('It installed: tmux', self.uninstall()); self.assertIn('Installed.', out)


class TmuxConfig(Env):
    def test_config_loads_and_bindings_go_through_dev_session(self):
        r = self.tmux('-f', str(ROOT / 'config/tmux.conf'), 'new-session', '-d', '-s', 'cfg')
        self.assertEqual(r.returncode, 0, r.stderr)
        keys = {line.split()[3]: line for line in self.tmux('list-keys', '-T', 'prefix').stdout.splitlines() if len(line.split()) > 3}
        self.assertIn('dev-session stop', keys['X'])
        self.assertIn('dev-session --popup open', keys['j'])
        self.assertIn('dev-session --popup new', keys['n'])
        self.assertIn('dev-session stop', keys['h'])
        self.assertIn('dev-session --popup open', keys['h'])
        self.assertIn('dev-session --popup new', keys['h'])
        self.assertNotIn('send-keys', keys['h'])

    def test_status_bar_marks_active_tab_and_shows_folder_and_branch(self):
        repo = self.repo('my project')
        self.sh('git', '-C', str(repo), 'switch', '-q', '-c', 'feature-x')
        self.tmux('-f', str(ROOT / 'config/tmux.conf'), 'new-session', '-d', '-s', 'api')
        self.tmux('new-session', '-d', '-s', 'docs', '-c', str(repo))
        screen, _press = self.attach_in_tmux('docs')
        wait_for(lambda: '48;5;111m  docs  ' in screen(), what='highlighted active tab')
        self.assertIn('48;5;238m  api  ', screen())
        wait_for(lambda: 'my project (feature-x)' in screen(), what='folder and branch')

    def test_ctrl_backslash_opens_hides_and_shows_a_terminal(self):
        self.tmux('-f', str(ROOT / 'config/tmux.conf'), 'new-session', '-d', '-s', 'api')
        screen, press = self.attach_in_tmux('api')
        def state(): return self.tmux('display-message', '-p', '-t', 'api:', '#{window_panes} #{window_zoomed_flag} #{pane_at_bottom}').stdout.strip()
        def panes(): return self.tmux('list-panes', '-t', 'api:', '-F', '#{pane_pid}').stdout.split()
        press('C-\\'); wait_for(lambda: state() == '2 0 1', what='terminal opened')
        before = panes()
        press('C-\\'); wait_for(lambda: state().startswith('2 1'), what='terminal hidden')
        press('C-\\'); wait_for(lambda: state() == '2 0 1', what='terminal shown again')
        self.assertEqual(panes(), before)                      # hidden, not restarted
        press('C-b'); press('h')                               # the menu entry does the same
        wait_for(lambda: 'Terminal below (Ctrl+\\)' in screen(), what='menu')
        press('t'); wait_for(lambda: state().startswith('2 1'), what='terminal hidden from the menu')

    def test_new_session_from_inside_tmux_is_registered(self):
        self.tmux('new-session', '-d', '-s', 'host')
        # What the Ctrl+B n popup runs.
        for name in ('fromkey', 'fromkez', 'lst'):             # close names are not typos here
            r = self.tmux('run-shell', '%s %s %s --new --detach' % (sys.executable, BIN, name))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(name, self.sessions())
        self.assertEqual(self.record('fromkey')['agent'], 'shell')


class ToolKeys(Env):
    '''Ctrl+B y, b, v, g, t, r and ? from config/tmux.conf, pressed in a real tmux client.'''
    def start(self, tools=()):
        '''Load the config with only the given tools (stubs) on the tmux server's PATH.'''
        bin_ = self.tmp / 'tools'; bin_.mkdir(exist_ok=True)
        sleep = shutil.which('sleep', path=self.env['PATH'])
        for name in tools:
            p = bin_ / name
            p.write_text('#!/bin/sh\nprintf "%%s\\n" "$@" > "$STUB_LOG/%s.args"\necho %s-stub\nexec %s 600\n' % (name, name, sleep))
            p.chmod(0o755)
        # tmux runs key commands with its global PATH. Give it only the programs the keys use, so a real
        # yazi, glow or vim (often in the same folder as tmux or less) is never found.
        for name in ('tmux', 'less'):
            (bin_ / name).symlink_to(shutil.which(name, path=self.env['PATH']))
        exe = self.home / '.local/bin/dev-session'; exe.parent.mkdir(parents=True, exist_ok=True); exe.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, BIN)); exe.chmod(0o755)
        (self.home / '.tmux.conf').write_text('source-file "%s"\n' % (ROOT / 'config/tmux.conf'))
        cfg = self.home / '.config/tmux-session-manager'; shutil.copy(ROOT / 'config/keys.txt', cfg / 'keys.txt')
        r = self.tmux('-f', str(self.home / '.tmux.conf'), 'new-session', '-d', '-s', 'api', '-x', '200', '-y', '28')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.tmux('set-environment', '-g', 'PATH', str(bin_))
        self.tmux('set-option', '-g', 'display-time', '10000')   # long enough to read the message off the screen
        self.screen, self.press = self.attach_in_tmux('api')

    def panes(self):
        return self.tmux('list-panes', '-t', 'api:', '-F', '#{pane_id} #{pane_at_left} #{@dev-session-yazi}').stdout.splitlines()

    def key(self, key):
        self.press('C-b'); self.press(key)

    def test_keys_are_bound_and_in_the_menu(self):
        self.start()
        keys = {line.split()[3]: line for line in self.tmux('list-keys', '-T', 'prefix').stdout.splitlines() if len(line.split()) > 3}
        for key, text in (('y', 'yazi'), ('b', 'yazi --client-id 1'), ('v', 'vim'), ('g', 'glow -p'),
                          ('f', 'tmux-find'), ('F', 'tmux-find --global'), ('t', 'tmux -L scratch'), ('r', 'dev-session --reload'), ('?', 'keys.txt')):
            self.assertIn(text, keys[key], key)
        for key in 'fFybvgtr?':
            self.assertIn('(Ctrl+B %s)' % key, keys['h'])
        self.key('h'); wait_for(lambda: 'Files in a popup: yazi (Ctrl+B y)' in self.screen(), what='menu')
        self.press('y'); wait_for(lambda: 'Ctrl+B y needs yazi' in self.screen(), what='offer from the menu')

    def brew(self, script='exit 0'):
        '''A Homebrew that only writes down what it is asked for, and runs script.'''
        p = self.tmp / 'tools/brew'; p.write_text('#!/bin/sh\necho "$@" >> "$STUB_LOG/brew"\n%s\n' % script); p.chmod(0o755)

    def test_missing_tool_offers_to_install_it(self):
        self.start(); self.brew()
        for key, tools, cmd in (('y', 'yazi', 'yazi'), ('b', 'yazi', 'yazi'), ('v', 'vim', 'vim'), ('g', 'glow', 'glow'),
                                ('f', 'fd and fzf', 'fd fzf'), ('F', 'fd and fzf', 'fd fzf')):
            before = self.panes()
            self.key(key)
            wait_for(lambda: 'Press i to install' in self.screen(), what=key + ' offer')
            self.assertIn('Ctrl+B %s needs %s, not installed on ' % (key, tools), self.screen())
            self.assertIn('brew install ' + cmd, self.screen())
            self.assertEqual('bat and nvim' in self.screen(), key in 'fF')
            self.press('n'); wait_for(lambda: 'Press i to install' not in self.screen(), what='popup closed')
            self.assertEqual(self.panes(), before)
        self.assertFalse((self.logs / 'brew').exists())              # nothing was installed

    def test_i_installs_the_tool_and_then_opens_it(self):
        self.start(['made-yazi', 'made-glow'])
        t = self.tmp / 'tools'
        self.brew('/bin/mv "%s/made-$2" "%s/$2"' % (t, t))
        self.key('y'); wait_for(lambda: 'Press i to install' in self.screen(), what='offer')
        self.press('i'); wait_for(lambda: 'made-yazi-stub' in self.screen(), what='yazi opened')
        self.assertEqual((self.logs / 'brew').read_text(), 'install yazi\n')
        self.press('C-c'); wait_for(lambda: 'made-yazi-stub' not in self.screen(), what='popup closed')
        (t / 'yazi').rename(t / 'made-yazi')
        self.key('b'); wait_for(lambda: 'Press i to install' in self.screen(), what='offer again')
        self.press('i'); wait_for(lambda: len(self.panes()) == 2, what='yazi pane beside')
        self.key('g'); wait_for(lambda: 'Press i to install' in self.screen(), what='glow offer')
        self.press('i'); wait_for(lambda: 'File path:' in self.screen(), what='prompt for glow')

    def test_failed_install_says_so(self):
        self.start(); self.brew('exit 1')
        self.key('g'); wait_for(lambda: 'Press i to install' in self.screen(), what='offer')
        self.press('i'); wait_for(lambda: 'That did not work.' in self.screen(), what='failure')
        self.press('n'); wait_for(lambda: 'That did not work.' not in self.screen(), what='popup closed')
        self.assertEqual(len(self.panes()), 1)

    def test_b_opens_yazi_beside_and_closes_only_that_pane(self):
        self.start(['yazi'])
        self.tmux('set-option', '-g', 'pane-base-index', '1')       # as some people's own config sets it
        self.press('C-\\'); wait_for(lambda: len(self.panes()) == 2, what='terminal below')
        before = [p.split()[0] for p in self.panes()]
        self.key('b'); wait_for(lambda: len(self.panes()) == 3, what='yazi pane')
        yazi = [p.split() for p in self.panes() if p.split()[0] not in before]
        self.assertEqual(yazi[0][1:], ['1', '1'])                   # at the left, marked
        wait_for(lambda: (self.logs / 'yazi.args').exists(), what='yazi started')
        self.assertEqual((self.logs / 'yazi.args').read_text().split(), ['--client-id', '1'])
        self.tmux('select-pane', '-t', before[0])                     # from another pane: it still closes yazi
        self.key('b'); wait_for(lambda: len(self.panes()) == 2, what='yazi closed')
        self.assertEqual([p.split()[0] for p in self.panes()], before)
        self.key('b'); wait_for(lambda: len(self.panes()) == 3, what='yazi again')
        self.key('h'); wait_for(lambda: 'Files beside: yazi (Ctrl+B b)' in self.screen(), what='menu')
        self.press('b'); wait_for(lambda: len(self.panes()) == 2, what='yazi closed from the menu')

    def test_y_and_g_run_the_tool(self):
        self.start(['yazi', 'glow'])
        self.key('y'); wait_for(lambda: 'yazi-stub' in self.screen(), what='yazi popup')
        self.assertEqual(len(self.panes()), 1)
        self.press('C-c'); wait_for(lambda: 'yazi-stub' not in self.screen(), what='popup closed')
        self.key('g'); wait_for(lambda: 'File path:' in self.screen(), what='prompt')
        self.press('-l', 'notes.md'); self.press('Enter')
        wait_for(lambda: (self.logs / 'glow.args').exists(), what='glow started')
        self.assertEqual((self.logs / 'glow.args').read_text().split(), ['-p', 'notes.md'])
        self.assertEqual(len(self.panes()), 2)

    def test_f_and_F_open_the_finder_in_the_right_folder(self):
        self.start(['fd', 'fzf'])
        finder = self.home / '.local/bin/tmux-find'; finder.parent.mkdir(parents=True, exist_ok=True)
        finder.touch(); finder.chmod(0o755)
        start = self.tmux('display-message', '-p', '-t', 'api:', '#{session_path}').stdout.strip()
        folder = (self.tmp / 'my folder'); folder.mkdir()
        self.tmux('new-window', '-t', 'api:', '-c', str(folder))
        wait_for(lambda: self.tmux('display-message', '-p', '-t', 'api:', '#{pane_current_path}').stdout.strip() == str(folder), what='shell in folder')
        for key, where, args in (('f', str(folder), ''), ('F', start, '--global')):
            out = self.logs / ('finder' + key)
            finder.write_text('#!/bin/sh\npwd > "%s.tmp"; echo "$*" >> "%s.tmp"; mv "%s.tmp" "%s"; echo finder-stub; read x\n' % ((out,) * 4))
            self.tmux('set-environment', '-g', 'PATH', str(self.tmp / 'tools') + ':/usr/bin:/bin')
            self.key(key); wait_for(lambda: 'finder-stub' in self.screen(), what=key + ' popup')
            got = out.read_text().split('\n')
            self.assertEqual((os.path.realpath(got[0]), got[1]), (os.path.realpath(where), args))
            self.press('Enter'); wait_for(lambda: 'finder-stub' not in self.screen(), what='popup closed')

    def test_t_shows_and_hides_a_scratch_terminal(self):
        self.start()
        self.addCleanup(subprocess.run, ['tmux', '-S', str(self.sock / ('tmux-%d' % os.getuid()) / 'scratch'), 'kill-server'], capture_output=True)
        def scratch_clients(): return self.tmux('-L', 'scratch', 'list-clients').stdout.strip()
        self.key('t'); wait_for(scratch_clients, what='scratch popup')
        self.key('t'); wait_for(lambda: not scratch_clients(), what='scratch hidden')
        self.assertIn('scratch', self.tmux('-L', 'scratch', 'list-sessions', '-F', '#S').stdout.split())   # still running
        self.key('t'); wait_for(scratch_clients, what='scratch shown again')

    def test_question_mark_opens_the_cheat_sheet(self):
        self.start()
        self.key('?'); wait_for(lambda: 'dev-session cheat sheet' in self.screen(), what='cheat sheet')
        self.press('q'); wait_for(lambda: 'dev-session cheat sheet' not in self.screen(), what='sheet closed')

    def test_r_reloads_the_config(self):
        self.start()
        self.tmux('bind-key', 'j', 'display-message', 'changed')
        self.key('r'); wait_for(lambda: 'Config reloaded!' in self.screen(), what='reload message')
        self.assertIn('dev-session --popup open', self.tmux('list-keys', '-T', 'prefix', 'j').stdout)

    def test_window_and_split_keys(self):
        self.start()
        folder = self.tmp / 'my folder'; folder.mkdir()
        self.tmux('new-window', '-t', 'api:', '-c', str(folder))
        # Its shell has to be running before tmux can see its folder.
        wait_for(lambda: self.tmux('display-message', '-p', '-t', 'api:', '#{pane_current_path}').stdout.strip() == str(folder), what='shell in folder')
        def windows(): return self.tmux('list-windows', '-t', 'api:', '-F', '#I #{window_active}').stdout.split('\n')[:-1]
        self.assertEqual(windows(), ['1 0', '2 1'])                  # numbered from 1
        wid = self.tmux('display-message', '-p', '-t', 'api:', '#{window_id}').stdout.strip()
        def place(): return self.tmux('display-message', '-p', '-t', wid, '#I #{window_active}').stdout.strip()
        self.key('<'); wait_for(lambda: place() == '1 1', what='window moved left, still current')
        self.key('>'); wait_for(lambda: place() == '2 1', what='window moved right, still current')
        def panes(): return self.tmux('list-panes', '-t', wid, '-F', '#{pane_index} #{pane_at_left} #{pane_at_top} #{pane_active} #{pane_current_path}').stdout.splitlines()
        # Until a new pane's shell has changed folder, tmux reports the server's folder: wait for it.
        self.key('|'); wait_for(lambda: '1 1 1 1 %s' % folder in panes(), what='new pane on the left, current, same folder')
        self.assertEqual(len(panes()), 2)
        self.key('-'); wait_for(lambda: '2 1 0 1 %s' % folder in panes(), what='new pane below the left one, same folder')
        self.assertEqual(len(panes()), 3)
        self.key('W'); wait_for(lambda: self.tmux('show-window-options', '-v', '-t', wid, 'window-size').stdout.strip() == 'latest', what='window size')

    def test_settings(self):
        self.start()
        def opt(*a): return self.tmux('show-options', '-v', *a).stdout.strip()
        self.assertIn(opt('-s', 'default-terminal'), ('tmux-256color', 'screen-256color'))
        self.assertEqual((opt('-g', 'base-index'), opt('-gw', 'pane-base-index'), opt('-s', 'exit-empty'), opt('-s', 'set-clipboard'), opt('-s', 'extended-keys')), ('1', '1', 'off', 'on', 'on'))
        # tmux 3.5 and later have the option; older ones load the config without it, and without an error.
        self.assertIn(self.tmux('show-options', '-sqv', 'extended-keys-format').stdout.strip(), ('csi-u', ''))
        r = self.tmux('source-file', str(ROOT / 'config/tmux.conf')); self.assertEqual((r.returncode, r.stderr), (0, ''))
        for table in ('copy-mode', 'copy-mode-vi'):
            self.assertIn('copy-selection-and-cancel', self.tmux('list-keys', '-T', table, 'MouseDragEnd1Pane').stdout)
        self.tmux('source-file', str(ROOT / 'config/tmux.conf'))     # reloading doesn't add the same entries again
        self.assertEqual(opt('-s', 'terminal-features').splitlines().count('xterm*:clipboard'), 1)
        self.assertEqual(opt('-g', 'update-environment').splitlines().count('TERM_PROGRAM'), 1)


class Finder(Env):
    '''bin/tmux-find with stubs for fd, fzf and the programs that open a file.'''
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / 'finder'; self.bin.mkdir()
        self.dir = self.tmp / 'my project'; self.dir.mkdir()
        self.stub('fd', 'printf "%s\\n" "$@" > "$STUB_LOG/fd"\nprintf "%s\\n" "$FD_FINDS"\nexit ${FD_EXIT:-0}')
        self.stub('fzf', 'printf "%s\\n" "$@" > "$STUB_LOG/fzf"\ncat > "$STUB_LOG/list"\n[ -n "$PICK" ] || exit 130\necho "$PICK"')
        for name in ('nvim', 'yazi', 'bat'): self.stub(name, 'printf "%s\\n" "$@" > "$STUB_LOG/' + name + '"')

    def stub(self, name, body):
        p = self.bin / name; p.write_text('#!/bin/sh\n%s\n' % body); p.chmod(0o755)

    def find(self, *a, cwd=None, **env):
        for f in self.logs.iterdir(): f.unlink()
        # The stubs come first; a real fd, fzf or nvim of this machine stays behind them.
        return subprocess.run(['bash', str(ROOT / 'bin/tmux-find'), *a], cwd=cwd or self.dir, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              env={**self.env, 'PATH': str(self.bin) + ':/usr/bin:/bin', 'STUB_LOG': str(self.logs), **env}, timeout=30)

    def args(self, name): return (self.logs / name).read_text().splitlines()

    def test_a_file_opens_in_the_editor_and_a_folder_in_yazi(self):
        f = self.dir / 'a file.txt'; f.write_text('x')
        self.assertEqual(self.find(PICK=str(f)).returncode, 0)
        self.assertEqual(self.args('nvim'), [str(f)])
        self.assertEqual(os.path.realpath(self.args('fd')[-1]), os.path.realpath(self.dir))
        self.assertEqual(self.find(PICK=str(self.dir)).returncode, 0)
        self.assertEqual(self.args('yazi'), [str(self.dir)])
        r = self.find()                                              # Esc
        self.assertEqual((r.returncode, r.stdout, [n for n in ('nvim', 'yazi') if (self.logs / n).exists()]), (0, '', []))

    def test_a_pick_opens_though_fd_failed(self):
        f = self.dir / 'a.txt'; f.write_text('x')                    # a folder it can't read, or the pick came before it was done
        self.assertEqual(self.find(PICK=str(f), FD_EXIT='1').returncode, 0)
        self.assertEqual(self.args('nvim'), [str(f)])

    def test_listed_folders_and_excludes(self):
        one, two = self.home / 'one', self.dir / 'src'; one.mkdir(); two.mkdir()
        (self.dir / 'x.log').write_text('')                          # an unquoted *.log would become this
        (self.dir / '.tmux.find.conf').write_text('# mine\n~/one\n  ./src  \n\n!*.log\n~/missing')
        r = self.find('--global')
        self.assertEqual(r.returncode, 0, r.stderr)
        fd = self.args('fd')
        self.assertEqual([os.path.realpath(x) for x in fd[-2:]], [os.path.realpath(one), os.path.realpath(two)])
        self.assertEqual(fd[fd.index('*.log') - 1], '--exclude')
        reload = next(x for x in self.args('fzf') if x.startswith('ctrl-f:')).split('reload(', 1)[1][:-1]
        subprocess.run(['sh', '-c', reload], cwd=self.dir, env={**self.env, 'PATH': str(self.bin) + ':/usr/bin:/bin', 'STUB_LOG': str(self.logs)}, check=True, capture_output=True)
        self.assertEqual(self.args('fd'), fd)                        # Ctrl+F lists the same again

    def test_folders_searched_without_a_list(self):
        def searched(*a, **kw):
            r = self.find(*a, **kw); self.assertEqual((r.returncode, r.stdout), (0, ''), r.stderr)
            return os.path.realpath(self.args('fd')[-1])
        home = os.path.realpath(self.home)
        self.assertEqual(searched('--global'), home); self.assertIn('/Library', self.args('fd'))
        sub = self.dir / 'src/deep'; sub.mkdir(parents=True)
        self.assertEqual(searched(cwd=sub), os.path.realpath(sub)); self.assertNotIn('/Library', self.args('fd'))   # not in a Git project
        subprocess.run(['git', 'init', '-q', str(self.dir)], check=True, env=self.env)
        self.assertEqual(searched(cwd=sub), os.path.realpath(self.dir))
        (self.dir / '.tmux.find.conf').write_text('!build\n')         # excludes, but no folders
        self.assertEqual(searched('--global'), home); self.assertIn('build', self.args('fd'))
        self.assertEqual(searched(cwd=sub), os.path.realpath(self.dir)); self.assertIn('build', self.args('fd'))

    def test_regex_search_turns_fzf_matching_off(self):
        self.find()
        binds = [x for x in self.args('fzf') if x.startswith('ctrl-')]
        self.assertIn('+disable-search+reload(', next(x for x in binds if x.startswith('ctrl-r:')))
        self.assertIn('+enable-search+reload(', next(x for x in binds if x.startswith('ctrl-f:')))

    def test_debian_names(self):
        (self.bin / 'fd').rename(self.bin / 'fdfind')
        if shutil.which('fd', path='/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin'): self.skipTest('a real fd is installed')
        f = self.dir / 'a.txt'; f.write_text('x')
        self.assertEqual(self.find(PICK=str(f)).returncode, 0)
        self.assertEqual(self.args('nvim'), [str(f)])


class Tools(Env):
    '''dev-session tools, with stub package managers.'''
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / 'pkg'; self.bin.mkdir()
        self.penv = dict(self.env, PATH=str(self.bin))

    def stub(self, *names):
        for name in names:
            p = self.bin / name; p.write_text('#!/bin/sh\necho "%s $*" >> "$STUB_LOG/installs"\n[ "${0##*/}" != sudo ] || "$@"\n' % name); p.chmod(0o755)

    def tools(self, *a):
        return subprocess.run([sys.executable, str(BIN), 'tools', *a], env=self.penv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)

    def test_lists_and_installs_with_homebrew(self):
        self.stub('brew', 'fd', 'fzf', 'bat', 'nvim', 'yazi', 'vim')
        with_glow = shutil.which('glow', path='/opt/homebrew/bin:/usr/local/bin') and sys.platform == 'darwin'
        r = self.tools()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r'(?m)^fzf +installed +Ctrl\+B f F')
        self.assertFalse((self.logs / 'installs').exists())          # it only shows how, without a terminal
        if with_glow: self.skipTest('a real glow is installed')
        self.assertRegex(r.stdout, r'(?m)^glow +not installed +Ctrl\+B g')
        self.assertIn('  brew install glow\n', r.stdout)
        self.assertEqual(self.tools('--yes').returncode, 0)
        self.assertEqual((self.logs / 'installs').read_text(), 'brew install glow\n')

    @unittest.skipIf(sys.platform == 'darwin', 'apt is for Linux')
    def test_apt_and_tools_without_a_package(self):
        self.stub('apt-get', 'sudo', 'fzf', 'vim')
        r = self.tools('--yes')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('apt-get install -y fd-find bat neovim', r.stdout)
        for t in ('yazi', 'glow'): self.assertIn('%s: no package for this machine. See https://' % t, r.stdout)
        self.assertIn('apt-get update\n', (self.logs / 'installs').read_text())
        self.assertIn('apt-get install -y fd-find bat neovim\n', (self.logs / 'installs').read_text())

    def test_every_key_that_needs_a_tool_offers_it(self):
        conf = (ROOT / 'config/tmux.conf').read_text()
        keys = re.search(r'^KEY_TOOLS = \{.*?^\}', BIN.read_text(), re.M | re.S).group()
        want = set(re.findall(r"'(\w)': \(\[", keys))
        self.assertEqual(set(re.findall(r'--tools-for (\w)', conf)), want)
        for k in want: self.assertEqual(conf.count('--tools-for %s"' % k), 2, k)      # the key and the menu


class CheatSheet(unittest.TestCase):
    '''config/keys.txt lists every key config/tmux.conf binds, so it can't drift from it.'''
    def test_every_bound_key_is_in_the_sheet(self):
        sheet = (ROOT / 'config/keys.txt').read_text()
        conf = (ROOT / 'config/tmux.conf').read_text()
        names = {'MouseDown1Status': 'Click a tab', "'C-\\'": 'Ctrl+\\', 'MouseDragEnd1Pane': 'Drag with the mouse'}
        found = []
        for m in re.finditer(r'^bind-key( -n| -T \S+)? (\S+)', conf, re.M):
            key = m.group(2)
            if key in names: want = names[key]
            elif m.group(1): want = key.replace('C-', 'Ctrl+').replace('S-', 'Shift+').replace('M-', 'Alt+').replace('Alt+b', 'Alt+B')
            else: want = 'Ctrl+B ' + key
            found.append(want)
            self.assertIn('  %s ' % want, sheet, 'config/tmux.conf binds %s but config/keys.txt has no %r' % (key, want))
        self.assertGreaterEqual(len(found), 15)
        self.assertIn('  Alt+B ', sheet)                               # prefix2
        for key in re.findall(r'\(Ctrl\+B (\S+)\)', conf):            # the Ctrl+B h menu
            self.assertIn('  Ctrl+B %s ' % key, sheet)


class PopupKeys(MachineHelpers):
    '''Ctrl+B j and n, pressed in a real tmux client.'''
    def start(self, *others):
        exe = self.home / '.local/bin/dev-session'; exe.parent.mkdir(parents=True)
        exe.write_text('#!/bin/sh\nexec %s %s "$@"\n' % (sys.executable, BIN)); exe.chmod(0o755)
        self.tmux('-f', str(ROOT / 'config/tmux.conf'), 'new-session', '-d', '-s', 'base')
        for name in others: self.ds(name, '--detach')
        self.screen, self.press = self.attach_in_tmux('base')

    def popup(self, key, ready):
        self.press('C-b'); self.press(key)
        wait_for(lambda: ready in self.screen(), what='popup')

    def current(self, sock=None):
        return self.tmux('list-clients', '-F', '#{client_session}', sock=sock).stdout.split()

    def shows(self, text): wait_for(lambda: text in self.screen(), what=repr(text))
    def lands_in(self, name, sock=None):
        wait_for(lambda: self.current(sock) == [name], what='client in ' + name)
        wait_for(lambda: 'Esc: close' not in self.screen(), what='popup closed')   # until then it takes the keys

    def test_filter_and_open(self):
        self.start('api', 'docs')
        self.popup('j', 'Type to find'); self.press('-l', 'doc'); self.shows('Run: dev-session doc')
        self.press('Enter'); self.lands_in('docs')

    def test_arrow_keys_and_escape(self):
        self.start('api', 'docs')
        self.popup('j', 'Type to find'); self.press('Down'); self.press('Enter'); self.lands_in('docs')
        self.popup('j', 'Type to find'); self.press('Escape')
        wait_for(lambda: 'Type to find' not in self.screen(), what='popup closed')
        self.assertEqual(self.current(), ['docs'])

    def test_typed_command_starts_agent_in_worktree(self):
        self.repo('api'); self.start()
        self.popup('j', 'Type to find'); self.press('-l', 'codex --claude --wt --folder api'); self.press('Enter')
        self.lands_in('codex')
        v = self.record('codex'); self.assertEqual((v['agent'], v['cwd']), ('claude', str(self.dev / 'api-wt-codex')))

    def test_worktree_of_the_project_in_the_tab(self):
        self.repo('api'); self.start('api')
        self.popup('j', 'Type to find'); self.press('-l', 'api'); self.press('Enter'); self.lands_in('api')
        self.popup('n', 'New session: NAME'); self.press('-l', 'web --wt'); self.press('Enter'); self.lands_in('web')
        self.assertEqual(self.record('web')['cwd'], str(self.dev / 'api-wt-web'))

    def test_mistake_stays_in_popup_to_correct(self):
        self.repo('api'); self.start()
        self.popup('j', 'Type to find'); self.press('-l', 'web --wt --folder apy'); self.press('Enter')
        self.shows('Folder not found')
        self.press('BSpace'); self.press('-l', 'i'); self.press('Enter'); self.lands_in('web')
        self.assertEqual(self.record('web')['cwd'], str(self.dev / 'api-wt-web'))

    def test_other_commands_show_their_output(self):
        self.start('api')
        self.popup('j', 'Type to find'); self.press('-l', 'stop api'); self.press('Enter')
        self.shows('Stop api? [y/N]'); self.press('-l', 'y'); self.press('Enter')
        self.shows('Press Enter to go back'); self.assertEqual(self.sessions(), {'base'})

    def test_rm_in_the_popup(self):
        self.start('api')
        self.popup('j', 'Type to find'); self.press('-l', 'rm api'); self.press('Enter')
        self.shows('Remove api?'); self.press('-l', 'y'); self.press('Enter')
        self.shows('Press Enter to go back'); self.assertEqual(self.sessions(), {'base'})
        self.assertFalse((self.data / 'api.json').exists())

    def test_new_session_popup_takes_any_name_and_options(self):
        self.repo('api'); self.start('worker')
        self.popup('n', 'New session: NAME'); self.press('-l', 'workr'); self.press('Enter'); self.lands_in('workr')
        self.popup('n', 'New session: NAME'); self.press('-l', 'c --claude --folder api'); self.press('Enter'); self.lands_in('c')
        self.assertEqual(self.record('c')['agent'], 'claude')

    def tabs(self, *names):
        '''Wait until the tab bar shows exactly these sessions, in this order.'''
        def bar():
            return self.tmux('display-message', '-p', '-t', 'base:', '#{E:status-format[0]}').stdout
        wait_for(lambda: re.findall(r'range=session.*?  (\S.*?)  #\[default', bar()) == list(names), what='tabs %s' % (names,))
        def drawn():
            rows = [r for r in self.screen().splitlines() if all(n in r for n in names)]
            return any([r.index(n) for n in names] == sorted(r.index(n) for n in names) for r in rows)
        wait_for(drawn, what='tabs %s on screen' % (names,))

    def test_move_tabs(self):
        self.start('docs', 'api')
        self.tabs('base', 'docs', 'api')                           # new sessions go last, not by name
        self.press('C-S-Right'); self.tabs('docs', 'base', 'api')
        self.press('C-S-Right'); self.tabs('docs', 'api', 'base')
        self.assertEqual(self.current(), ['base'])                 # still in the same session
        self.press('C-b'); self.press('h'); self.shows('Move tab left'); self.press('<')
        self.tabs('docs', 'base', 'api')
        self.press('C-S-Left'); self.tabs('base', 'docs', 'api')
        self.press('C-S-Left'); self.press('C-S-Right'); self.tabs('docs', 'base', 'api')   # the end is the end
        self.tmux('new-session', '-d', '-s', 'a,b c'); self.tabs('docs', 'base', 'api', 'a,b c')   # not made by dev-session
        self.press('C-S-Right'); self.tabs('docs', 'api', 'base', 'a,b c')
        self.tmux('kill-session', '-t', '=a,b c'); self.tabs('docs', 'api', 'base')
        self.press('C-S-Left'); self.tabs('docs', 'base', 'api')
        self.ds('stop', 'docs', '--yes'); self.tabs('base', 'api')
        self.ds('docs', '--detach'); self.tabs('base', 'api', 'docs')                      # closed, so it starts over

    def test_quick_presses_move_tabs_in_order_even_while_busy(self):
        self.start('docs', 'api')
        done = self.logs / 'moves'
        (self.home / '.local/bin/dev-session').write_text(          # the first press is slow
            '#!/bin/sh\n[ "$2" = left ] && sleep 1\n%s %s "$@"\necho "$2" >> %s\n' % (sys.executable, BIN, done))
        with (self.data / '.lock').open('a') as busy:               # another dev-session is creating a worktree
            fcntl.flock(busy, fcntl.LOCK_EX)
            self.press('C-S-Left'); self.press('C-S-Right')
            wait_for(lambda: done.exists() and len(done.read_text().split()) == 2, what='both moves')
        self.assertEqual(done.read_text().split(), ['left', 'right'])
        self.tabs('docs', 'base', 'api')                            # left did nothing: base was first

    def test_tab_order_survives_reload_and_reboot(self):
        self.start('api', 'docs')
        self.ds('adopt', 'base'); self.press('C-S-Right'); self.tabs('api', 'base', 'docs')
        self.tmux('source-file', str(ROOT / 'config/tmux.conf')); self.tabs('api', 'base', 'docs')
        self.kill_server()
        self.ds('restore')
        pos = self.tmux('list-sessions', '-F', '#{@dev-session-tab-pos} #{session_name}').stdout.splitlines()
        self.assertEqual(sorted(pos), ['1 api', '2 base', '3 docs'])

    def test_small_terminal_does_not_shrink_the_window(self):
        self.start()
        def width(): return self.tmux('display-message', '-p', '-t', 'base:', '#{window_width}').stdout.strip()
        wait_for(lambda: width() == '200', what='desktop size')
        self.outer('new-session', '-d', '-s', 'phone', '-x', '50', '-y', '20',
                   'env -u TMUX TMUX_TMPDIR=%s tmux attach -t base' % self.sock)
        wait_for(lambda: len(self.current()) == 2, what='phone attached')
        self.outer('send-keys', '-t', 'phone', '-l', 'echo from-phone')   # now the most recently used terminal
        self.shows('from-phone')
        self.assertEqual(width(), '200')

    def test_session_on_another_machine_opens_unnested_and_detach_returns(self):
        self.machines(box='user@box'); self.ds('etl', '--detach', '--machine', 'box'); self.start()
        self.popup('j', 'Type to find'); self.press('-l', 'etl'); self.press('Enter')   # maybe before box has answered
        self.lands_in('etl', self.rsock)
        self.assertEqual(self.current(), [])                       # replaced the local client, not inside it
        self.press('C-b'); self.press('d'); self.lands_in('base')
        self.assertEqual(self.sessions(self.rsock), {'etl'})       # still running there
        self.assertEqual(self.sessions(), {'base'})

    def lose_connection(self):
        self.machines(box='flaky'); self.ds('etl', '--detach', '--machine', 'box'); self.start()
        self.popup('j', 'Type to find'); self.press('-l', 'etl'); self.press('Enter')
        self.shows('etl on box: disconnected. Enter: reconnect')
        flags = self.outer('display-message', '-p', '-t', 'o', '#{alternate_on} #{mouse_any_flag} #{cursor_flag}').stdout.strip()
        self.assertEqual(flags, '0 0 1')                           # the terminal is usable again

    def test_lost_connection_can_reconnect(self):
        self.lose_connection()
        (self.logs / 'back-online').touch()
        self.press('Enter'); self.lands_in('etl', self.rsock)
        self.press('C-b'); self.press('d'); self.lands_in('base')

    def test_lost_connection_can_go_back(self):
        self.lose_connection()
        self.press('-l', 'q'); self.press('Enter'); self.lands_in('base')

    def test_mistyped_remote_name_and_unreachable_machine(self):
        self.machines(box='user@box', gone='unreachable'); self.ds('etl-job', '--detach', '--machine', 'box'); self.start()
        self.popup('j', 'Type to find'); self.shows('etl-job'); self.shows('unreachable: gone')
        self.press('-l', 'etl-jbo'); self.press('Enter'); self.shows('Did you mean: dev-session etl-job')
        self.assertEqual(self.sessions(), {'base'})



PASTE_RUNNER = '''
import importlib.machinery, importlib.util, json, os, sys
loader = importlib.machinery.SourceFileLoader('ds', os.environ['DS_BIN'])
ds = importlib.util.module_from_spec(importlib.util.spec_from_loader('ds', loader)); loader.exec_module(ds)
def table(): return json.load(open(os.environ['STUB_LOG'] + '/processes.json'))       # [[name, tty, argv, reads the terminal]]
sys.platform = 'darwin'
ds.processes = lambda: [(i, p[0], p[1]) for i, p in enumerate(table())]
ds.process_argv = lambda i: table()[i][2]
ds.reads_terminal = lambda i, tty: table()[i][3]
ds.PASTE_LIMIT = int(os.environ.get('PASTE_LIMIT', ds.PASTE_LIMIT))
sys.argv = ['dev-session', 'paste']; ds.main()
'''
OSASCRIPT = LOG + '''
case "$*" in
  *NSPasteboard*) [ -e "$STUB_LOG/clip.png" ] && cp "$STUB_LOG/clip.png" "$5"; cat "$STUB_LOG/clip.json" ;;
  *"display notification"*) printf '%s' "$3" > "$STUB_LOG/notified" ;;
  *com.googlecode.iterm2*) [ "$3" = GUID ] && echo /dev/key-tty ;;
esac
'''
# Runs the remote command as another home, like the main stub, after noise such as a login script makes.
PASTE_SSH = '''#!/usr/bin/env bash
for last; do :; done
if [ "$1" = -G ]; then
  port=22; [ "$2" = -p ] && port=$3
  case "$last" in alias) last=user@10.0.0.1 ;; esac
  printf 'user %s\\nhostname %s\\nport %s\\n' "${last%%@*}" "${last#*@}" "$port"; exit
fi
''' + LOG.split('\n', 1)[1] + '''
[ -n "$SSH_FAILS" ] && { echo "Permission denied (publickey)." >&2; exit 255; }
echo "Welcome to the server"
[ -n "$SSH_SWITCH" ] && cp "$SSH_SWITCH" "$STUB_LOG/processes.json"
if [ -n "$SSH_CUTS" ]; then head -c "$SSH_CUTS" | HOME="$REMOTE_HOME" sh -c "$last"; exit $?; fi
HOME="$REMOTE_HOME" exec sh -c "$last"
'''


class Paste(Env):
    '''dev-session paste, as iTerm2 runs it: input and output are pipes, and what it prints gets typed.'''
    def setUp(self):
        super().setUp()
        for name, body in (('osascript', OSASCRIPT), ('ssh', PASTE_SSH)):
            p = self.tmp / 'stubs' / name; p.write_text(body); p.chmod(0o755)
        (self.tmp / 'runner.py').write_text(PASTE_RUNNER)
        self.pane()
        self.docs = self.tmp / 'my docs'; self.docs.mkdir()

    def pane(self, *rows):
        '''What runs in the terminal where the key is pressed. rows: (name, argv[, reads the terminal[, tty]])'''
        rows = [[r[0], r[3] if len(r) > 3 else '/dev/key-tty', r[1], r[2] if len(r) > 2 else True] for r in rows]
        (self.logs / 'processes.json').write_text(json.dumps(rows))

    def ssh(self, *args): self.pane(('bash', ['bash', 'wrapper']), ('ssh', ['ssh', *args]))
    def copy_image(self, data=b'\x89PNG image'):
        (self.logs / 'clip.png').write_bytes(data); (self.logs / 'clip.json').write_text('{"image": true}')
    def copy_files(self, *paths): (self.logs / 'clip.json').write_text(json.dumps({'files': [str(p) for p in paths]}))
    def file(self, name, text='x'):
        p = self.docs / name; p.write_text(text); return p

    def paste(self, **env):
        r = subprocess.run([sys.executable, str(self.tmp / 'runner.py')], capture_output=True, text=True, timeout=60, input='screen output\n',
                           env=dict(self.env, DS_BIN=str(BIN), **dict({'ITERM_SESSION_ID': 'w0t1p0:GUID'}, **env)), cwd=self.home)
        self.assertEqual(r.returncode == 0, bool(r.stdout), r.stderr)                # a path, or an error: never both
        self.assertNotIn('Traceback', r.stderr)
        return r.stdout

    def refused(self, why, **env):
        self.assertEqual(self.paste(**env), '')
        self.assertIn(why, (self.logs / 'notified').read_text())

    def pasted(self, home=None):
        d = (home or self.rhome) / '.cache/dev-session/pasted'
        return sorted(d.iterdir()) if d.exists() else []

    def test_image_to_the_machine_in_the_terminal(self):
        self.copy_image(); self.ssh('-t', '-o', 'ServerAliveInterval=15', 'user@box', 'sudo -i')
        out = self.paste()
        self.assertTrue(out.endswith('/image.png ')); path = pathlib.Path(out.strip())
        self.assertRegex(out, r'^[A-Za-z0-9_./ -]+$'); self.assertEqual(path.parent.parent, self.rhome / '.cache/dev-session/pasted')
        self.assertEqual(path.read_bytes(), b'\x89PNG image')
        self.assertEqual([p.stat().st_mode & 0o777 for p in (path, path.parent, path.parent.parent)], [0o600, 0o700, 0o700])
        self.assertEqual([p.name for p in path.parent.iterdir()], ['image.png'])
        self.assertEqual(self.pasted(self.home), []); self.assertEqual(self.log('sudo'), [])   # root can read the login account's file

    def test_connects_the_way_the_terminal_did(self):
        self.copy_image()
        self.ssh('-tp', '2222', '-L', '8080:localhost:80', '-i', '/keys/a b', '-o', 'ProxyCommand=nc $(touch x) %h', 'box', '-l', 'me', '--', 'tmux', 'attach')
        self.assertTrue(self.paste())
        argv = self.log('ssh')[0]; host = argv.index('--'); self.assertEqual(argv[host + 1], 'box')
        self.assertEqual(argv[host - 8:host], ['-p', '2222', '-i', '/keys/a b', '-o', 'ProxyCommand=nc $(touch x) %h', '-l', 'me'])
        self.assertNotIn('8080:localhost:80', argv); self.assertIn('BatchMode=yes', argv)

    def test_registered_machine_is_reached_the_registered_way(self):
        self.copy_image(); cfg = self.home / '.config/tmux-session-manager/machines.json'
        cfg.write_text(json.dumps({'other': {'host': 'user@10.0.0.2'}, 'box': {'host': 'alias', 'run_as': 'root'}}))
        def host(*args):
            (self.logs / 'ssh.log').unlink(missing_ok=True); self.ssh(*args); self.assertTrue(self.paste())
            argv = self.log('ssh')[0]; return argv[argv.index('--') + 1]
        self.assertEqual(host('-t', 'user@10.0.0.1', 'sudo -i'), 'alias')               # the alias has the key
        self.assertEqual(host('you@10.0.0.1'), 'you@10.0.0.1')                           # another account
        self.assertEqual(host('-p', '2222', 'user@10.0.0.1'), 'user@10.0.0.1')           # maybe another machine

    def test_account_from_sudo(self):
        self.copy_image()
        for command in ('sudo -H -u dev -- sh -lc x', 'sudo -iu dev', 'sudo --user=dev tmux attach'):
            (self.logs / 'sudo.log').unlink(missing_ok=True)
            self.ssh('-t', 'user@box', command); self.assertTrue(self.paste()); self.assertEqual(self.log('sudo')[0][:4], ['-H', '-u', 'dev', '--'])
        self.ssh('user@box', "sudo -u 'x;touch pwned' sh"); self.refused('which account')

    def test_files_go_before_the_icon_and_all_arrive(self):
        self.copy_image(); self.copy_files(self.file('Q3 report (final).pdf', 'one'), self.file('.env', 'two'), self.file('Env', 'three'), self.file("it's $(x).txt", 'four'))
        self.ssh('box')
        paths = self.paste().split(); self.assertEqual([pathlib.Path(p).read_text() for p in paths], ['one', 'two', 'three', 'four'])
        self.assertEqual([os.path.basename(p) for p in paths], ['Q3-report-final-.pdf', 'env', 'Env-2', 'it-s-x-.txt'])
        self.assertTrue(set(self.paste().split()).isdisjoint(paths))                  # again: nothing is overwritten
        self.assertEqual(len(self.pasted()), 2)

    def test_folder(self):
        d = self.docs / 'my project'; (d / 'src').mkdir(parents=True); (d / 'src/a b.txt').write_text('deep'); os.mkfifo(d / 'pipe')
        self.copy_files(d); self.ssh('box')
        path = pathlib.Path(self.paste().strip()); self.assertEqual(path.name, 'my-project')
        self.assertEqual((path / 'src/a b.txt').read_text(), 'deep'); self.assertFalse((path / 'pipe').exists())

    def test_on_this_mac(self):
        f = self.file("it's a file.txt"); self.copy_files(f, self.file('b.txt'))
        out = self.paste()
        self.assertEqual(shlex.split(out), [str(f), str(self.docs / 'b.txt')])        # the originals, escaped
        self.assertEqual((self.pasted(self.home), self.log('ssh')), ([], []))
        (self.docs / 'b\nc').write_text(''); self.copy_files(self.docs / 'b\nc'); self.refused('line break')
        self.copy_image(); path = pathlib.Path(self.paste().strip())
        self.assertEqual((path.read_bytes(), path.parent), (b'\x89PNG image', self.pasted(self.home)[0]))

    def test_ssh_run_by_a_program_is_not_the_terminal(self):
        self.copy_files(self.file('a.txt')); self.pane(('claude', ['claude']), ('ssh', ['ssh', 'git@host', 'git-upload-pack'], False))
        self.assertIn('a.txt', self.paste()); self.assertEqual(self.log('ssh'), [])

    def test_unsure_where_the_terminal_is(self):
        self.copy_image()
        self.pane(('mosh-client', ['mosh-client', 'x'])); self.refused("Can't tell which machine")
        self.pane(('ssh', ['ssh', 'a']), ('ssh', ['ssh', 'b'])); self.refused("Can't tell which machine")
        self.pane(('ssh', [])); self.refused("Can't tell which machine")
        self.pane(('tmux', ['tmux', 'attach'])); self.refused("Can't find the tmux pane")
        self.refused("Can't find the iTerm2 terminal", ITERM_SESSION_ID='w0t0p0:OTHER')
        self.assertEqual((self.log('ssh'), self.pasted()), ([], []))

    def test_pane_of_a_local_tmux(self):
        self.tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'base'); self.attach_in_tmux('base')
        client, pane = self.tmux('list-clients', '-F', '#{client_tty} #{pane_tty}').stdout.split()
        stub = self.tmp / 'stubs/osascript'; stub.write_text(stub.read_text().replace('/dev/key-tty', client))
        self.copy_files(self.file('a.txt'))
        tmux = ('tmux', ['tmux', 'attach', '-t', 'base'], True, client)
        self.pane(tmux); self.assertIn('my\\ docs/a.txt', self.paste())
        self.pane(tmux, ('ssh', ['ssh', 'box'], True, pane)); self.assertIn(str(self.rhome), self.paste())
        self.pane(tmux, ('ssh', ['ssh', 'box'], True, '/dev/other-pane')); self.assertIn('my\\ docs/a.txt', self.paste())

    def test_nothing_is_typed_after_changing_sessions(self):
        self.copy_image(); self.ssh('other'); other = self.logs / 'other.json'; (self.logs / 'processes.json').rename(other)
        self.ssh('box'); self.refused('You changed sessions', SSH_SWITCH=str(other))

    def test_failures_leave_nothing_behind(self):
        (self.logs / 'clip.json').write_text('{}'); self.ssh('box'); self.refused('no image or file')
        self.copy_files(self.file('a.txt', 'a' * 5000), self.file('b.txt', 'b' * 50000))
        self.refused('Permission denied', SSH_FAILS='1')
        self.refused('Could not copy to box', SSH_CUTS='5632')       # cut between files, where tar may see no error
        self.refused('Could not copy to box', SSH_CUTS='20000')
        self.refused('Too big', PASTE_LIMIT='50000')
        self.copy_files(self.docs / 'a.txt', self.docs / 'gone.txt'); self.refused('Not a file or folder')
        self.assertEqual(self.pasted(), [])

    def test_old_pastes_are_removed_and_nothing_else(self):
        d = self.rhome / '.cache/dev-session/pasted'; day = 86400
        for name, age in (('paste-old', 8), ('paste-new', 5), ('mine', 30)):
            (d / name).mkdir(parents=True); (d / name / 'f').touch(); os.utime(d / name, (time.time() - age * day,) * 2)
        (d / 'paste-file').touch(); os.utime(d / 'paste-file', (time.time() - 30 * day,) * 2)
        self.copy_image(); self.ssh('box'); self.assertTrue(self.paste())
        self.assertEqual([p.name for p in self.pasted() if not p.name.startswith('paste-2')], ['mine', 'paste-file', 'paste-new'])

    def test_typed_in_a_terminal_or_on_linux(self):
        master, slave = pty.openpty(); self.addCleanup(os.close, master)
        subprocess.run([sys.executable, str(BIN), 'paste'], env=self.env, stdin=subprocess.DEVNULL, stdout=slave, check=True)
        self.assertIn(b'Run Coprocess', os.read(master, 4096)); os.close(slave)
        if sys.platform != 'darwin':
            self.assertIn('only on a Mac', self.ds('paste', ok=False).stderr)

    @unittest.skipUnless(sys.platform == 'darwin', 'reads macOS processes')
    def test_reads_real_processes(self):
        # The real ssh, "connected" to a command that never answers. No network is used.
        argv = ['ssh', '-F', '/dev/null', '-o', "ProxyCommand=sh -c  'cat > /dev/null'", 'box', 'sudo -i', '']
        pid, master = pty.fork()
        if pid == 0: os.execv('/usr/bin/ssh', argv)
        self.addCleanup(os.close, master); self.addCleanup(os.waitpid, pid, 0); self.addCleanup(os.kill, pid, signal.SIGKILL)
        loader = importlib.machinery.SourceFileLoader('ds', str(BIN))
        ds = importlib.util.module_from_spec(importlib.util.spec_from_loader('ds', loader)); loader.exec_module(ds)
        row = wait_for(lambda: next((p for p in ds.processes() if p[0] == pid and p[1] == 'ssh'), None), what='ssh')
        self.assertEqual(ds.process_argv(pid), argv)
        self.assertTrue(ds.reads_terminal(pid, row[2])); self.assertFalse(ds.reads_terminal(pid, '/dev/ttysXXX'))

    @unittest.skipUnless(sys.platform == 'darwin', 'reads a macOS clipboard')
    def test_reads_a_real_clipboard(self):
        # A clipboard of its own, never the user's.
        name = 'dev-session-test-' + uuid.uuid4().hex
        loader = importlib.machinery.SourceFileLoader('ds', str(BIN))
        ds = importlib.util.module_from_spec(importlib.util.spec_from_loader('ds', loader)); loader.exec_module(ds)
        def js(body): return subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', "ObjC.import('AppKit'); const pb = $.NSPasteboard.pasteboardWithName('%s');" % name + body],
                                            check=True, capture_output=True, text=True)
        def read(to): return json.loads(subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', ds.CLIPBOARD_JS, str(to), name],
                                                       check=True, capture_output=True, text=True).stdout)
        self.addCleanup(js, 'pb.releaseGlobally')
        a, b, out = self.file('é (1).txt'), self.file('b.txt'), self.tmp / 'out.png'
        image = "const im = $.NSImage.alloc.initWithSize($.NSMakeSize(4, 4)); im.lockFocus; $.NSColor.redColor.set; $.NSRectFill($.NSMakeRect(0, 0, 4, 4)); im.unlockFocus;"
        item = ("function item(p) { const i = $.NSPasteboardItem.alloc.init; i.setStringForType($.NSURL.fileURLWithPath(p).absoluteString, 'public.file-url');"
                " i.setDataForType(im.TIFFRepresentation, 'public.tiff'); return i; } pb.clearContents; pb.writeObjects($([%s]));")
        js(image + item % ', '.join('item(%s)' % json.dumps(str(p)) for p in (a, b)))
        files = read(out)['files']; self.assertEqual(len(files), 2); self.assertFalse(out.exists())
        self.assertTrue(os.path.samefile(files[0], a) and os.path.samefile(files[1], b))   # macOS may spell é differently
        js(image + "pb.clearContents; pb.setDataForType(im.TIFFRepresentation, 'public.tiff');")
        self.assertEqual(read(out), {'image': True}); self.assertEqual(out.read_bytes()[:8], b'\x89PNG\r\n\x1a\n')
        js("pb.clearContents; pb.setStringForType('text', 'public.utf8-plain-text');"); self.assertEqual(read(out), {})


if __name__ == '__main__':
    unittest.main()
