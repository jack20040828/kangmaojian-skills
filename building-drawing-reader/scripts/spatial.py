"""只产生空间候选和可回查的实体清单；方向、用途和规范条件须回本版原图确认。"""
import re,json,zlib,math
from collections import Counter
from reader_core import identity,stamp,child,put,load,encode,window,overlaps,contained,cad,validate_files

def labels(text):
    s=re.sub(r'\s+','',text or '').upper()
    return list(dict.fromkeys(re.findall(r'(?<![A-Z0-9])(?:FM[甲乙丙]?|MLC|TLM|BYC|FHC|XFC|DK|M|C)[0-9]{3,6}[A-Z]?(?![A-Z0-9])',s)))
def family(typ,ident):
    if typ=='TDbWall':return '墙体'
    if typ=='TDbGroupOpening':return '组合洞口'
    if 'Stair' in typ:return '楼梯'
    if 'Opening' not in typ:return '图形线索'
    if ident.startswith(('MLC','LCM')):return '组合洞口'
    if ident.startswith(('C','BYC','XFC','FHC','窗')):return '窗候选'
    if ident.startswith(('M','FM','TLM','门')):return '门候选'
    return '未分类洞口'
def edge(b,a):
    # 仅指相对核实窗口四边的位置，不代判房间或开门方向。
    px=(b[0]+b[2])/2;py=(b[1]+b[3])/2
    return min(zip(('左','下','右','上'),[abs(px-a[0]),abs(py-a[1]),abs(px-a[2]),abs(py-a[3])]),key=lambda z:z[1])[0]

def region(opened,q):
    rec,data,db,meta=opened
    area=window(q['area'])
    x,y,u,v=area
    page=q.get('page')
    pattern=q.get('terms',[])
    if not isinstance(pattern,list) or any(not isinstance(p,str) or not p.strip() for p in pattern):
        raise ValueError('terms 用关键词数组')
    entities=[];lines=[];warnings=[]
    def textrow(i,t,b):
        if not t:return
        lines.append(dict(id=i,text=t,bounds=b,labels=labels(t)))
    if rec['kind']=='pdf':
        layout=None
        if type(page)!=int or not 1<=page<=len(data['pages']):raise ValueError('需指定本版 PDF 物理页')
        for z in data['pages'][page-1]['entries']:
            if not z.get('bounds') or not overlaps(z['bounds'],area):continue
            # PDF 相邻行可能同属一个文本块。保留原块号，拆行范围只供定位。
            parts=[s for s in z['text'].splitlines() if s.strip()]
            if len(parts)<2:textrow(z['id'],z['text'],z['bounds'])
            else:
                a,b,u,v=z['bounds'];height=(v-b)/len(parts)
                for i,part in enumerate(parts):
                    textrow(z['id']+'#line'+str(i+1),part,[a,b+i*height,u,b+(i+1)*height])
                    lines[-1]['position_hint']=True
        warnings.append('PDF 只有文本和图面线索。无文字或有漏字时放大原页复读。')
    else:
        layout=q.get('layout') or next((a['name'] for a in meta['layouts'] if a['model']),None)
        if not layout or not any(a['name']==layout for a in meta['layouts']):raise ValueError('布局不存在')
        args=(x,y,u,v)
        condition=" x1>=? AND y1>=? AND x0<=? AND y0<=? "
        for row in db.execute("select id,text,scope,x0,y0,x1,y1 from texts where "+condition+"order by y0 desc,x0,id",args):
            if cad.layout_name(row['scope'],meta)==layout:textrow('T:'+row['id'],row['text'],list(row[3:7]))
        query="""select handle,type,layer,text,scope,x0,y0,x1,y1,raw,is_proxy from entities
                 where is_entity=1 and """+condition+""" and (type like 'TDb%Opening%' or type like '%Stair%' or type='TDbWall'
                 or type='AcDbBlockReference' or type like 'TDbSymb%' or type like '%Dimension%' or type in ('TDbDrawingName','TDbSheet','AcDbTable') or is_proxy=1 or layer like '%DOOR%' or layer like '%WINDOW%' or layer like '%WALL%') order by handle"""
        for row in db.execute(query,args):
            if cad.layout_name(row['scope'],meta)!=layout:continue
            prop=json.loads(zlib.decompress(row['raw']))
            obj=prop.get('com') or {}
            ident=(obj.get('Label') or row['text'] or prop.get('properties',{}).get('Name') or '').strip()
            typ=row['type'];b=list(row[5:9])
            cat=family(typ,ident)
            if typ.startswith('TDbSymb'):
                cat={'Section':'剖切','DrawingIndex':'详图索引','IndexPointer':'详图索引','Elevation':'标高','Arrow':'方向箭头','MultiLeader':'引线'}.get(typ[7:],'符号')
            if 'Dimension' in typ:cat='尺寸'
            if typ in ('TDbSheet','AcDbTable'):cat='表格'
            if row['is_proxy']:cat='代理对象'
            dims={k:obj[k] for k in ('Width','Height','WinSill','DoorSill','TotalWidth','Elevation','HoleType') if k in obj}
            for k,val in (prop.get('properties')or{}).items():
                if k in ('Measurement','XLine1Point','XLine2Point','StartPoint','EndPoint','Rotation','Normal','DimensionText','Position'):dims[k]=val
            entities.append(dict(id='E:'+row['handle'],kind=cat,type=typ,label=ident,layer=row['layer'],
                      bounds=b,fields=dims,side=edge(b,area),crosses=not contained(b,area)))
        if rec['counts'].get('unlocated_texts'):warnings.append('存在未定位文字；本窗口的零命中不能证明缺项')
        if rec['counts'].get('missing_label'):warnings.append('有未标号洞口。须结合整面图及几何复核')
    title_hits=[i for i in lines if any(w in i['text'] for w in ('门窗表','门窗统计','窗表','门窗大样','门窗详图','墙身详图','消防救援','救援口','烟密闭','排烟窗'))]
    grouped={}
    for e in entities:
        if e['kind'] in ('门候选','窗候选','组合洞口','未分类洞口') and e.get('label'):
            grouped.setdefault(e['label'],[]).append(e['id'])
    found=[i for i in lines if any(w.casefold() in i['text'].casefold() for w in pattern)]
    counts=Counter(e['kind'] for e in entities)
    name=q.get('name','本图')
    return dict(name=name,page=page,layout=layout,area=area,role=q.get('role','待核'),
        entities=entities,texts=lines,by_label=grouped,candidates=dict(counts),
        title_hits=[x['id'] for x in title_hits],hits=[x['id'] for x in found],
        warnings=warnings+rec.get('restrictions',[]),terms=pattern)

def survey(root,opened,job):
    rec=opened[0]
    if job.get('sha256')!=rec['sha256']:raise ValueError('调查图纸与版本不符')
    import symbols
    graph=symbols.index(root,opened,job.get('legends',[]))
    results=[];seen=set()
    for q in job['regions']:
        if not q.get('name') or q['name'] in seen:raise ValueError('每个区域须有不同名称')
        seen.add(q['name'])
        data=region(opened,q)
        symbols.attach(data,graph,rec['digest'])
        import candidates
        data['analysis']=candidates.collect(data)
        body=dict(version=rec['digest'],source=rec['sha256'],data=data)
        key=stamp(body)[:32]
        out=child(root,'surveys',key+'.json')
        put(out,encode(body))
        markers=[i for i in data['texts'] if i['id'] in data['hits']][:3]
        results.append(dict(id=key,name=data['name'],types=data['candidates'],symbols=len(data['markers']),details=len(data['details']),text_hits=len(data['hits']),
                            labels={k:len(v) for k,v in list(data['by_label'].items())[:12]},
                            sample=[[i['id'],i['text'][:64]]for i in markers],
                            detail=str(out),objects=len(data['analysis']['objects']),equations=len(data['analysis']['equations']),warnings=data['warnings'][:3]))
    validate_files(root,rec)
    return dict(identity(rec),regions=results,limit='仅为位置、图形和文字候选。应回看完整边界及方向，不凭窗口内的数量直接定性。')
