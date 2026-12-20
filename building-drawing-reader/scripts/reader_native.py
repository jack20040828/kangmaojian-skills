"""Dedicated CAD document viewport and optional, *geometric only*, T20 dimension hints."""
from __future__ import annotations

from collections import Counter
import io
import math
from pathlib import Path
import zlib
import json

from reader_core import (cad, child, contained, encode, identity, load, put, stamp, now,
                         validate_files, window)
import t20_host


def _point(p):
    return (isinstance(p,list) and len(p)==3 and
            all(type(x) in (int,float) and math.isfinite(x) for x in p))


def segment_hints(raw, probe):
    """Conservative filter for simple chains. Never treat grips as displayed labels."""
    def skip(reason):
        return {"status":"unresolved","reason":reason}
    if not probe or probe.get("error") or probe.get("warnings"):
        return skip("未取得可靠夹点")
    if (probe.get("kind")!="TDbDimension2" or probe.get("handle")!=raw.get("handle")
            or raw.get("rxClass")!=probe["kind"] or probe.get("layer")!=raw["properties"].get("Layer")):
        return skip("图元类型、句柄或图层不对应")
    pts=probe.get("grips",[])
    if len(pts)<5 or pts!=probe.get("stretch") or not all(map(_point,pts)):
        return skip("夹点与拉伸点不完整或不一致")
    a,b=pts[:2]
    p=raw["properties"]
    # Floating-point allowance in drawing coordinates, not a construction tolerance.
    eps=.01
    if any(not _point(p.get(k)) or math.dist(p[k],pt)>eps
           for k,pt in (("StartPoint",a),("EndPoint",b))):
        return skip("整链端点无法与索引独立核对")
    dx,dy=b[0]-a[0],b[1]-a[1]
    length=math.hypot(dx,dy)
    if length<=eps or any(abs(pt[2]-a[2])>eps for pt in pts):
        return skip("零长或不共面")
    def station(pt):
        return ((pt[0]-a[0])*dx+(pt[1]-a[1])*dy)/length

    if not len(pts)%2:
        # Some styles also expose three controls related to the overall span.
        if len(pts)<8 or any(abs(station(v)-target)>eps for v,target in zip(pts[-3:],(0,length/2,length))):
            return skip("额外控制点不符合首中尾位置")
        pts=pts[:-3]
    count=(len(pts)-3)//2
    witnesses=pts[2:3+count]
    cuts=[station(pt) for pt in witnesses]
    spans=[j-i for i,j in zip(cuts,cuts[1:])]
    if abs(cuts[0])>eps or abs(cuts[-1]-length)>eps or min(spans)<=eps:
        return skip("分点顺序或首尾不符")
    mids=[station(pt) for pt in pts[count+3:]]
    if len(mids)!=count or any(abs(m-(u+v)/2)>eps for m,u,v in zip(mids,cuts,cuts[1:])):
        return skip("中点关系不明确，可能有文字移位，须读图")
    return dict(status="geometry_candidate",axis="x" if abs(dy)<=eps else "y" if abs(dx)<=eps else "oblique",
                direction="StartPoint→EndPoint", lengths=[round(v,6) for v in spans],
                division_points=witnesses, native_total=round(length,6))


def _probe_key(rec):
    return {"doc":rec["digest"],"plugin":cad.sha(cad.ROOT/"ReaderView.dll"),
            "rules":cad.sha(Path(__file__))}


def geometry_path(root,rec):
    return child(root,"measurements",stamp(_probe_key(rec))[:32]+".json")


def load_geometry(root,rec):
    if rec["kind"]!="dwg":
        return None
    path=geometry_path(root,rec)
    if not path.exists():
        return None
    table=load(path)
    if table.pop("checksum")!=stamp(table) or table["version"]!=_probe_key(rec):
        raise ValueError("几何补读记录版本错误或损坏，请使用 expand --probe-dimensions --refresh")
    return table


def make_table(opened,probes):
    rec,_,db,meta=opened
    results={}
    by_handle={p["handle"]:p for p in probes}
    if len(by_handle)!=len(probes):
        raise ValueError("原生尺寸编号重复")
    for handle,raw in db.execute("SELECT handle,raw FROM entities WHERE type='TDbDimension2' AND space='model'"):
        obj=json.loads(zlib.decompress(raw))
        sample=by_handle.pop(handle,None)
        basis=segment_hints(obj,sample)
        results[handle]=dict(hint=basis,probe=sample)
    stats=Counter(x["hint"]["status"] for x in results.values())
    return dict(version=_probe_key(rec),created=now(),scope="模型空间 TDbDimension2，不含半径尺寸或嵌套块",
                units=meta["units"],summary=dict(indexed=len(results),probed=len(probes),
                candidates=stats["geometry_candidate"],unresolved=stats["unresolved"],
                segments=sum(len(x["hint"].get("lengths",[])) for x in results.values()),
                unmatched_handles=list(by_handle)),items=results,
                limit="仅按原生夹点与端点得到几何候选。无显示数字保证，非实测净尺寸，单位不明时不能换算。")


def viewport_crop(raw,info,spec):
    """Map WCS to the checked view; draw only hollow, in-bounds reference boxes."""
    from PIL import Image, ImageDraw
    if info.get("error"):
        raise ValueError(info["error"])
    bounds=window(info["bounds"])
    if info["layout"]!=spec["layout"] or not contained(spec["area"],bounds):
        raise ValueError("视图没有覆盖指定图位")
    x,y,w,h=bounds
    with Image.open(io.BytesIO(raw)) as im:
        if im.size!=(info["width"],info["height"]) or im.format!="PNG":
            raise ValueError("原生视图尺寸失配")
        sx,sy=im.width/(w-x),im.height/(h-y)
        if abs(sx/sy-1)>.005:
            raise ValueError("视口纵横比不符，停止图位换算")
        def pixels(rect):
            a,b,c,d=rect
            return [math.floor((a-x)*sx),math.floor((h-d)*sy),math.ceil((c-x)*sx),math.ceil((h-b)*sy)]
        area=pixels(spec["area"])
        if not contained(area,[0,0,im.width,im.height]):
            raise ValueError("视口像素越界")
        cropped=im.crop(area).convert("RGB")
        if all(lo==hi for lo,hi in cropped.getextrema()) or min(cropped.size)<8:
            raise ValueError("画面过小或空白，重核字体、范围和缩放")
        pen=ImageDraw.Draw(cropped)
        for box in spec["boxes"]:
            a,b,c,d=[p-area[j%2] for j,p in enumerate(pixels(box))]
            if not contained([a,b,c,d],[0,0,*cropped.size]) or c<=a or d<=b:
                raise ValueError("红框超出图面")
            pen.rectangle([a,b,c-1,d-1],outline=(255,0,0),width=max(2,round(min(cropped.size)/240)))
        buffer=io.BytesIO()
        cropped.save(buffer,format="PNG")
        return buffer.getvalue(),dict(info,area_pixels=area)


def text_visibility(db,meta,spec,pixels,view):
    """Flag flat patches at expected text positions. Ink is never proof of a correct glyph."""
    from PIL import Image
    if not view.get("area_pixels") or not any(r["model"] and r["name"]==spec["layout"] for r in meta["layouts"]):
        return None
    left,bottom,right,top=view["bounds"]
    sx,sy=view["width"]/(right-left),view["height"]/(top-bottom)
    ox,oy=view["area_pixels"][:2]
    x,y,u,v=spec["area"]
    rows=db.execute("""SELECT handle,x0,y0,x1,y1 FROM texts WHERE space='model' AND
        x0>=? AND y0>=? AND x1<=? AND y1<=? AND x1-x0>=? AND y1-y0>=?
        AND length(trim(text))>=2 ORDER BY id LIMIT 512""",(x,y,u,v,10/sx,8/sy))
    checked,blank=0,[]
    with Image.open(io.BytesIO(pixels)) as im:
        for handle,a,b,c,d in rows:
            if (d-b)*sy>200 or (c-a)*(d-b)*sx*sy>300000:
                continue
            box=[math.ceil((a-left)*sx)-ox+1,math.ceil((top-d)*sy)-oy+1,
                 math.floor((c-left)*sx)-ox-1,math.floor((top-b)*sy)-oy-1]
            if not contained(box,[0,0,*im.size]):
                continue
            checked+=1
            if all(hi-lo<8 for lo,hi in im.crop(box).convert("RGB").getextrema()):
                blank.append(handle)
    return dict(sampled=checked,blank=len(blank),examples=blank[:8],
                limit="抽查有定位的文字区域是否空白，不能证明字形正确或全文已读")


def take(root,opened,windows,*,measure=False,raw_views=False):
    record,data,_,meta=opened
    diagnostic = (record.get("partial_native") and not measure and windows
                  and meta.get("desktop_profile")==t20_host.PROFILE
                  and meta.get("private_shx") is not None and meta.get("proxy_counts",{}).get("graphical")
                  and not meta.get("object_read_failures") and not meta.get("replayed_records"))
    if record["kind"]!="dwg" or (record["restrictions"] and not diagnostic):
        raise ValueError("需要已验证的 DWG 原生宿主和未受阻的工作副本")
    if diagnostic:
        t20_host.validate(dict(meta,cache=record["cache"]),allow_partial=True)
    if measure and (meta["host"]!="desktop" or not meta["custom_entities"]):
        raise ValueError("补读天正线性尺寸须指定天正桌面索引")
    plain=not (meta["custom_entities"] or meta["proxy_counts"].get("graphical") or measure or meta.get("desktop_profile"))
    if not plain and not (t20_host.TARCH/"sys24x64").is_dir():
        raise ValueError("天正自定义图形需匹配的天正环境，普通 CAD 不能代替")
    source=Path(record["source"])
    target=child(root,record["copy"])
    req=dict(handles=[],all_linear_dimensions=measure,
             windows=[dict(area=v["area"],layout=v["layout"]) for v in windows])
    with cad.cad_lock():
        stage=t20_host.run_profile(target,styles=t20_host.rendering_styles(meta,record["cache"]),
            native=req,plain=plain,fonts_from=source,timeout=max(480,90+len(windows)*60))
        try:
            result=load(stage/"views-result.json")
            validate_files(root,record)
            if len(result["images"])!=len(windows) or not result.get("ok"):
                raise ValueError("原生返回窗口与请求不对应")
            table=None
            if measure:
                table=make_table(opened,result["objects"])
                path=geometry_path(root,record)
                put(path,encode(dict(table,checksum=stamp(table))),replace=True)
            views=[]
            for i,(spec,info) in enumerate(zip(windows,result["images"])):
                try:
                    if info.get("error"):
                        raise ValueError(info["error"])
                    if info.get("units")!=meta["units"]:
                        raise ValueError("现场图形单位与缓存不一致")
                    raw=(stage/f"view{i}.png").read_bytes()
                    views.append((raw,info) if raw_views else viewport_crop(raw,info,spec))
                except (ValueError,TypeError,KeyError,OSError) as error:
                    views.append(str(error))
            return table,views
        finally:
            t20_host.private_cleanup(stage)


def measure_dimensions(root,opened,refresh=False):
    record=opened[0]
    table=None if refresh else load_geometry(root,record)
    hit=table is not None
    if table is None:
        table,_=take(root,opened,[],measure=True)
    return dict(identity(record),reused=hit,summary=table["summary"],scope=table["scope"],
                limit=table["limit"],details=str(geometry_path(root,record)))
