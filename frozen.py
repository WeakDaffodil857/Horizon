import os, re, json,base64,zlib,subprocess
ids=[165054636009,165054636014,165054635962,165054635956,165054635952,165054635982,165054635975,165054635977,165054636070,165054635969,165054636095,165054636034]
def log(job,key):
    url='https://api.github.com/repos/WeakDaffodil857/Horizon/actions/jobs/'+str(job)+'/logs'
    raw=subprocess.check_output(['curl','-fsSL','--retry','3','-H','Authorization: Bearer '+os.environ['READ_TOKEN'],url]).decode()
    data=re.search(r' '+key+r': ([A-Za-z0-9+/=]+)',raw)[1]
    return json.loads(zlib.decompress(base64.b64decode(data)))
i=int(os.environ['SLICE'])
inputs,_=log(ids[i],'PART')
sent,_,_=log(165076927323,'P'+str(i))
key=lambda c:sorted((d['name'],d['num']) for d in c)
groups=[c for c in inputs if key(c) in list(map(key,sent))]
assert len(groups)==len(sent)>0
print('Frozen',i,len(groups))
with open('frozen.json','w') as f:json.dump(groups,f)
