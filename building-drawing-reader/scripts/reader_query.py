"""Located hits, unresolved locations and key-based expansion. No model calls."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import zlib

from reader_core import (cad, box4, window, contained, overlaps, frames, xy,
                         stamp, write_export, identity, encode)

TYPES = ("text","entity","opening","group","sheet","frame","layer","dimension","gap","ocr")
_GEOM = ("Position","StartPoint","EndPoint","Center","Radius","Height","Rotation","Measurement",
         "DimensionText","TextPosition","Dimlfac","BlockTableRecord","BlockTransform","ScaleFactors",
         "Name","Visible","Normal","XLine1Point","XLine2Point","DimLinePoint")
_FIELDS = ("Label","Width","Height","WinSill","DoorSill","HoleType")
_DEFAULTS = dict(kind="text", text=None, label=None, handle=None, layer=None, type=None, layout=None,
                 scope=None, sheet=None, page=None, area=None, unlocated=False, issues=False)


def trimmed(text, maximum=160):
    return (text[:maximum]+"…") if len(text) > maximum else text


def printed(rows, columns=None):
    keys = columns if columns else list(dict.fromkeys(k for row in rows for k in row))
    return {"columns": keys, "rows": [[r.get(k) for k in keys] for r in rows]}


def paginate(root, base, rows, conditions, *, limit=20, max_bytes=8192, cursor=None,
             count=False, export=False, columns=None):
    """Bound the *serialized* response. Do not trim an object to fit a page."""
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("每页行数应为 1 至 200")
    if type(max_bytes) is not int or not 1536 <= max_bytes <= 262144:
        raise ValueError("每页字节上限应为 1536 至 262144")
    if count and cursor:
        raise ValueError("计数不能使用分页游标")
    if isinstance(columns,str):
        columns=columns.split(",")
    if columns:
        known = set(k for r in rows for k in r)
        if (not isinstance(columns, list) or not all(isinstance(s,str) and s for s in columns)
                or len(set(columns)) != len(columns) or (rows and not set(columns) <= known)):
            raise ValueError("字段名必须来自同一类查询的 columns，不可重复")
        if "id" not in columns:
            columns=["id",*columns]
    signature = stamp([base.get("doc"),conditions,columns,max_bytes,limit,len(rows)])
    start = 0
    if cursor:
        try:
            start = int(cad.continue_after(cursor,signature))
            if start <= 0 or start >= len(rows):
                raise ValueError()
        except (ValueError, TypeError) as e:
            raise ValueError("游标无效，或已换图、换查询、调整分页条件") from e
    obj = dict(base, total=len(rows), offset=start)
    if export:
        obj["export"] = write_export(root, dict(base,query=conditions,items=rows))
    batch = [] if count else rows[start:start+limit]
    while True:
        end=start+len(batch)
        token = cad.cursor_token(signature,str(end)) if end<len(rows) and batch else None
        page = dict(obj, returned=len(batch), remaining=len(rows)-end, next_cursor=token,
                    **printed(batch,columns))
        if len(encode(page)) <= max_bytes-48:
            return page
        if len(batch)>1:
            batch=batch[:max(1,int(len(batch)*.75))]
        elif batch:
            # Large native records remain local. The placeholder keeps the actual id and version.
            if "details_in_file" in obj:
                raise ValueError("字节上限过小，无法返回最小来源信息，请提高 --max-bytes")
            obj["details_in_file"] = write_export(root, dict(base, query=conditions, items=batch))
            batch=[dict(id=batch[0]["id"], payload="详情见 details_in_file，尚未回图")]
            columns=None
        else:
            raise ValueError("字节上限过小，请提高 --max-bytes")


def measurement(raw):
    props = raw.get("properties", {})
    return dict(start=props.get("StartPoint") or props.get("XLine1Point"),
                end=props.get("EndPoint") or props.get("XLine2Point"),
                measurement=props.get("Measurement"),override=props.get("DimensionText"),
                displayed=[p.get("text") for p in raw.get("displayText", [])],
                scale=raw.get("com",{}).get("Scale"),dimlfac=props.get("Dimlfac"),
                note="不从包围盒或整段长度推定分段值、净宽或净高")


def entity(db, handle):
    row=db.execute("SELECT * FROM entities WHERE handle=? AND is_entity=1",(handle.upper(),)).fetchone()
    if not row:
        raise ValueError("未找到指定图元 "+handle)
    return row, json.loads(zlib.decompress(row["raw"]))


def cad_text_row(row, meta, sheets, *, complete=False):
    area=xy(row)
    layout=cad.layout_name(row["scope"],meta)
    return dict(id="T:"+row["id"], text=row["text"] if complete else trimmed(row["text"]),
                handle=row["handle"], layout=layout, bounds=area,
                sheets=frames(area,layout,sheets), instance=row["instance"],
                text_shortened=not complete and len(row["text"])>160)


def cad_rows(data, db, meta, q):
    inv=data["inventory"]
    sheets=inv["sheets"]
    kind=q.kind
    if kind in ("text","entity","dimension"):
        filt=argparse.Namespace(text=(q.text or "") if kind=="text" else None,
               handle=q.handle,type=q.type,layer=q.layer,scope=q.scope,layout=q.layout)
        table,key,where,values=cad.query_conditions(meta,filt)
        if kind=="dimension":
            where+=" AND (type LIKE '%Dimension%' OR type LIKE '%RadiusDim%' OR dxf='DIMENSION')"
        if kind!="text" and q.text:
            where+=" AND instr(lower(text),lower(?))>0"
            values.append(q.text)
        fields = "*" if kind!="entity" else "handle,scope,type,dxf,layer,text,x0,y0,x1,y1,space,is_proxy"
        sql = "SELECT "+fields+where+" ORDER BY "+key
        for row in db.execute(sql,values):
            if kind=="text":
                yield cad_text_row(row,meta,sheets,complete=True)
            else:
                area=xy(row)
                layout=cad.layout_name(row["scope"],meta) if row["space"]!="block" else None
                item=dict(id="E:"+row["handle"],type=row["type"],dxf=row["dxf"],layer=row["layer"],
                          text=row["text"],layout=layout,bounds=area,sheets=frames(area,layout,sheets),
                          proxy=bool(row["is_proxy"]),space=row["space"])
                if kind=="dimension":
                    raw=json.loads(zlib.decompress(row["raw"]))
                    item.update({k:v for k,v in measurement(raw).items() if k!="note"})
                    if data.get("geometry_probe"):
                        extra=data["geometry_probe"]["items"].get(row["handle"],{}).get("hint",{})
                        item["probe_status"]=extra.get("status","unsupported")
                        item["candidate_lengths"]=extra.get("lengths")
                yield item
        return
    if kind=="opening":
        by_group={g["id"]:g for g in inv["groups"]}
        for r in inv["locations"]:
            g=by_group[r["group_id"]]
            if q.scope!="all" and r["space"]!=q.scope:
                continue
            if q.type and q.type not in (g["type"],g["dxf"]):
                continue
            if q.layer and q.layer not in (r["layer"],r["effective_layer"]):
                continue
            if q.handle and r["handle"]!=q.handle.upper():
                continue
            if q.label and q.label!=g["label"]:
                continue
            if q.text and q.text.casefold() not in str(g["label"] or g["block"] or "").casefold():
                continue
            if q.issues and not (r["missing_fields"] or r["invalid_fields"] or r["field_errors"]
                                 or r["geometry_error"] or not box4(r["bounds"])):
                continue
            yield dict(id="O:"+r["id"],label=g["label"],width=g["width"],height=g["height"],
                       sill=g["win_sill"],threshold=g["door_sill"],layer=r["effective_layer"],origin=g["origin"],
                       layout=r["layout"],sheets=r["sheet_ids"],bounds=r["bounds"],
                       missing=r["missing_fields"],invalid=r["invalid_fields"],
                       group=g["id"],type=g["type"])
        return
    if kind=="group":
        for g in inv["groups"]:
            yield dict(g,id="G:"+g["id"])
    elif kind=="sheet":
        for r in sheets:
            yield dict(id="S:"+r["id"],layout=r["layout"],bounds=r["window"],status="登记范围，仍核图签")
    elif kind=="frame":
        for r in inv["sheet_candidates"]:
            yield dict(id="F:"+r["handle"],layout=r["layout"],bounds=r["window"],
                       numbers=[x["text"] for x in r["number_candidates"]][:4],
                       titles=[x["text"] for x in r["title_candidates"]][:4],
                       more_labels=len(r["number_candidates"])>4 or len(r["title_candidates"])>4,
                       reason=r["reason"],verified=False)
    elif kind=="layer":
        for i,r in enumerate(data["layer_usage"]):
            yield dict(r,id="L:"+str(i))
    elif kind=="gap":
        for r in data["missing_positions"]:
            yield dict(id="T:"+r["id"],issue="无定位外框",text=r["text"],layout=r["layout"],bounds=None)
        for r in data["field_gaps"]:
            limits=r["bounds"]
            area=[limits[0][0],limits[0][1],limits[1][0],limits[1][1]] if limits else None
            yield dict(id="E:"+r["handle"],issue="原生字段未取到",type=r["type"],reasons=r["reasons"],
                       layout=cad.layout_name(r["scope"],meta),bounds=area)
        for r in inv["locations"]:
            if r["missing_fields"] or r["invalid_fields"] or r["field_errors"] or r["geometry_error"]:
                yield dict(id="O:"+r["id"],issue="洞口属性需复读",missing=r["missing_fields"],
                           invalid=r["invalid_fields"],layout=r["layout"],bounds=r["bounds"])
        for i,r in enumerate(inv["unresolved"]):
            yield dict(id="U:"+str(i),issue="代理或放置关系未解",reason=r["reason"],
                       layout=cad.layout_name(r.get("scope",""),meta),bounds=None)
        for i,r in enumerate(inv["unresolved_fonts"]):
            yield dict(id="K:"+str(i),issue="字体需核",font=r.get("name"),unresolved=r.get("unresolved"))
        for i,r in enumerate(inv["external_references"]):
            yield dict(id="X:"+str(i),issue="外参需核",name=r.get("name"),status=r.get("status"))
        for i,r in enumerate(inv["nested_text_truncations"]):
            yield dict(id="N:"+str(i),issue="嵌套展开中断",path=r)


def pdf_rows(data,q):
    if q.page is not None and (type(q.page) is not int or not 1 <= q.page <= len(data["pages"])):
        raise ValueError("页码超出 PDF 物理页范围")
    if q.kind=="ocr":
        for item in data.get("ocr",[]):
            if not q.page or q.page==item["page"]:
                yield {k:v for k,v in item.items() if k!="words"}
        return
    for item in data["pages"]:
        if q.page and item["page"]!=q.page:
            continue
        if q.kind=="text":
            yield from item["entries"]
        elif q.kind=="sheet" or item["warnings"]:
            yield dict(id="P"+str(item["page"]),page=item["page"],bounds=item["rect"],
                       label=item["label"],rotation=item["rotation"],
                       entries=len(item["entries"]),warnings=item["warnings"])


def prepare(record, data, conditions):
    if set(conditions)-set(_DEFAULTS):
        raise ValueError("未知筛选条件 "+str(sorted(set(conditions)-set(_DEFAULTS))))
    q=argparse.Namespace(**{**_DEFAULTS,**conditions})
    if q.kind not in TYPES or q.scope not in (None,"model","paper","all"):
        raise ValueError("未知查询类别或空间")
    for k in ("layout","sheet","text","layer","type","handle","label"):
        if getattr(q,k) is not None and (not isinstance(getattr(q,k),str) or not getattr(q,k)):
            raise ValueError("无效的检索条件 "+k)
    if q.area is not None:
        window(q.area)
    if type(q.issues) is not bool or type(q.unlocated) is not bool:
        raise ValueError("issues 与 unlocated 须为布尔值")
    if record["kind"]=="pdf":
        if (q.kind not in ("sheet","text","gap","ocr") or q.scope or q.handle or q.type or q.layer or
                q.layout or q.label or q.sheet or q.issues or (q.area and not q.page)):
            raise ValueError("PDF 仅支持 text/sheet/gap/ocr，按区域检索须指定 --page 物理页")
        return q
    if q.kind=="ocr":
        raise ValueError("OCR 检索只支持已取图复读的 PDF")
    if q.page is not None or ((q.label or q.issues) and q.kind!="opening"):
        raise ValueError("DWG 仅 opening 支持 --label 或 --issues，不能指定 PDF 页码")
    if q.kind not in ("opening","entity","dimension","text") and (q.layer or q.type or q.handle or q.scope):
        raise ValueError("此类别不支持图层、类型、句柄或空间筛选")
    if q.kind in ("group","layer") and (q.area or q.sheet or q.layout or q.unlocated):
        raise ValueError("统计组不代表具体图位，请使用 opening、text 或 entity 过滤区域")
    if q.sheet:
        sheets=data["inventory"]["sheets"]
        found=[s for s in sheets if s["id"]==q.sheet]
        if not found:
            wanted=q.sheet.upper().removeprefix("建施").strip()
            found=[s for s in sheets if s["id"].rsplit("/",1)[-1].upper()==wanted
                   and (not q.layout or s["layout"]==q.layout)]
        if len(found)!=1:
            raise ValueError("图号未登记或不唯一，请核实 --kind sheet")
        ref=found[0]
        if (q.layout and q.layout!=ref["layout"]) or (q.area and not contained(q.area,ref["window"])):
            raise ValueError("图幅与指定布局或范围不一致")
        q.sheet=ref["id"]
        q.layout=ref["layout"]
        q.area=q.area or ref["window"]
    if q.layout:
        rows=[r for r in data["inventory"]["layouts"] if r["name"]==q.layout]
        if len(rows)!=1:
            raise ValueError("布局不存在或不唯一")
        expected="model" if rows[0]["model"] else "paper"
        if q.scope and q.scope not in ("all",expected):
            raise ValueError("布局与指定空间不一致")
        q.scope=expected
    if q.area and q.kind in ("sheet","frame","gap") and not q.layout:
        raise ValueError("图幅或缺口在不同坐标系，区域查询请指定 --layout")
    if q.area and (q.scope=="paper" and not q.layout):
        raise ValueError("纸空间范围查找须指定 --layout，不能将不同布局重叠计算")
    if q.area and q.scope=="all":
        raise ValueError("空间查询须指定具体模型或布局，不能混用图块定义坐标")
    q.scope=q.scope or "model"
    return q


def search(opened, conditions):
    record, data, db, meta = opened
    q=prepare(record,data,conditions)
    pdf=record["kind"]=="pdf"
    seq=pdf_rows(data,q) if pdf else cad_rows(data,db,meta,q)
    unlocated, rows = 0, []
    counts=Counter()
    for item in seq:
        if q.layout and item.get("layout") != q.layout:
            continue
        if q.text and (pdf or q.kind not in ("text","opening","dimension","entity")):
            hay = item["text"] if "text" in item else cad.js(item)
            if q.kind=="ocr":
                hay="".join(hay.split())
            if (("".join(q.text.split()) if q.kind=="ocr" else q.text).casefold() not in hay.casefold()):
                continue
        if q.kind not in ("group","layer"):
            area=item.get("bounds")
            if not box4(area):
                unlocated+=1
                if q.area and not q.unlocated:
                    continue
            elif q.unlocated or (q.area and not overlaps(area,q.area)):
                continue
        if q.kind=="opening":
            counts[item["origin"]]+=1
        rows.append(item)
    info=dict(identity(record),kind_of_result=q.kind, unlocated=unlocated, scope=q.scope,
              restrictions=record["restrictions"],cautions=record["cautions"])
    if q.area:
        info.update(window=q.area, sheet=q.sheet, unknown_membership=unlocated,
                    exact_window_count=None if unlocated or q.unlocated else len(rows))
    if not pdf and not q.scope=="all" and q.kind in ("entity","dimension","opening","text") and not q.layout:
        info["scope_note"]="当前按模型或指定空间查询，其他布局须单独核对"
    if q.unlocated:
        info["scope_note"]="未定位候选，不代表属于所选图位"
    if not pdf and q.kind in ("frame","gap","layer","sheet","group") and not q.layout:
        info["scope"]="all"
        info.pop("scope_note",None)
    if q.kind=="ocr":
        info.update(scope_note="仅查已有 OCR 选区，字形和位置须复读原页，不代表全文。",
                    ocr_blocked=sum(not z.get("archived") for z in data.get("ocr_blocked",[])),
                    ocr_archived_not_used=sum(bool(z.get("archived")) for z in data.get("ocr_blocked",[])))
    if counts:
        info["origins"]=dict(counts)
    return info, rows


def _attrs(native):
    p = native.get("properties") or {}
    result = dict(native_type=native.get("rxClass"), object_handle=native.get("handle"),
                  layer=p.get("Layer"), visible_attribute=p.get("Visible"),
                  owner=p.get("OwnerId"), geometry={k:p[k] for k in _GEOM if k in p},
                  attributes=native.get("com") or {},
                  display_text=native.get("displayText", []),
                  field_errors=native.get("comErrors", {}))
    if native.get("propertyErrors"):
        result["geometry_errors"]=native["propertyErrors"]
    if native.get("isProxy") or native.get("readError"):
        result["blocked"]=native.get("readError") or "图形代理，必须在对应 CAD 宿主复核"
    if "Dimension" in str(native.get("rxClass")) or native.get("rxClass")=="TDbRadiusDim":
        result["dimension"]=measurement(native)
    return result


def _select(seq, test, message="未找到唯一位置"):
    items=[r for r in seq if test(r)]
    if len(items)!=1:
        raise ValueError(message)
    return items[0]


def resolve(opened, key, raw=False):
    record,data,db,meta=opened
    if not isinstance(key,str) or not key.strip():
        raise ValueError("需要本版图位 id")
    if record["kind"]=="pdf":
        if key.startswith("R:"):
            return _select(data.get("ocr",[]),lambda r:r["id"]==key,"缺少该 OCR 图证或已失效")
        if not key.startswith("P"):
            raise ValueError("PDF 使用物理页编号如 P1、P1:B3")
        page=_select(data["pages"], lambda p: key.split(":")[0]=="P"+str(p["page"]))
        if ":" not in key:
            return dict(id=key,page=page["page"],bounds=page["rect"],rotation=page["rotation"],
                        warnings=page["warnings"],blocks=len(page["entries"]),label=page["label"])
        return dict(_select(page["entries"], lambda x:x["id"]==key),rotation=page["rotation"])
    inv=data["inventory"]
    prefix,sep,value=key.partition(":")
    if not sep or not value:
        raise ValueError("图元、文字、洞口分别用 E:句柄、T:索引编号、O:实例编号")
    native=None
    if prefix=="T":
        t=db.execute("SELECT * FROM texts WHERE id=?", (value,)).fetchone()
        if not t:
            raise ValueError("文字记录不存在 "+value)
        result=cad_text_row(t,meta,inv["sheets"],complete=True)
        _,native=entity(db,t["handle"])
        result["instance_path"]=value.split("#")[0]
        if t["instance"]:
            result["geometry_context"]="bounds 为实例位置，原生属性及局部几何可能属于块定义"
    elif prefix=="E":
        r,native=entity(db,value)
        layout=cad.layout_name(r["scope"],meta) if r["space"]!="block" else None
        area=xy(r)
        result=dict(id="E:"+r["handle"],text=r["text"],layout=layout,space=r["space"],scope=r["scope"],
                    bounds=area,sheets=frames(area,layout,inv["sheets"]))
        if r["space"]=="block":
            result["limit"]="块定义不能直接作图位，使用对应的实例路径"
    elif prefix=="O":
        loc=_select(inv["locations"],lambda x:x["id"]==value)
        g=_select(inv["groups"],lambda x:x["id"]==loc["group_id"])
        result=dict(loc,id=key,group=g,sheets=loc["sheet_ids"])
        if loc.get("placement"):
            result["geometry_context"]="按插入链变换的实例位置，原生属性须与块定义区分"
        _,native=entity(db,loc["handle"])
    elif prefix=="F":
        f=_select(inv["sheet_candidates"],lambda x:x["handle"]==value)
        result=dict(f,id=key,bounds=f["window"])
    elif prefix=="S":
        s=_select(inv["sheets"],lambda x:x["id"]==value)
        result=dict(s,id=key,bounds=s["window"])
    elif prefix=="G":
        result=dict(_select(inv["groups"],lambda x:x["id"]==value),id=key,
                    position_ids=["O:"+x["id"] for x in inv["locations"] if x["group_id"]==value])
    elif prefix in ("K","U","X","N","L") and value.isdecimal():
        rows=(data["layer_usage"] if prefix=="L" else inv[dict(
            K="unresolved_fonts",U="unresolved",X="external_references",N="nested_text_truncations")[prefix]])
        if not 0<=int(value)<len(rows):
            raise ValueError("缺口序号超出范围")
        result=dict(id=key,detail=rows[int(value)])
    else:
        raise ValueError("不支持这个图位编号 "+key)
    if native is not None:
        origin=_attrs(native)
        if "layout" in result and result["layout"] is None:
            origin["location_status"]="位置未核"
        result.update(origin)
        if data.get("geometry_probe"):
            sample=data["geometry_probe"]["items"].get(native["handle"])
            if sample:
                result["geometry_candidate"]=sample["hint"]
                result["geometry_limit"]=data["geometry_probe"]["limit"]
                if raw:
                    result["probe"]=sample["probe"]
        if raw:
            result["native_record"]=native
    return result


def expand(opened, ids, *, raw=False, related=False):
    if not ids or len(set(ids))!=len(ids):
        raise ValueError("请提供不重复的图位 id")
    record, data, db, meta = opened
    rows = [resolve(opened,k,raw) for k in ids]
    info = dict(identity(record),restrictions=record["restrictions"],interpretation="原生参数与显示片段仅供回图。非实物数量、成品净空或审查结论。")
    if related:
        if not db:
            raise ValueError("PDF 关联部位请用 find --text 检索，再按页展开")
        for r in rows:
            label = (r.get("attributes",{}).get("Label") or r.get("group",{}).get("label")
                     or r.get("label") or r.get("text"))
            if not isinstance(label,str) or not label.strip():
                r["related_status"]="本处没有已知标号，按图位核实"
                continue
            labels = [z["id"] for z in db.execute(
                "SELECT id FROM texts WHERE text=? COLLATE NOCASE AND space IN ('model','paper') ORDER BY id",(label,))]
            groups={g["id"] for g in data["inventory"]["groups"] if g.get("label")==label}
            locs=[q for q in data["inventory"]["locations"] if q["group_id"] in groups]
            r["related"]=dict(label=label, text_hit_count=len(labels),
                text_refs=["T:"+j for j in labels[:12]], more_text=len(labels)>12,
                placement_count=len(locs), placements=["O:"+l["id"] for l in locs[:12]],
                more_placements=len(locs)>12, sheet_histogram=dict(Counter(
                    s for q in locs for s in q["sheet_ids"])),
                meaning="同号候选。表行、详图、重复图例和标准层须另行核定，全清单用 find --kind opening --label")
    return info,rows


def instances(opened, spec):
    """Apply confirmed plan/detail roles; never assume one INSERT equals one physical item."""
    rec, _, db, _=opened
    if rec["kind"]!="dwg" or spec.get("source_sha256")!=rec["sha256"]:
        raise ValueError("实例核对须提供本版 DWG 指纹")
    label=spec["label"]
    if not isinstance(label,str) or not label.strip() or not isinstance(spec.get("read_by"),str) or not spec["read_by"].strip():
        raise ValueError("请记录实际标号及楼层归属确认人")
    if not isinstance(spec.get("groups"),list):
        raise ValueError("请提供逐组实例清单")
    _,openings=search(opened,dict(kind="opening",label=label,scope="all"))
    pool={x["id"]:x for x in openings}
    rows=[]; assigned=set(); on_plan=0; occurrences=0; excluded=0
    for group in spec["groups"]:
        ids=group["ids"]
        if not isinstance(ids,list) or not ids or not all(isinstance(k,str) for k in ids):
            raise ValueError("每组都须指定实际 O: 编号")
        floors=group.get("floors",[])
        role=group["role"]
        if (role not in ("plan","detail") or not isinstance(floors,list)
            or not all(isinstance(n,str) and n.strip() and n==n.strip() for n in floors)
            or len(set(floors))!=len(floors) or (role=="plan")!=bool(floors)
            or not isinstance(group.get("basis"),str) or not group["basis"].strip()):
            raise ValueError("平面须给出不重复的栋层，详图不可计层。每组须有核图依据。")
        anchor=resolve(opened,group["title"])
        if not anchor.get("text") or not group["title"].startswith("T:") or len(anchor["sheets"])!=1:
            raise ValueError("要求图内可定位且图幅唯一的标题文字")
        for k in ids:
            if k in assigned or k not in pool or pool[k]["sheets"]!=anchor["sheets"]:
                raise ValueError("图元重复、异号、不在同一图幅或图框尚未核清 "+k)
            assigned.add(k)
            if role=="plan":
                on_plan+=1
                occurrences+=len(floors)
            else:
                excluded+=1
            rows.append(dict(id=k,sheet=anchor["sheets"][0],role=role, floors=floors, title=group["title"],
                             title_text=anchor["text"],basis=group["basis"],bounds=pool[k]["bounds"]))
    left=sorted(set(pool)-assigned)
    for key in left:
        rows.append(dict(id=key,role="unassigned",bounds=pool[key]["bounds"]))
    text_hits=db.execute("SELECT count(*) FROM texts WHERE text=? AND space IN ('model','paper')",(label,)).fetchone()[0]
    head=dict(identity(rec),label=label,read_by=spec["read_by"],text_hits=text_hits,placements=len(pool),
              counted_plan_entities=on_plan,excluded_detail=excluded,unassigned=len(left),
              floor_occurrences=occurrences,issue="仅核同号候选的楼层登记，不自动认定实物完整或技术合规。")
    if "schedule" in spec:
        a,b=[resolve(opened,spec["schedule"][k]) for k in ("label_id","quantity_id")]
        if (not all(x["id"].startswith("T:") for x in (a,b)) or a["text"].strip()!=label
                or not b["text"].strip().isdecimal() or len(a["sheets"])!=1 or a["sheets"]!=b["sheets"]
                or a["id"]==b["id"] or not box4(a["bounds"]) or not box4(b["bounds"])
                or a["bounds"][1]>b["bounds"][3] or a["bounds"][3]<b["bounds"][1]):
            raise ValueError("表行编号、数量、图幅或水平位置未对应。旋转表格需回图人工校准。")
        qty=int(b["text"].strip())
        head.update(schedule=spec["schedule"],schedule_quantity=qty,
                    quantity_agrees=qty==occurrences if not left and pool else None)
    return head,rows
