"""Does a change that the user sends during /goal in Claude Code reach the part that decides?

Needs Python 3, `pip install pexpect`, and the `claude` program (tested with 2.1.358 on Linux).
Usage: python3 run_claude_code.py [path to claude]
Uses a temporary home folder and project and a stand-in model on 127.0.0.1:8096. No account is used.
"""
import json, os, pathlib, shutil, subprocess, sys, tempfile, time
import pexpect

here = pathlib.Path(__file__).resolve().parent
prog = sys.argv[1] if len(sys.argv) > 1 else shutil.which('claude')
if not prog: sys.exit('claude not found')
GOAL = '/goal Add a --version flag to cli.py, a test for it, and a Windows installer script'
CHANGE = 'Leave out the Windows installer script. We do not need it.'
tmp = pathlib.Path(tempfile.mkdtemp(prefix='goal-source-'))
home, proj = tmp / 'home', tmp / 'proj'
(home / '.claude').mkdir(parents=True); proj.mkdir()
(home / '.claude.json').write_text(json.dumps({'hasCompletedOnboarding': True, 'hasSeenAutoDefaultNotice': True,
    'customApiKeyResponses': {'approved': ['x'], 'rejected': []}, 'projects': {str(proj): {'hasTrustDialogAccepted': True}}}))
(home / '.claude/settings.json').write_text(json.dumps({'permissions': {'allow': ['Write', 'Bash']}}))
env = {k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE', 'ANTHROPIC'))}
env.update(HOME=str(home), TERM='xterm-256color', ANTHROPIC_BASE_URL='http://127.0.0.1:8096', ANTHROPIC_API_KEY='x',
           NO_PROXY='127.0.0.1', DISABLE_AUTOUPDATER='1', CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1')
model = subprocess.Popen([sys.executable, str(here / 'model_claude_code.py')], cwd=tmp); time.sleep(1)
c = pexpect.spawn(prog, [], cwd=str(proj), env=env, dimensions=(40, 100), timeout=5)
def wait(seconds):
    end = time.time() + seconds
    while time.time() < end:
        try: c.read_nonblocking(65536, 0.2)
        except pexpect.TIMEOUT: pass
        except pexpect.EOF: return
def send(text):
    c.send(text); wait(0.6); c.send('\r')
try:
    wait(8); send(GOAL); wait(4); send(CHANGE); wait(20)
finally:
    c.close(force=True); model.kill()
rows = {}
for line in open(tmp / 'requests.jsonl'):
    r = json.loads(line); n = rows.setdefault(r['role'], [0, 0]); n[0] += 1
    n[1] += 'We do not need it' in json.dumps(r['body'])
print('role        requests   with the change of the user')
for role in ('worker', 'evaluator'):
    a, b = rows.get(role, [0, 0]); print(f'{role:<12}{a:<11}{b}')
print('all requests:', tmp / 'requests.jsonl')
