#!/usr/bin/env python3
"""Verify normal 0018 production Host API and real history."""
from __future__ import annotations
import json, urllib.error, urllib.request
from pathlib import Path
ROOT=Path('/home/system/DSHProjet/syncore-ylx'); OUT=ROOT/'.scratch/h2-expert-migration/e4-prod-actual'
BASE='http://127.0.0.1:8765'; TOKEN=(Path('/home/system/.syncore-ylx')/'local-api-token').read_text().strip()
H={'x-syncore-token':TOKEN,'Content-Type':'application/json'}
def req(method,path,body=None):
 data=json.dumps(body).encode() if body is not None else None
 r=urllib.request.Request(BASE+path,data=data,method=method,headers=H)
 try:
  with urllib.request.urlopen(r,timeout=30) as x:
   raw=x.read(); ct=x.headers.get_content_type(); return x.status,json.loads(raw) if raw and ct=='application/json' else raw
 except urllib.error.HTTPError as e:
  raw=e.read()
  try: b=json.loads(raw)
  except Exception: b=raw[:300].decode(errors='replace')
  return e.code,b
status,boot=req('GET','/api/workbench/bootstrap'); _,experts=req('GET','/api/workbench/experts'); prof_status,prof_body=req('GET','/api/workbench/profiles')
ids=[c['id'] for c in boot.get('conversations',[])]; snaps={}
for cid in ids:
 s,snap=req('GET',f'/api/workbench/conversations/{cid}/snapshot')
 snaps[cid]={'status':s,'title':snap.get('conversation',{}).get('title'),'messages':[{'role':m.get('role'),'content':m.get('content')} for m in snap.get('messages',[])],'runs':[{'id':r['id'],'status':r['status'],'error':r.get('error')} for r in snap.get('runs',[])],'artifacts':snap.get('artifacts',[])}
a=snaps.get('a52e9072b74c4366b5c9194d8a5132d8',{})
checks={'health':status==200,'bootstrap':status==200,'three_workspaces':len(boot.get('workspaces',[]))==3,'four_conversations':len(ids)==4 and all(v['status']==200 for v in snaps.values()),'real_message_readable':any('你好啊，你有什么功能' in (m.get('content') or '') for m in a.get('messages',[])),'real_failed_run_readable':any(r['id']=='2254d38ef4c2439992a4c0e8ee039ce4' and r['status']=='failed' for r in a.get('runs',[])),'zero_experts':experts==[],'profiles_404':prof_status==404,'zero_artifacts':all(not v['artifacts'] for v in snaps.values())}
payload={'base':BASE,'workspaces':boot.get('workspaces',[]),'current_workspace_id':boot.get('current_workspace_id'),'experts':experts,'profiles_status':prof_status,'profiles_body':prof_body,'conversation_ids':ids,'snapshots':snaps,'checks':checks}
(OUT/'post09-api-evidence.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'checks':checks,'conversation_ids':ids,'experts':experts,'profiles_status':prof_status,'counts':{k:len(v['messages']) for k,v in snaps.items()}},ensure_ascii=False,indent=2))
raise SystemExit(0 if all(checks.values()) else 1)
