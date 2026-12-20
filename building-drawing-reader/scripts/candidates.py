"""小范围清点，所有派生位置等待原图核对，不产生专业判定。"""
import re,math,collections,unicodedata
from reader_core import stamp,overlaps

KEYWORDS={'工业':'厂房|生产车间|仓库','住宅':'住宅|户门','商业':'商店|商场|商业','办公':'办公','车库':'车库|汽车库','医疗':'医院|医疗','儿童':'儿童|托幼|幼儿园','旅馆':'旅馆|酒店','教学':'教学|学校','餐饮':'餐厅|餐饮','娱乐':'KTV|歌舞娱乐|网吧','地下':'地下|负[一二三四]层','高层':'高层','单多层':'单层|多层','气灭':'气体灭火','爆炸':'爆炸|防爆','改造':'改建|改造|扩建','消防电梯':'消防电梯','避难设施':'避难间|避难层','连通开口':'中庭|连通开口|敞开楼梯','防火玻璃':'防火玻璃','屋顶停机救助':'停机坪|直升机'}
FACETS={'用途分类':'公共建筑|住宅|宿舍|公寓|用地性质|功能|工业建筑|厂房|仓库|建筑分类|防火分类|耐火等级|一类高层|二类高层',
        '规模':'层数|建筑高度|地上|地下|防火高度|新建|改建|扩建|建筑面积|防火分区面积|净高|净宽',
        '对象与分期':'本期|本次设计|分期|设计阶段|工程名称|楼栋|[0-9]+[#＃](?:楼|栋)?|\\d+套',
        '层位':'[0-9一二三四五六七八九十首屋顶]+层|[0-9]F',
        '性能':'门槛|烟密闭|常开|常闭|甲级|乙级|丙级|耐火极限|防火玻璃|推拉|固定|平开|自动关闭|破拆'}
ROOM=re.compile(r'^.{0,14}(?:房|间|室|宿舍|教室|办公室|卫生间|商铺|诊室|居室|厨房|库房|走道|门厅|餐厅|过厅|前室|客厅|病房|会议厅|电梯厅|卧室|商店|阳台|门卫|活动区|中庭|店铺|库)(?:[（(].{1,12}[）)]|\d{0,4})$')
WELL=re.compile(r'^(?:.{0,5})(?:水井|电井|风井|管井|竖井|井道|管道井)$')
RADIUS=re.compile(r'^R[0-9]+(?:\.[0-9]+)?$',re.I)
EXPR=re.compile(r'(?<![\d.])([0-9.()+\-×÷*/]+[+×÷*/-][0-9.()+\-×÷*/]+)=([0-9]+(?:\.[0-9]+)?)')
def center(b):return (b[0]+b[2])/2,(b[1]+b[3])/2
def near(a,b):
    return math.dist(center(a),center(b))
def room_box(b,walls):
    x,y=center(b);left=[];right=[];bottom=[];top=[]
    for z in walls:
        a,d,u,v=z['bounds']
        if (u-a)*2 < v-d and d<=y<=v:
            if x>u:left.append(a)
            if x<a:right.append(u)
        if (v-d)*2 < u-a and a<=x<=u:
            if y>v:bottom.append(d)
            if y<d:top.append(v)
    if left and right and top and bottom:return [max(left),max(bottom),min(right),min(top)]
def collect(data):
    texts=data['texts'];entities=data['entities'];marks=data.get('markers',[])
    walls=[z for z in entities if z['kind']=='墙体']
    doors=[z for z in entities if z['kind'] in ('门候选','组合洞口','未分类洞口','窗候选')]
    title=[];flags=collections.defaultdict(list);facts=collections.defaultdict(list)
    items={};calculations=[];beds=collections.Counter();headers=[];symbols=[]
    def add(kind,a,label,**details):
        key=kind+'|'+a['id']
        items[key]=dict(type=kind,entity=a['id'],label=label,bounds=a['bounds'],**details)
        return items[key]
    for a in texts:
        t=unicodedata.normalize('NFKC',re.sub(r'\s','',a['text'])).strip()
        if not t:continue
        if data.get('page') and re.search('平面图|总平面|门窗表|立面图|剖面图|工程概况|专篇',t) and len(t)<44:title.append(t)
        if len(t)<42 and re.search('平面图$|立面图$|剖面图$|说明专篇$|设计说明(?:书|[（(].{1,5}[）)])?$|总平面布置图$|楼梯详图$|门窗表$|建筑.[样图]$',t):title.append(t)
        if re.fullmatch(r'(门窗表|门窗统计表|门窗编号|洞口尺寸.*|设计编号|数量|门表|窗表)',t):headers.append(a['id'])
        for k,pattern in KEYWORDS.items():
            if re.search(pattern,t,re.I):flags[k].append(a['id'])
        for k,pattern in FACETS.items():
            if re.search(pattern,t):facts[k].append(a['id'])
        for m in EXPR.finditer(t):
            calculations.append(dict(id=a['id'],formula=m[1],written=m[2],text=t[:140],bounds=a['bounds']))
        if len(t)<=100 and re.search(r'(?:\d+[F层]|[一二三四五六七八九十]+层).{0,32}(?:改做|改成|(?:改|变)?为.{1,14}(?:间|室|房|厅)|另作|除外|取消|不设|改作|不计)',t,re.I):
            facts['层间例外'].append(a['id'])
        if len(t)>40:continue
        if re.search(r'(?:墙身|节点|剖面)详图|详建施|详见大样|剖切',t):
            symbols.append(dict(id=a['id'],kind='详图或剖切索引',text=t,bounds=a['bounds']));continue
        if re.search('^.{0,15}(?:消防车登高|登高操作场地|消防扑救场地|消防登高面)',t):add('场地',a,t)
        if RADIUS.fullmatch(t) or re.search('消防车道|消防出入口|回车场|转弯半径',t):add('路段',a,t)
        if '间距' in t or re.fullmatch(r'\d+#.{0,12}(?:楼|宿舍|住宅|厂房|车库|住房|配套服务用房)',t):add('间距',a,t)
        if re.search('防火分区|防火区划',t):add('分区',a,t)
        if re.search(r'疏散路线|疏散方向|疏散距离|安全出口|疏散出口|直通室外',t):add('路线',a,t)
        if re.search(r'^LT[\d-]+|楼梯间|疏散梯|(?:^|号)楼梯$',t):add('楼梯',a,t)
        if '外墙' in t:add('外墙',a,t)
        if re.search('防火墙|防火隔墙|卷帘|防火分隔',t):add('分隔',a,t)
        if re.search('保温层|装修材料|燃烧性能',t):add('装修',a,t)
        for lab in a.get('labels',[]):
            if lab.startswith(('TLM','MLC','BYC','FM','M','C','DK','XFC','FHC')):facts['门窗编号'].append(a['id'])
        if re.fullmatch(r'(?:内|外|疏散|公共|封闭|开敞)?(?:走道|走廊|连廊|过道)',t):
            add('路线',a,t,source='通行空间文字，核实际起终点')
        elif WELL.fullmatch(t):add('竖井',a,t)
        elif ROOM.fullmatch(t) and not re.search('详见|不得|不宜|做法|应设|说明|^[（(]|[,。:;]',t):
            kind='设备房' if re.search('机房|配电|发电机|变电|消防控制|水泵房',t) else '房间'
            add(kind,a,t)
            m=re.search(r'宿舍\((\d+)人\)',t)
            if m:beds[m[1]]+=1
    # 按图面行列关联门号、洞口尺寸、数量与备注。文本位置从不代替门扇图形。
    row_links=[]
    if data.get('page') or headers:
        labels=[t for t in texts if len(t['labels'])==1 and len(t['text'].strip())<19]
        dimensions=[(x,re.fullmatch(r'(\d{3,5})[xX×*](\d{3,5})',re.sub(r'\s','',x['text']))) for x in texts]
        dimensions=[(x,m)for x,m in dimensions if m]
        for t in labels:
            a,b,u,v=t['bounds'];h=max(v-b,1e-7);matches=[]
            for dim,m in dimensions:
                X,Y,U,V=dim['bounds']
                horizontal=abs(b+v-Y-V)<h and X>=u-h
                vertical=abs((a+u-X-U)/2)<max(u-a,U-X,h)*.65 and abs(b-Y)<4*h
                if horizontal or vertical:matches.append((near(dim['bounds'],t['bounds']),dim,m,horizontal))
            lab=t['labels'][0]
            if matches:
                _,dim,m,horizontal=min(matches,key=lambda v:v[0])
                qty=[x['text'].strip()for x in texts if re.fullmatch(r'\d{1,4}',x['text'].strip()) and abs(x['bounds'][1]-b)<h*.48 and x['bounds'][0]>dim['bounds'][2]]
                row_links.append(dict(label=lab,source=t['id'],dimension=dim['id'],width=int(m[1]),height=int(m[2]),
                    quantity=int(qty[0]) if horizontal and len(qty)==1 else None,role='表行' if horizontal else '详图',bounds=t['bounds']))
            if data.get('page'):
                typ='门' if lab.startswith(('M','TLM','FM','DK'))else '外墙'
                add(typ,t,lab,source='文字候选，核门窗用途及开扇',nearby_rooms=[r['entity']for r in sorted(
                    (r for r in items.values() if r['type'] in ('房间','设备房','竖井')),key=lambda r:near(r['bounds'],t['bounds']))[:3]])
    for a in entities:
        kind=a['kind']
        if kind in ('楼梯','表格','标高','剖切','方向箭头','尺寸','详图索引','引线'):
            if kind=='楼梯':add(kind,a,a['label']or'楼梯实体')
            if kind=='表格':headers.append(a['id'])
            if kind=='方向箭头':add('路线',a,'方向箭头，核对是否为疏散标识')
            symbols.append(dict(id=a['id'],kind=kind,bounds=a['bounds'],fields=a['fields']))
        elif kind=='图形线索' and re.fullmatch(r'(?:[A-Z]*[CM]|门|窗)[甲乙丙]?\d{3,6}[A-Z]?',a['label'],re.I):
            add('门' if a['label'].startswith(('M','TLM','FM')) else '外墙',a,a['label'],source='块名线索')
    for a in marks:
        add(a['kind'] if a['kind'] in ('救援口','路线','分区') else '符号',a,(a.get('host')or{}).get('name')or a['name'],
            marker=a,source='图例匹配，核定功能及实际楼层')
    rooms=[v for v in items.values()if v['type'] in ('房间','设备房','竖井')]
    for o in rooms:
        rect=room_box(o['bounds'],walls)
        o['boundary_candidate']=rect
        o['openings']=[q['id']for q in doors if rect and overlaps(q['bounds'],rect)]
        o['nearest']=[q['id']for q in sorted(doors,key=lambda m:near(o['bounds'],m['bounds']))[:3]]
    for a in doors:
        label=a['label'];typ='外墙' if a['kind']=='窗候选'else '门'
        adj=sorted(rooms,key=lambda z:near(a['bounds'],z['bounds']))
        add(typ,a,label or a['kind'],source=a['kind'],fields=a['fields'],
            nearby_rooms=[v['entity']for v in adj[:4]],walls=[v['id']for v in walls if overlaps(v['bounds'],a['bounds'])],
            form_hint='核实两端扇' if a['kind']=='组合洞口' else '核对实际开启形式与火灾时功能')
    for v in items.values():
        typ=v['type']
        source=v.get('source','')
        hint=typ in ('路线','分区') or source in ('块名线索','未分类洞口') or v['entity'].startswith('T:')
        v['class']='线索' if hint else '未解决对象'
        v['position']=[data.get('layout'),data.get('page'),v['entity'],v['bounds']]
        if v.get('marker'):v['position'].append(v['marker'].get('path'))
        if typ=='路线':v['verify']='从起点按实际门洞逐段追至安全区域'
        if typ=='分区':v['verify']='回平面核边界、出口和面积，表格不能替代实体'
    return dict(row_links=row_links,bed_total=sum(int(k)*v for k,v in beds.items()),titles=list(dict.fromkeys(title)),features=dict(flags),facts=dict(facts),headers=list(dict.fromkeys(headers)),
                symbols=symbols,objects=list(items.values()),beds=dict(beds),equations=calculations)
