"""Optional rectangular subdivision check, without inferring use or clearance."""
from collections import Counter
from itertools import accumulate
import json
import math
import zlib
from pathlib import Path

from reader_core import box4 as valid_rect, same_file, load, stamp, window

# Drawing-coordinate noise only. This is not a construction tolerance.
EPS = 0.01


def near(a, b):
    return abs(a - b) <= EPS


def positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def read_entities(db, scope, model=False):
    clause = "space='model'" if model else "scope=?"
    sql = ("SELECT handle,type,text,layer,x0,y0,x1,y1,raw FROM entities WHERE " + clause +
           " AND is_entity=1 AND is_proxy=0")
    if model:
        sql += """ AND type IN ('AcDbBlockReference','TDbDimension2','TDbText','AcDbText',
                                'TDbDrawingName','TDbSymbElevation')"""
    for row in db.execute(sql, () if model else (scope,)):
        data = json.loads(zlib.decompress(row["raw"]))
        props = data.get("properties", {})
        box = [row[k] for k in ("x0", "y0", "x1", "y1")]
        if not valid_rect(box) or props.get("Visible") is not True:
            continue
        yield dict(handle=row["handle"], kind=row["type"], layer=row["layer"],
                   text=(row["text"] or "").strip(), box=box, props=props,
                   vertices=data.get("vertices") or [])


def inside(outer, inner):
    return all(outer[k] - EPS <= inner[k] and inner[k+2] <= outer[k+2] + EPS for k in (0,1))


def rectangle(entity):
    vertices = entity.get("vertices", [])
    if (entity["kind"] != "AcDbPolyline" or len(vertices) != 4 or
            not entity["props"].get("Closed") or any(v.get("bulge") != 0 for v in vertices)):
        return False
    points = [(v.get("point") or [])[:2] for v in vertices]
    if any(len(p) < 2 for p in points):
        return False
    a,b,c,d = entity["box"]
    return (c-a > EPS and d-b > EPS
            and all(any(near(x,i) and near(y,j) for x,y in points) for i in (a,c) for j in (b,d))
            and all(near(x,i) != near(y,j) for (x,y),(i,j) in zip(points,points[1:]+points[:1])))


def children(db, ref):
    props = ref["props"]
    name, handle = props.get("Name"), props.get("BlockTableRecord")
    if not name or not handle:
        return []
    return [r for r in read_entities(db, "block/" + name)
            if r["props"].get("OwnerId") == handle]


def red_triangle(db, ref):
    lines = [r["props"] for r in children(db,ref)
             if r["kind"] == "AcDbLine" and r["props"].get("ColorIndex") == 1]
    if len(lines) != 3:
        return False
    edges = [[(p.get(k) or [])[:2] for k in ("StartPoint","EndPoint")] for p in lines]
    if any(len(a) != 2 or len(b) != 2 or a == b for a,b in edges):
        return False
    points = Counter(tuple(round(t,3) for t in p) for pair in edges for p in pair)
    if len(points) != 3 or set(points.values()) != {2}:
        return False
    (a,b),(c,d),(x,y) = points
    return abs((a-x)*(d-y)-(b-y)*(c-x)) > EPS


def pane_row(rects, cell, frame):
    """Only adjacent, coincident edges in the same row count as divisions."""
    _,bottom,_,top = cell["box"]
    row = sorted([r for r in rects if r["layer"] == frame["layer"]
                  and near(r["box"][1], bottom) and near(r["box"][3], top)
                  and inside(frame["box"],r["box"])], key=lambda r:r["box"][0])
    if len(row) < 2 or any(not near(a["box"][2],b["box"][0]) for a,b in zip(row,row[1:])):
        return []
    # Require both jambs. A pair of adjacent insets cannot identify a whole row.
    x0,_,x1,_ = frame["box"]
    inset = row[0]["box"][0] - x0
    if not near(inset, x1-row[-1]["box"][2]) or inset > (x1-x0)/10:
        return []
    return row


def read_frame(db, ref):
    transform = ref["props"].get("BlockTransform") or []
    if (len(transform) != 16 or any(type(x) not in (float,int) or not math.isfinite(x) for x in transform)
            or abs(abs(transform[0])-1)>1e-9 or abs(transform[5]-1)>1e-9
            or any(abs(transform[k])>1e-9 for k in (1,2,4,6,8,9))):
        return {}
    raw = children(db,ref)
    rects = [r for r in raw if rectangle(r)]
    def to_model(box):
        a,b,c,d = box
        x,y = transform[0]*a+transform[3],transform[0]*c+transform[3]
        return [min(x,y), b+transform[7], max(x,y), d+transform[7]]
    frames = [r for r in rects if all(near(i,j) for i,j in zip(to_model(r["box"]),ref["box"]))]
    if len(frames) != 1:
        return {}
    frame = frames[0]
    markers = [r for r in raw if r["kind"] == "AcDbBlockReference"
               and inside(frame["box"], r["box"]) and red_triangle(db,r)]
    # A different arrangement on another row makes a bottom chain ambiguous.
    rows = {}
    for cell in rects:
        if cell["layer"] == frame["layer"]:
            row = pane_row(rects,cell,frame)
            if row:
                rows[tuple(r["handle"] for r in row)] = row
    if not rows:
        return {}
    stack = sorted((row[0]["box"] for row in rows.values()),key=lambda b:b[1])
    if (any(not near(low[3],high[1]) for low,high in zip(stack,stack[1:]))
            or not near(stack[0][1]-frame["box"][1],frame["box"][3]-stack[-1][3])):
        return {}
    # A full-width pane has no shared vertical edge, so pane_row skipped it.
    # Ignore the perimeter and its lining enclosing every row. Any other
    # rectangle spanning a division makes the row layout ambiguous.
    edges = {cell["box"][2] for row in rows.values() for cell in row[:-1]}
    for rect in rects:
        a,b,c,d = rect["box"]
        if (rect["layer"] == frame["layer"] and inside(frame["box"],rect["box"])
                and any(a+EPS < x < c-EPS for x in edges)
                and (b > stack[0][1]+EPS or d < stack[-1][3]-EPS)):
            return {}
    def splits(row):
        return sorted(round(to_model(r["box"])[2]-ref["box"][0],3) for r in row)[:-1]
    groups = {tuple(splits(row)) for row in rows.values()}
    if len(groups) != 1:
        return {}
    cuts = list(next(iter(groups)))
    width = round(ref["box"][2]-ref["box"][0],3)
    layout = dict(frame=frame["handle"], splits_mm=cuts,
                  geometry_mm=[round(b-a,3) for a,b in zip([0]+cuts,cuts+[width])],
                  mirrored=transform[0]<0)
    if len(markers) == 1:
        mark = markers[0]
        matches = [(row,r) for row in rows.values() for r in row if inside(r["box"],mark["box"])]
        if len(matches) == 1:
            row,cell = matches[0]
            order = sorted(row,key=lambda r:to_model(r["box"])[0])
            layout["pane_handles"] = [r["handle"] for r in order]
            layout["marker"] = dict(handle=mark["handle"],column=order.index(cell)+1,
                                    row_from_bottom=1+sum(a[0]["box"][1] < cell["box"][1] for a in rows.values()),
                                    bounds=to_model(mark["box"]))
    return layout


def dimension_lines(ref, entities):
    x0,y0,x1,_ = ref["box"]
    found = []
    for row in entities:
        if row["kind"] != "TDbDimension2":
            continue
        a,b = (row["props"].get(k) or [] for k in ("StartPoint","EndPoint"))
        if (len(a)>=2 and len(b)>=2 and near(a[1],b[1]) and 0 < y0-a[1] < x1-x0
                and near(min(a[0],b[0]),x0) and near(max(a[0],b[0]),x1)):
            found.append((y0-a[1],row["handle"]))
    return [h for _,h in sorted(found)]


def compare(window, reading):
    """No nominal opening width, OCR guess or adjacent label supplies a segment."""
    geometry = window.get("geometry_mm")
    window["status"] = "待回图"
    window["reason"] = "回图核窗号、标志所在行、外框和尺寸线端点"
    if geometry and any(not near(a,b) for a,b in zip(geometry,reversed(geometry))):
        window["status"] = "优先读图"
        window["reason"] = "偏心分格，逐段读回同窗号下方尺寸链"
    if not reading:
        return
    if (reading.get("label") != window["label"] or reading.get("instance") != window["instance"]
            or not window.get("dimension_handles")
            or reading.get("dimension") != window["dimension_handles"][0]):
        raise ValueError("窗号、实例或最近的分段尺寸线未对应同一大样")
    values = reading.get("segments_mm")
    if (not isinstance(values,list) or len(values) < 2 or not all(map(positive,values))
            or not isinstance(reading.get("proof"),str) or not reading["proof"].strip()):
        raise ValueError("请沿图面从左至右读回分段尺寸（mm），保留图证定位")
    window.update(segments_mm=values, proof=reading["proof"], dimension=reading["dimension"])
    if (not geometry or not window.get("marker") or not window.get("matched_label") or
            len(geometry) != len(values) or not near(sum(values),sum(geometry))):
        window["reason"] = "标志、同号文字、总宽或分段数未能对应，不能直接判定"
        return
    annotated = list(accumulate(values))[:-1]
    discrepancies = [round(mark-drawn,3) for drawn,mark in zip(window["splits_mm"],annotated)]
    window.update(annotated_splits_mm=annotated, offset_mm=discrepancies)
    # Rounding applies to each displayed length, not to the cumulative split.
    # JSON 500 and 500.0 carry the same information about display precision.
    if (any(abs(x)>EPS for x in discrepancies)
            and all(float(value).is_integer() and abs(value-drawn)<=0.5
                    for value,drawn in zip(values,geometry))):
        window.update(status="待回图",reason="读数可能按毫米取整，复核显示精度与尺寸端点")
    elif any(abs(x)>EPS for x in discrepancies):
        window.update(status="分格矛盾",reason="图形中梃与标注分点不重合，先复读标志格和分格表达，另核成品净空")
    else:
        window.update(status="横向分格相符",reason="仅横向分点对应，另核竖向分格和成品净空")



def verify(opened, spec):
    record, data, db, meta = opened
    if (record["kind"]!="dwg" or meta["host"]!="desktop" or meta["units"]!="Millimeters"
        or meta["replayed_records"] or meta["proxy_counts"].get("graphical")):
        raise ValueError("分格比对须有图纸单位为毫米、无图形代理、非恢复的桌面索引。未知单位须回原图。")
    if spec.get("source_sha256") != record["sha256"]:
        raise ValueError("窗格记录与本图版本不符")
    label, handle = spec["label"], spec["instance"]
    if not isinstance(label,str) or not label or not isinstance(handle,str):
        raise ValueError("请指定实际窗号和实例编号")
    registered = [s for s in data["inventory"]["sheets"] if s["id"]==spec["sheet"]]
    if len(registered)!=1 or not any(r["name"]==registered[0]["layout"] and r["model"] for r in meta["layouts"]):
        raise ValueError("窗大样必须位于已登记的模型图幅")
    sheet=registered[0]["window"]
    entities=[r for r in read_entities(db,None,True) if inside(sheet,r["box"])]
    refs=[r for r in entities if r["kind"]=="AcDbBlockReference" and r["handle"]==handle
          and r["props"].get("Name")==label]
    if len(refs)!=1:
        raise ValueError("窗号、实例和图幅未唯一对应")
    ref=refs[0]
    x0,y0,x1,_=ref["box"]
    labels=[r["handle"] for r in entities if r["text"]==label and y0-(x1-x0)<r["box"][1]<y0
            and x0<=r["box"][0]<=x1]
    result=dict(id="E:"+handle,source_sha256=record["sha256"],sheet=spec["sheet"],instance=handle,
                label=label,bounds=ref["box"], dimension_handles=dimension_lines(ref,entities),
                matched_label=labels[0] if len(labels)==1 else None,**read_frame(db,ref))
    reading=spec if "segments_mm" in spec else None
    if reading:
        path=Path(spec["proof"])
        same_file(path,spec["proof_sha256"],"回读图像缺失或已变动")
        receipt=load(path.with_suffix(".json"))
        if receipt.get("source_sha256")!=record["sha256"] or receipt.get("sha256")!=spec["proof_sha256"]:
            raise ValueError("图证回执与原图或图片版本不符")
        if "identity" in receipt:
            if receipt.pop("checksum")!=stamp(receipt) or receipt["identity"]["version"]!=record["digest"]:
                raise ValueError("图证回执已变化")
            proof_area=receipt["identity"]["spec"]["area"]
            proof_layout=receipt["identity"]["spec"]["layout"]
        else:
            proof_area=receipt["window"]["area"]
            proof_layout=receipt["layout"]
        dimension=next((r for r in entities if r["handle"]==reading.get("dimension")),None)
        if (registered[0]["layout"]!=proof_layout or not inside(window(proof_area),ref["box"])
                or not dimension or not inside(proof_area, dimension["box"])):
            raise ValueError("尺寸线、窗框或实际布局不在图证范围")
        if not isinstance(spec.get("read_by"),str) or not spec["read_by"].strip():
            raise ValueError("须注明谁从原图读回了分段值")
        result.update(proof_sha256=spec["proof_sha256"],read_by=spec["read_by"])
    compare(result, reading)
    if data.get("geometry_probe") and result["dimension_handles"]:
        nearest=result["dimension_handles"][0]
        probe=data["geometry_probe"]["items"].get(nearest,{}).get("hint",{})
        result["grip_dimension"]=nearest
        result["grip_status"]=probe.get("status")
        if probe.get("lengths") and probe.get("axis")=="x":
            vals=probe["lengths"]
            if probe["division_points"][0][0]>probe["division_points"][-1][0]:
                vals=list(reversed(vals))
            result["geometric_chain_mm"]=vals
            if result.get("geometry_mm") and len(vals)==len(result["geometry_mm"]):
                result["candidate_offset_mm"]=[round(v-w,3) for v,w in zip(
                    list(accumulate(vals))[:-1],result["splits_mm"])]
            if reading and (len(vals)!=len(reading["segments_mm"]) or
                            any(abs(v-w)>.5 for v,w in zip(vals,reading["segments_mm"]))):
                result.update(status="待回图",reason="标注读数与夹点候选不一致，核是否改写、缩放或读错位置")
    result["limit"]="仅读回横向分段，标志、真实净空和技术适用性仍需核查"
    return result
