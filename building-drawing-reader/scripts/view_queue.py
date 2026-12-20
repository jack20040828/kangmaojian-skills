"""同一轮报告先收集目标，按文档和显示条件归并；单个图位退回时不丢弃其他结果。"""
from reader_core import load,stamp,put,encode,child,open_doc,now
from reader_capture import capture
from view_cache import tiles

def pixels(item):
    """单值指定长边。由世界坐标确定同一比例的两轴真实像素密度。"""
    import math
    cfg=dict(item)
    if 'min_pixels' not in cfg:return cfg
    v=cfg['min_pixels']
    if 'page' in cfg:raise ValueError('PDF 取景请给 dpi')
    a,b,x,y=cfg['area']
    dx=x-a;dy=y-b
    if min(dx,dy)<=0:raise ValueError('无效取景区域')
    if type(v)==int and v>0:
        v=cfg['min_pixels']=[math.ceil(v*z/max(dx,dy)) for z in (dx,dy)]
    if not isinstance(v,list) or len(v)!=2 or any(type(k)!=int or k<=0 for k in v):
        raise ValueError('min_pixels 须为长边像素数或宽高两个正整数')
    # 预留视口边距，实际成图仍按请求像素校验。红框不能被拆断。
    if not cfg.get('boxes') and not cfg.get('id'):
        density=max(v[0]/dx,v[1]/dy)
        u,h=cfg.get('grid',[1,1])
        scale=1+2*cfg.get('overlap',.08)
        cols=max(u,math.ceil(dx*density*scale/1820)) if dx*density>1820 or u>1 else 1
        rows=max(h,math.ceil(dy*density*scale/930)) if dy*density>930 or h>1 else 1
        if (cols,rows)!=(1,1):cfg['grid']=[cols,rows]
    return cfg

def split_windows(windows):
    out=[]
    import math
    for item in windows:
        item=pixels(item)
        if 'grid' not in item:
            out.append(item)
            continue
        cfg=dict(item)
        cols,rows=cfg.pop('grid')
        margin=cfg.pop('overlap',.08)
        if cfg.get('boxes') or cfg.get('id') or 'area' not in cfg:
            raise ValueError('分块底图请只提供布局、完整范围和唯一名称，正式红框另制')
        for i,j,area in tiles(cfg['area'],cols,rows,margin):
            tile={**cfg,'name':cfg['name']+f'_{i+1}_{j+1}','area':area}
            if 'min_pixels' in cfg:
                box=cfg['area']
                tile['min_pixels']=[math.ceil(v*(area[k+2]-area[k])/(box[k+2]-box[k])) for k,v in enumerate(cfg['min_pixels'])]
            out.append(tile)
    return out

def run(root,requests,refresh=False):
    if not isinstance(requests,list) or not requests:raise ValueError('批取文件须为非空请求数组')
    grouped={};names=set()
    for req in requests:
        if set(req)-{'doc','sha256','method','display_revision','windows','layout'}:
            raise ValueError('未识别的批次选项')
        key=(req['doc'],req['sha256'],req.get('method','native'),req.get('display_revision',''))
        for view in split_windows(req['windows']):
            if view['name'] in names:raise ValueError('同一队列内窗口名称不能重复')
            names.add(view['name'])
            if req.get('layout'):
                if view.get('layout',req['layout'])!=req['layout']:raise ValueError('布局冲突')
                view['layout']=req['layout']
            grouped.setdefault(key,[]).append(view)
    if not names:raise ValueError('缺少取景窗口')
    report=dict(requested=len(names),images=0,reused=0,unmarked_reuses=0,pending=[],batches=[],
                queue=stamp(requests)[:32],technical_review_completed=False)
    for (doc,sha,method,label),windows in grouped.items():
        try:
            with open_doc(root,doc) as opened:
                result,items=capture(root,opened,dict(sha256=sha,method=method,
                      display_revision=label,windows=windows),refresh=refresh)
                report['batches'].append(dict(doc=doc,job=result['job'],pending=result['pending'],
                         items_file='jobs/'+result['job']+'.result.json'))
                report['pending'].extend(result['pending'])
                for k in ['images','reused','unmarked_reuses']:report[k]+=result[k]
        except Exception as e:
            report['pending'].extend(w['name'] for w in windows)
            report['batches'].append(dict(doc=doc,error=str(e)[:400]))
        put(child(root,'queues',report['queue']+'.json'),encode(dict(report,at=now())),replace=True)
    return report,bool(report['pending'])
