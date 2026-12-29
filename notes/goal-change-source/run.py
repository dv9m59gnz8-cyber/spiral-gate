"""Which parts of Grok Build's /goal receive a change that the user sends while the goal is running?

Needs Python 3, `pip install pexpect`, git, and the `grok` program (tested with 1.0.122 on Linux).
Usage: python3 run.py [path to grok]
Uses a temporary home folder and project and a stand-in model on 127.0.0.1:8099. No account is used.
"""
import json, os, pathlib, shutil, subprocess, sys, tempfile, time
import pexpect

here = pathlib.Path(__file__).resolve().parent
grok = sys.argv[1] if len(sys.argv) > 1 else shutil.which('grok')
if not grok: sys.exit('grok not found')
GOAL = '/goal Add a --version flag to cli.py, a test for it, and a Windows installer script'
CHANGE = 'Leave out the Windows installer script. We do not need it.'

tmp = pathlib.Path(tempfile.mkdtemp(prefix='goal-source-'))
home, proj = tmp / 'home', tmp / 'proj'
(home / '.grok').mkdir(parents=True); proj.mkdir()
(home / '.grok/config.toml').write_text('''[models]
default = "mock"
[model.mock]
model = "mock"
base_url = "http://127.0.0.1:8099/v1"
api_key = "test"
context_window = 100000
[goal]
enabled = true
''')
(proj / 'cli.py').write_text('print("hello")\n')
git = ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com']
for a in (['init', '-q'], ['add', '.'], ['commit', '-qm', 'init']): subprocess.run(git + a, cwd=proj, check=True)

model = subprocess.Popen([sys.executable, str(here / 'model.py')], cwd=tmp); time.sleep(1)
c = pexpect.spawn(grok, ['--no-auto-update', '--trust', '--always-approve'], cwd=str(proj),
                  env=dict(os.environ, HOME=str(home), TERM='xterm-256color'), dimensions=(46, 110), timeout=5)
def wait(seconds):
    end = time.time() + seconds
    while time.time() < end:
        try: c.read_nonblocking(65536, 0.2)
        except pexpect.TIMEOUT: pass
        except pexpect.EOF: return
def send(text):
    c.send(text); wait(0.6); c.send('\r')
try:
    wait(5); send(GOAL)      # the stand-in model writes a plan and starts to work
    wait(5); send(CHANGE)    # Enter queues the message ...
    wait(1); c.send('\r')    # ... and Enter on the empty line sends it now
    wait(25)
finally:
    c.close(force=True); model.kill()

rows = {}
for line in open(tmp / 'requests.jsonl'):
    r = json.loads(line); n = rows.setdefault(r['role'], [0, 0]); n[0] += 1
    n[1] += 'We do not need it' in json.dumps(r['body'])
print('role        requests   with the change of the user')
for role in ('planner', 'worker', 'evaluator', 'verifier'):
    a, b = rows.get(role, [0, 0]); print(f'{role:<12}{a:<11}{b}')
print('all requests:', tmp / 'requests.jsonl')
