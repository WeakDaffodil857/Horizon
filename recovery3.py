import os,sys,json,base64,zlib,time
from pathlib import Path
import horizon_morning as h
import native_b as n
assert os.environ['GITHUB_RUN_ATTEMPT']=='1'
h.ready=os.getenv('GEMMA')=='yes'
assert h.ready
h.deadline=time.time()+145*60
end=h.dt.datetime(2027,1,2,3,15,tzinfo=h.msk)
count=12
def export(key,data):
    val=base64.b64encode(zlib.compress(json.dumps(data,ensure_ascii=False,default=str).encode())).decode()
    assert len(val)<120000
    with open(os.environ['GITHUB_OUTPUT'],'a') as out: print(key+'='+val,file=out)
def read(key):
    return json.loads(zlib.decompress(base64.b64decode(os.environ[key])))
if sys.argv[1]=='collect':
    rows,miss=h.fetch(end,72)
    assert rows and not any(x.startswith('X @') for x in miss)
    groups=h.group(rows)
    print('Collected',len(rows),len(groups),len(miss))
    for i in range(count):export('p'+str(i),[groups[i::count],miss])
elif sys.argv[1]=='summarize':
    groups,miss=read('PART')
    for c in groups:
        for d in c:d['t']=h.dt.datetime.fromisoformat(d['t'])
    result=n.daily(groups)
    h.repair_summaries(result)
    result=[c for c in result if not c[0].get('drop')]
    approved=[c for c in result if c[0].get('verified') and c[0].get('title','').strip()]
    for c in approved:
        for d in c:
            for k in ('body','attempt','candidate','reason'):d.pop(k,None)
    print('Verified',len(approved),len(result))
    export('result',[approved,len(result)-len(approved),miss])
elif sys.argv[1]=='deliver':
    cards=[]
    skipped=0
    for i in range(count):
        data,omitted,missing=read('P'+str(i))
        cards.extend(data)
        skipped+=omitted
    assert cards and len(cards)>skipped
    cards.sort(key=lambda c:(c[0].get('score',0),c[0]['t']),reverse=True)
    h.extras(cards)
    pages=h.render(cards,end,missing,skipped)
    pages[0]=pages[0].replace('Horizon · 02.01','Horizon · 3 выпуска · 30.12–02.01',1)
    print('Delivery',len(cards),skipped,len(pages),{cat:sum(c[0]['cat']==cat for c in cards) for cat in h.ORDER})
    assert h.api('getMe')['username'].lower()=='artemhorizonnewsbot'
    info=h.api('getChat',chat_id=int(h.chat))
    assert info['type']=='private' and str(info['id'])==h.chat
    for i,page in enumerate(pages):
        sent=h.api('sendMessage',chat_id=int(h.chat),text=page,parse_mode='HTML',disable_notification=i>0,link_preview_options={'is_disabled':True})
        assert sent['message_id'] and str(sent['chat']['id'])==h.chat
        print('Confirmed',i+1,flush=True)
        time.sleep(1.5)
