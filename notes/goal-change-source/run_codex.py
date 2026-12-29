"""Does a change that the user sends during a goal in Codex reach the part that decides, and is its source kept?

Needs Python 3 and the `codex` program (tested with 0.180.0 on Linux).
Usage: python3 run_codex.py [path to codex]
Speaks to `codex app-server`, the interface that the terminal program uses for goals. Uses a temporary
home folder and project and a stand-in model on 127.0.0.1:8095. No account is used.
"""
import json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time

here = pathlib.Path(__file__).resolve().parent
prog = sys.argv[1] if len(sys.argv) > 1 else shutil.which('codex')
if not prog: sys.exit('codex not found')
tmp = pathlib.Path(tempfile.mkdtemp(prefix='goal-source-'))
home, proj = tmp / 'home', tmp / 'proj'
home.mkdir(); proj.mkdir()
(home / 'config.toml').write_text(f'''model = "mock"
model_provider = "mock"
approval_policy = "never"
sandbox_mode = "workspace-write"
[model_providers.mock]
name = "mock"
base_url = "http://127.0.0.1:8095/v1"
wire_api = "responses"
env_key = "MOCKKEY"
[projects."{proj}"]
trust_level = "trusted"
''')
model = subprocess.Popen([sys.executable, str(here / 'model_codex.py')], cwd=tmp); time.sleep(1)
p = subprocess.Popen([prog, 'app-server'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                     env=dict(os.environ, CODEX_HOME=str(home), MOCKKEY='x', NO_PROXY='127.0.0.1'), cwd=proj, text=True)
answers, events, count = {}, [], [0]
def read():
    for line in p.stdout:
        d = json.loads(line)
        if 'id' in d and 'method' not in d: answers[d['id']] = d
        else: events.append(d)
threading.Thread(target=read, daemon=True).start()
def call(method, **params):
    count[0] += 1; i = count[0]
    p.stdin.write(json.dumps({'id': i, 'method': method, 'params': params}) + '\n'); p.stdin.flush()
    for _ in range(150):
        if i in answers:
            if 'error' in answers[i]: sys.exit(f"{method}: {answers[i]['error']}")
            return answers[i]['result']
        time.sleep(0.1)
    sys.exit(method + ': no answer')
def requests(): return [json.loads(l) for l in open(tmp / 'requests.jsonl')]
def has(b, text): return text in json.dumps(b)
try:
    call('initialize', clientInfo={'name': 'test', 'title': 'test', 'version': '1'}, capabilities={'experimentalApi': True})
    p.stdin.write('{"method":"initialized"}\n'); p.stdin.flush()
    thread = call('thread/start', cwd=str(proj))['thread']['id']
    call('thread/goal/set', threadId=thread, origin='user', status='active',
         objective='Add a --version flag to cli.py, a test for it, and a Windows installer script')
    time.sleep(5)
    turn = [e['params']['turn']['id'] for e in events if e.get('method') == 'turn/started'][-1]
    call('turn/steer', threadId=thread, expectedTurnId=turn,
         input=[{'type': 'text', 'text': 'Leave out the Windows installer script. We do not need it.'}])
    time.sleep(12); after_message = requests()
    kept = call('thread/goal/get', threadId=thread)['goal']['objective']
    call('thread/goal/set', threadId=thread, origin='user', status='active',
         objective='Add a --version flag to cli.py and a test for it')
    time.sleep(12); every = requests()
finally:
    p.kill(); model.kill()
first = next(i for i, b in enumerate(every) if has(b, 'We do not need it'))
later = every[first:]
print('requests before the change:                      ', first)
print('requests after it / with the change of the user: ', len(later), '/', sum(has(b, 'We do not need it') for b in later))
print('objective after the message:                     ', kept)
notes = [t['text'] for x in every[-1]['input'] for t in (x.get('content') or []) if isinstance(t, dict) and 'user_goal' in t.get('text', '')]
print('records of goal changes by the user in the last request:', len(notes)); print('\n'.join(notes))
print('all requests:', tmp / 'requests.jsonl')
