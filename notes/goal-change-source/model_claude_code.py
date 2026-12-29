"""Stand-in for the model in Claude Code's /goal. The replies are fixed; every request is written to requests.jsonl."""
import json,os,http.server
log=open('requests.jsonl','w'); n=[0]
def T(name,**a): return {'tool':name,'args':a}
def answer(b):
    s=json.dumps(b.get('system') or '')+json.dumps(b['messages'])
    names=[t.get('name') for t in b.get('tools') or []]
    if len(names)<3:
        last=json.dumps(b['messages'][-1])
        if 'condition' in s and ('"ok"' in s or '\\"ok\\"' in s or 'met' in s) and 'installer' in s and 'title' not in json.dumps(b.get('system') or '')[:1500].lower():
            return 'evaluator',{'text':json.dumps({'ok':n[0]>=6,'reason':'stand-in'})}
        return 'other',{'text':'title'}
    n[0]+=1; k=n[0]
    if k==1: return 'worker',T('Write',file_path=os.path.join(os.getcwd(),'proj','version.txt'),content='1.0\n')
    if k==2: return 'worker',T('Bash',command='sleep 12; echo ok',description='run it')
    if k in(3,5): return 'worker',{'text':'The flag and the test are in place. The Windows installer was left out, as you asked.'}
    return 'worker',{'text':'done'}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(s,*a): pass
    def do_GET(s): s.send_response(404); s.end_headers()
    def do_POST(s):
        b=json.loads(s.rfile.read(int(s.headers.get('content-length',0))) or b'{}')
        if 'count_tokens' in s.path:
            s.send_response(200); s.send_header('content-type','application/json'); s.end_headers(); s.wfile.write(b'{"input_tokens":10}'); return
        role,st=answer(b); log.write(json.dumps({'role':role,'reply':st,'body':b})+'\n'); log.flush()
        blk={'type':'tool_use','id':f'toolu_{n[0]}','name':st['tool'],'input':{}} if 'tool' in st else {'type':'text','text':''}
        dl={'type':'input_json_delta','partial_json':json.dumps(st['args'])} if 'tool' in st else {'type':'text_delta','text':st['text']}
        fr='tool_use' if 'tool' in st else 'end_turn'
        if not b.get('stream'):
            c=[dict(blk,input=st['args'])] if 'tool' in st else [{'type':'text','text':st['text']}]
            s.send_response(200); s.send_header('content-type','application/json'); s.end_headers(); s.wfile.write(json.dumps({'id':'m','type':'message','role':'assistant','model':b.get('model'),'content':c,'stop_reason':fr,'stop_sequence':None,'usage':{'input_tokens':10,'output_tokens':5}}).encode()); return
        ev=[('message_start',{'message':{'id':'m','type':'message','role':'assistant','model':b.get('model'),'content':[],'stop_reason':None,'stop_sequence':None,'usage':{'input_tokens':10,'output_tokens':1}}}),('content_block_start',{'index':0,'content_block':blk}),('content_block_delta',{'index':0,'delta':dl}),('content_block_stop',{'index':0}),('message_delta',{'delta':{'stop_reason':fr,'stop_sequence':None},'usage':{'output_tokens':5}}),('message_stop',{})]
        s.send_response(200); s.send_header('content-type','text/event-stream'); s.end_headers()
        for k,d in ev: s.wfile.write(f'event: {k}\ndata: {json.dumps(dict(type=k,**d))}\n\n'.encode())
http.server.ThreadingHTTPServer(('127.0.0.1',8096),H).serve_forever()
