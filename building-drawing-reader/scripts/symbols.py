"""按图块定义及完整实例路径展开同一张 DWG 的符号。仅提供图面证据。"""
import collections,json,math,re,zlib
from reader_core import cad,stamp,child,load,put,encode,overlaps,HERE

def bounds(ext,transform):
    if not ext or len(ext)!=2:return None
    try:
        verts=cad.transform(ext,transform) if transform else ext
        result=[*verts[0][:2],*verts[1][:2]]
        if len(result)==4 and all(math.isfinite(v)for v in result):return result
    except (KeyError,TypeError,ValueError,IndexError):pass
    return None

def trace(db,meta):
    blocks=collections.defaultdict(list);roots=[];faults=[]
    for row in db.execute("select handle,space,scope,raw from entities where type='AcDbBlockReference' and is_entity=1 order by handle"):
        raw=json.loads(zlib.decompress(row['raw']))
        attr=raw.get('properties') or {}
        pair=(row['handle'],attr)
        if row['space']=='block':blocks[str(attr.get('OwnerId','')).upper()].append(pair)
        elif row['space'] in ('model','paper'):roots.append((cad.layout_name(row['scope'],meta),pair))
    instances=[]
    def walk(layout,pair,chain,M,parents,host,uncertain):
        h,attr=pair
        record=str(attr.get('BlockTableRecord')or '').upper()
        path=chain+[h];key='/'.join(path)
        transform=attr.get('BlockTransform')
        if (not record or record in parents or len(path)>12 or not isinstance(transform,list)
               or len(transform)!=16 or not all(type(n) in (int,float) and math.isfinite(n) for n in transform)):
            faults.append([key,'缺定义、变换不完整或嵌套循环']);return
        name=str(attr.get('Name',''));rect=bounds(attr.get('GeometricExtents'),M)
        unstable=bool(uncertain or attr.get('IsDynamicBlock') or attr.get('Visible') is False)
        if not rect:faults.append([key,'未定位插入块'])
        entry=dict(path=key,definition=record,name=name,bounds=rect,layout=layout,uncertain=unstable)
        total=cad.matrix(M,transform) if M else transform
        entry.update(mirrored=total[0]*total[5]-total[1]*total[4]<0,
                     rotation=round(math.degrees(math.atan2(total[4],total[0])),5))
        if rect:
            instances.append(dict(entry,host=host))
        if re.match(r'^(?:[A-Z]*[CM]|[门窗])(?:[甲乙丙])?\d{3,}',name,re.I):host=entry
        new=total
        for p in blocks.get(record,()):walk(layout,p,path,new,parents|{record},host,unstable)
    for layout,pair in roots:walk(layout,pair,[],None,set(),None,False)
    return instances,faults

def index(root,opened,manual=()):
    rec,data,db,meta=opened
    if rec['kind']!='dwg':return dict(markers=[],warnings=[],legends=[])
    key=stamp([rec['digest'],cad.sha(HERE/'symbols.py'),list(manual)])
    path=child(root,'symbols',key+'.json')
    if path.is_file():
        cache=load(path)
        if cache.get('id')==key and cache.get('checksum')==stamp(cache.get('result')):return cache['result']
    instances,faults=trace(db,meta)
    roots=[i for i in instances if '/'not in i['path']]
    anchors=[]
    for z in db.execute("select id,text,scope,x0,y0,x1,y1 from texts where text like '%救援%' and x0 is not null"):
        label=re.sub(r'\s+','',z['text'])
        if not re.search(r'救援(?:窗|口|窗口)(?:符号|图例|示意)|(?:表示|为|图例).{0,7}救援(?:窗|口|窗口)',label):continue
        pairs=[];layout=cad.layout_name(z['scope'],meta)
        for i in roots:
            if i['layout']!=layout:continue
            a,b,u,v=i['bounds'];h=max(z['y1']-z['y0'],v-b,1e-8)
            if max(u-a,v-b)>max(z['y1']-z['y0'],1e-8)*8:continue
            dx=max(z['x0']-u,a-z['x1'],0);dy=abs((v+b-z['y1']-z['y0'])/2)
            if dx<=4*h and dy<=1.6*h:pairs.append(((dx+dy)/h,i))
        pairs.sort(key=lambda v:v[0])
        for dist,i in pairs[:3]:
            anchors.append(dict(text='T:'+z['id'],label=z['text'][:100],path=i['path'],definition=i['definition'],
                  bounds=i['bounds'],layout=layout,kind='救援口',ambiguous=len(pairs)>1 or i['uncertain']))
    for item in manual:
        hit=next((v for v in instances if item['path']==v['path'] and v['layout']==item['layout']),None)
        if hit is None:raise ValueError('指定图例不在当前文档及布局')
        anchors.append(dict(path=hit['path'],layout=hit['layout'],definition=hit['definition'],kind=item['kind'],
                            label=item['label'],bounds=hit['bounds'],ambiguous=hit['uncertain']))
    markers=[];seen=set()
    for anchor in anchors:
        for i in instances:
            if i['definition']!=anchor['definition'] or i['path']==anchor['path']:continue
            ident=(i['layout'],i['path'],anchor['kind'])
            if ident in seen:continue
            seen.add(ident)
            markers.append(dict(i,legend=anchor['path'],kind=anchor['kind'],id='E:'+i['path'],
                           uncertain=i['uncertain'] or anchor['ambiguous'] or bool(rec.get('environment',{}).get('external_references'))))
    out=dict(markers=markers,legends=anchors,warnings=faults)
    put(path,encode(dict(id=key,checksum=stamp(out),result=out)),replace=True)
    return out

def attach(data,graph,doc):
    for key in ('markers','legends'):
        data[key]=[v for v in graph[key] if v['layout']==data['layout'] and overlaps(v['bounds'],data['area'])]
    if graph['warnings']:data['warnings'].append('未解图块 '+str(len(graph['warnings']))+' 个，不能凭未命中判断缺失')
    data['details']=[v['id']for v in data['texts'] if re.search('墙身详图|详建施|节点详图|详见大样|剖面索引',v['text'])]
    for entry in data['entities']+data['markers']:
        entry['key']=stamp([doc,data['layout'],data['page'],entry['id']])[:24]
