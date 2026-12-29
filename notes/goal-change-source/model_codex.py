"""Stand-in for the model in Codex. It plays fixed replies; every request is written to requests.jsonl."""
import json,sys,http.server
steps=[{'tool':'exec_command','args':{'cmd':'echo 1.0 > version.txt'}},{'tool':'exec_command','args':{'cmd':'sleep 12; echo ok','yield_time_ms':20000}},{'text':'The flag and the test are in place. The Windows installer was left out, as you asked.'},{'tool':'exec_command','args':{'cmd':'sleep 8; echo ok','yield_time_ms':20000}},{'text':'Audit.'},{'tool':'exec_command','args':{'cmd':'sleep 8; echo ok','yield_time_ms':20000}},{'text':'Audit.'}]; n=[0]; log=open('requests.jsonl','w')
class H(http.server.BaseHTTPRequestHandler):
    def log_message(s,*a): pass
    def do_GET(s): s.send_response(200); s.send_header('content-type','application/json'); s.end_headers(); s.wfile.write(b'{"data":[],"models":[]}')
    def do_POST(s):
        raw=s.rfile.read(int(s.headers.get('content-length',0)))
        if s.headers.get('content-encoding')=='zstd':
            import subprocess; raw=subprocess.run(['zstd','-dc'],input=raw,capture_output=True).stdout
        b=json.loads(raw or b'{}'); log.write(json.dumps(b)+'\n'); log.flush()
        st=steps[n[0]] if n[0]<len(steps) else {'text':'done'}; n[0]+=1; i=n[0]
        if 'single-line task title' in str(b.get('input'))[-3000:]: st={'text':'title'}; n[0]-=1
        if 'helping the next LLM' in str(b.get('input'))[-600:]: st={'text':'The user wants a faster export.'}; n[0]-=1
        if 'custom' in st: item={'type':'custom_tool_call','id':f'ct{i}','call_id':f'c{i}','name':st['custom'],'input':st['input'],'status':'completed'}
        elif 'tool' in st: item={'type':'function_call','id':f'f{i}','call_id':f'c{i}','name':st['tool'],'arguments':json.dumps(st['args']),'status':'completed'}
        else: item={'type':'message','id':f'm{i}','role':'assistant','status':'completed','content':[{'type':'output_text','text':st['text'],'annotations':[]}]}
        ev=[{'type':'response.created','response':{'id':f'r{i}'}},{'type':'response.output_item.added','output_index':0,'item':item},{'type':'response.output_item.done','output_index':0,'item':item},{'type':'response.completed','response':{'id':f'r{i}','output':[item],'usage':{'input_tokens':10,'output_tokens':5,'total_tokens':15,'input_tokens_details':{'cached_tokens':0},'output_tokens_details':{'reasoning_tokens':0}}}}]
        s.send_response(200); s.send_header('content-type','text/event-stream'); s.end_headers()
        for e in ev: s.wfile.write(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode())
http.server.ThreadingHTTPServer(('127.0.0.1',8095),H).serve_forever()
