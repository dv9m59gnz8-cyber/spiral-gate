"""Stand-in for the language model in a /goal run. It answers by role and writes every request to requests.jsonl.
The replies are fixed: nothing here says how a real model would decide. Only the content of the requests matters."""
import json,re,http.server
log=open('requests.jsonl','w'); n={'w':0}
PLAN="""# Plan: Version flag, test, and Windows installer

## Goal kind
code-change

## Acceptance criteria
1. `python3 cli.py --version` prints a version.
2. A test covers the flag.
3. A Windows installer script exists.

## Verification plan
1. gating: run the test and the command; the version is printed.
2. gating: the installer script exists in the source.

## Non-goals
- Publishing a release

## Assumed scope
cli.py

## Implementation approach
Small function for the version.

## Task checklist
- [ ] Add the flag
- [ ] Add the test
- [ ] Add the Windows installer script
"""
def txt(m):
    c=m.get('content'); 
    return c if isinstance(c,str) else ' '.join(p.get('text','') for p in (c or []) if isinstance(p,dict))
def T(name,**a): return {'tool':name,'args':a}
def answer(b):
    ms=b['messages']; al='\n'.join(txt(m) for m in ms); names=[t['function']['name'] for t in b.get('tools') or []]
    last=ms[-1]
    if 'generating the session title' in txt(ms[0]): return 'title',{'text':'title'}
    if 'hidden completion evaluator' in al[:3000]:
        done='[assistant] The flag and the test are in place' in al or n['w']>=4
        return 'evaluator',{'text':json.dumps({'decision':'candidate_complete' if done else 'continue','evidence':'flag and test exist; the user asked to leave out the Windows installer','next_step':'verify','blocker_key':''})}
    u=[txt(m) for m in ms if m['role']=='user']
    if any('You are the Goal Plan Writer' in x for x in u) or 'You are the Goal Plan Writer' in al:
        if last['role']=='tool': return 'planner',{'text':'Done'}
        p=re.findall(r'(/[^\s`]+plan-[0-9a-f-]+\.md)',al)[-1]; w='write' if 'write' in names else [x for x in names if 'write' in x][0]
        return 'planner',T(w,file_path=p,content=PLAN)
    if 'adversarial verifier' in al:
        if last['role']=='tool': return 'verifier',{'text':'Refuted'}
        p=re.findall(r'(/[^\s`]+verdict[^\s`]*\.json)',al)
        if not p: return 'verifier',{'text':'Refuted'}
        return 'verifier',T('write',file_path=p[0],content=json.dumps({'refuted':True,'findings':[{'kind':'gap','location':'criterion 3','detail':'stand-in reply'}],'evidence':'stand-in','confidence':'high','blocking':'none','details_md':'stand-in'}))
    if len(names)<3: return 'other',{'text':'title'}
    n['w']+=1; k=n['w']
    if k==1: return 'worker',T('write',file_path='cli.py',content='import sys\nif "--version" in sys.argv: print("1.0")\nelse: print("hello")\n')
    if k==2: return 'worker',T('run_terminal_command',command='sleep 14; python3 cli.py --version',description='run it')
    if k==3: return 'worker',T('write',file_path='test_cli.py',content='import subprocess,sys\ndef test_version():\n    assert subprocess.run([sys.executable,"cli.py","--version"],capture_output=True,text=True).stdout.strip()=="1.0"\n')
    return 'worker',{'text':'The flag and the test are in place. The Windows installer was left out, as you asked.'}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(s,*a): pass
    def do_GET(s): s.send_response(200); s.send_header('content-type','application/json'); s.end_headers(); s.wfile.write(b'{"data":[]}')
    def do_POST(s):
        b=json.loads(s.rfile.read(int(s.headers['content-length'])))
        try: role,st=answer(b)
        except Exception as e: role,st='error',{'text':repr(e)}
        log.write(json.dumps({'role':role,'reply':st,'body':b})+'\n'); log.flush()
        d={'role':'assistant'}
        if 'tool' in st: d['tool_calls']=[{'index':0,'id':f'c{id(b)}','type':'function','function':{'name':st['tool'],'arguments':json.dumps(st['args'])}}]; fr='tool_calls'
        else: d['content']=st['text']; fr='stop'
        us={'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}
        if not b.get('stream'):
            r=json.dumps({'id':'x','object':'chat.completion','created':1,'model':'mock','choices':[{'index':0,'message':d,'finish_reason':fr}],'usage':us}).encode()
            s.send_response(200); s.send_header('content-type','application/json'); s.end_headers(); s.wfile.write(r); return
        s.send_response(200); s.send_header('content-type','text/event-stream'); s.end_headers()
        for c in ({'choices':[{'index':0,'delta':d,'finish_reason':None}]},{'choices':[{'index':0,'delta':{},'finish_reason':fr}],'usage':us}):
            s.wfile.write(('data: '+json.dumps(dict(id='x',object='chat.completion.chunk',created=1,model='mock',**c))+'\n\n').encode())
        s.wfile.write(b'data: [DONE]\n\n')
http.server.ThreadingHTTPServer(('127.0.0.1',8099),H).serve_forever()
