"""Immutable unmarked desktop viewports. A red frame belongs to a derived view only."""
from collections import defaultdict
from pathlib import Path
import hashlib,math,re
from reader_core import stamp,child,load,put,encode,contained,window,cad,HERE
import t20_host

def display_state(opened,label):
    rec,data,_,meta=opened
    def state(p):
        if not p.is_file():return None
        st=p.stat()
        return [str(p.resolve()),st.st_size,st.st_mtime_ns]
    # Layer visibility in a freshly opened DWG is bound to the drawing hash.
    # Detect local substitutions, host changes and changes to the font directories.
    fonts=[cad.CORE.parent/'Fonts', t20_host.TARCH/'sys24x64']
    import os
    if os.getenv('WINDIR'):fonts.append(Path(os.environ['WINDIR'])/'Fonts')
    fonts.append(Path(os.getenv('LOCALAPPDATA') or Path.home())/'Microsoft/Windows/Fonts')
    # 天正写入菜单和运行缓存也会改变目录时间，只跟踪参与显示的文件。
    relevant={'.shx','.ttf','.ttc','.otf','.fmp','.pfb','.fon','.arx','.dbx','.dll','.shp'}
    ds=[]
    for folder in fonts:
        if not folder.is_dir():continue
        with os.scandir(folder) as entries:
            for item in entries:
                if Path(item.name).suffix.casefold() not in relevant or not item.is_file():continue
                st=item.stat()
                ds.append((str(folder),item.name,st.st_size,st.st_mtime_ns))
    ds.sort()
    from proxy_choice import PROFILE,TARGET
    items=dict(source=rec['sha256'],version=rec['digest'],index=rec['index_sha256'],
               host=rec['host'],acad=meta.get('acad_version'),profile=t20_host.PROFILE,profile_key=PROFILE,
               desktop=state(cad.CORE.with_name('acad.exe')),t20=state(t20_host.TARCH/'sys24x64/tch_common.arx'),
               proxy=TARGET,environment=rec['environment'],display_fonts=rec.get('display_fonts'),
               layers=stamp(data.get('layer_usage',[])),font_dirs=ds,operator=label)
    plain=not (meta["custom_entities"] or meta["proxy_counts"].get("graphical") or meta.get("desktop_profile"))
    items['cad_identity']=cad.IDENTITY
    cacheable=bool(items['desktop'] and ((plain and cad.IDENTITY['plain_profile']) or (PROFILE and items['t20'])) and not rec.get('partial_native')
                   and not rec['environment'].get('external_references') and not rec['restrictions'])
    return stamp(items),cacheable

def basis_key(rec,renderer,display,layout):
    return stamp([rec['digest'],renderer,display,layout])

def persist(root,key,info,raw,area):
    # The full raw viewport (not the requested subrectangle) is stored before cropping.
    meta=dict(group=key,view=info,area=area,sha256=hashlib.sha256(raw).hexdigest())
    bid=stamp(meta)[:32]
    d=child(root,'bases',key)
    put(d/(bid+'.png'),raw,replace=True)
    put(d/(bid+'.json'),encode(meta),replace=True)
    return dict(group=key,id=bid)

def base_bytes(root,link):
    g,i=link['group'],link['id']
    if not re.fullmatch('[a-f0-9]{64}',g) or not re.fullmatch('[a-f0-9]{32}',i):
        raise ValueError('底图标识不正确')
    fp=child(root,'bases',g,i+'.json')
    m=load(fp)
    if m['group']!=g or stamp(m)[:32]!=i:raise ValueError('底图元数据已变化')
    raw=child(root,'bases',g,i+'.png').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=m['sha256']:raise ValueError('底图已变化')
    return raw,m

def eligible(m,spec):
    view=m['view']
    bounds=window(view['bounds'])
    a=spec['area']
    if not contained(a,bounds) or view['layout']!=spec['layout']:return False
    sx=view['width']/(bounds[2]-bounds[0])
    sy=view['height']/(bounds[3]-bounds[1])
    # Default to the same real viewport scale a fresh capture would attain.
    # Explicit minimum is for deliberate local clipping, never upscale the original.
    minpx=spec.get('min_pixels')
    if minpx:
        return (a[2]-a[0])*sx>=minpx[0] and (a[3]-a[1])*sy>=minpx[1]
    if a==m['area']:return True
    return max((a[2]-a[0])/(m['area'][2]-m['area'][0]),
               (a[3]-a[1])/(m['area'][3]-m['area'][1]))>=1 and (
               max((a[2]-a[0])*sx/view['width'],(a[3]-a[1])*sy/view['height'])>=.94)

def find_base(root,key,spec):
    choices=[]
    for p in child(root,'bases',key).glob('*.json'):
        try:
            m=load(p)
            if stamp(m)[:32]!=p.stem or not eligible(m,spec):continue
            v=m['view']
            choices.append((m['area']==spec['area'],v['width']/(v['bounds'][2]-v['bounds'][0]),p.stem))
        except (KeyError,ValueError,OSError,TypeError,ArithmeticError):continue
    for _,_,ident in sorted(choices,reverse=True):
        link=dict(group=key,id=ident)
        try:raw,m=base_bytes(root,link)
        except (ValueError,OSError,KeyError):continue
        return raw,m['view'],link
    return None

def tiles(area,cols,rows,overlap=.08):
    x,y,u,v=window(area)
    if not (type(cols)==type(rows)==int and 1<=cols<=16 and 1<=rows<=16 and 0<=overlap<=.3):raise ValueError('分块行列须为1至16，重叠比例0至0.3')
    dx=(u-x)/cols;dy=(v-y)/rows
    for i in range(rows):
        for j in range(cols):
            yield i,j,[max(x,x+(j-overlap)*dx),max(y,v-(i+1+overlap)*dy),
                       min(u,x+(j+1+overlap)*dx),min(v,v-(i-overlap)*dy)]
