"""Install the login/boot hook that runs `dev-session restore`.

Also removes the 5-minute backup job installed by earlier versions.
"""
import os, pathlib, plistlib, shutil, subprocess, sys
h=pathlib.Path.home()
exe=str(h/'.local/bin/dev-session')
def run(*args): subprocess.run(args,check=True)
def quiet(*args): return subprocess.run(args,capture_output=True).returncode
if sys.platform=='darwin':
    d=h/'Library/LaunchAgents'; d.mkdir(parents=True,exist_ok=True)
    domain='gui/'+str(os.getuid())
    old='com.tmux-session-manager.backup'
    quiet('launchctl','bootout',domain+'/'+old); (d/(old+'.plist')).unlink(missing_ok=True)
    label='com.tmux-session-manager.restore'
    p=d/(label+'.plist')
    # AbandonProcessGroup keeps the tmux server alive after the job exits.
    p.write_bytes(plistlib.dumps(dict(Label=label,ProgramArguments=[exe,'restore'],RunAtLoad=True,AbandonProcessGroup=True,
        EnvironmentVariables={'PATH':'/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:'+str(h/'.local/bin')})))
    # Bootstrapping runs it now; restore is a no-op while tmux is running.
    quiet('launchctl','bootout',domain+'/'+label)
    run('launchctl','bootstrap',domain,str(p))
elif sys.platform.startswith('linux') and shutil.which('systemctl'):
    root=os.getuid()==0
    d=pathlib.Path('/etc/systemd/system') if root else h/'.config/systemd/user'
    d.mkdir(parents=True,exist_ok=True)
    ctl=['systemctl']+([] if root else ['--user'])
    quiet(*ctl,'disable','--now','tmux-session-manager-backup.timer')
    for old in ('tmux-session-manager-backup.service','tmux-session-manager-backup.timer'): (d/old).unlink(missing_ok=True)
    (d/'tmux-session-manager-restore.service').write_text('[Unit]\nDescription=Restore dev-session tmux sessions\nAfter=local-fs.target\n[Service]\nType=oneshot\nExecStart="'+exe+'" restore\nRemainAfterExit=yes\n[Install]\nWantedBy='+('multi-user.target' if root else 'default.target')+'\n')
    run(*ctl,'daemon-reload')
    run(*ctl,'enable','tmux-session-manager-restore.service')
else: print('No restore hook for this platform; run dev-session restore after reboot.')
# Report (never change) other snapshot services such as existing Olares ones.
subprocess.run([exe,'doctor','--snapshots-only'],check=False)
