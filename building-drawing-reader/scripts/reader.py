"""建筑识图. Run with local Python 3.12 and -B -X utf8. Results are JSON, paths are local."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time
import uuid

from reader_core import (VERSION, child, encode, load, put, stamp, now, identity,
                         describe, open_doc, write_export)
from reader_scan import scan_one
from reader_query import search, paginate, expand, instances, TYPES, _DEFAULTS
from reader_capture import capture, receipt, check_environment


def pdf_revisits(root,record,data):
    """A readback is a separate observation. It never repairs a missing text layer."""
    warnings={p["page"]:p["rect"] for p in data["pages"] if p["warnings"]}
    observed={}
    if warnings:
        for path in child(root,"notes").glob("*/*.json"):
            try:
                check=load(path)
                if check["version"]!=record["digest"] or stamp(check)[:24]!=path.stem:
                    continue
                proof=receipt(root,record,check["evidence"],current=False)
                spec=proof["identity"]["spec"]
                page=spec["page"]
                if check["image"]!=proof["sha256"] or page not in warnings:
                    continue
                key=(page,check["evidence"])
                if key not in observed or check["at"]>observed[key]["at"]:
                    check["scope"]="full" if spec["area"]==warnings[page] else "partial"
                    observed[key]=check
            except (OSError,KeyError,ValueError,TypeError):
                continue
    full={p for (p,_),v in observed.items() if v["scope"]=="full" and v["status"]=="read"}
    partial={p for (p,_),v in observed.items() if v["status"]=="read"}-full
    return dict(text_layer_alerts=len(warnings),full_page_readbacks=len(full),partial_only=len(partial),
                without_full_page_readback=len(warnings)-len(full),full_pages=sorted(full)[:25],
                partial_pages=sorted(partial)[:25])


def scan_status(row):
    if row.get("partial_native"):
        return "天正部分可读，代理待核"
    return "有阻断" if row["restrictions"] else "可查询，须回图"


def catalog(root):
    result=[]
    for file in sorted(child(root,"records").glob("*.json")):
        try:
            with open_doc(root,file.stem) as opened:
                record=opened[0]
                check_environment(record,opened[3])
                item=dict(describe(record),status=scan_status(record))
                if record["kind"]=="pdf":
                    item["visual_check"]=pdf_revisits(root,record,opened[1])
                result.append(item)
        except Exception as error:
            result.append(dict(doc=file.stem,status="受阻",reason=str(error)))
    return result


def scan(a):
    root=a.work
    inputs=[]
    for path in a.sources:
        if path.is_dir():
            if path.resolve().is_relative_to(root):
                raise ValueError("请把 --work 与原件目录分开")
            entries=path.rglob("*") if a.recursive else path.iterdir()
            inputs.extend(sorted(x for x in entries if x.is_file() and x.suffix.lower() in (".pdf",".dwg")
                                 and not x.resolve().is_relative_to(root)))
        else:
            inputs.append(path)
    inputs=list(dict.fromkeys(p.resolve() for p in inputs))
    if not inputs or (len(inputs)>1 and (a.sheets or a.index)):
        raise ValueError("没有原图，或 --sheets、--index 指向多图。请逐文件登记")
    root.mkdir(parents=True,exist_ok=True)
    results=[]
    for source in inputs:
        try:
            row=scan_one(root,source,host=a.host,index=a.index,refresh=a.refresh,sheets=a.sheets)
            row["status"]=scan_status(row)
        except Exception as exc:
            row=dict(file=str(source),status="受阻",reason=str(exc))
        results.append(row)
    return {"documents":results,"technical_review_completed":False}, any(x.get("status") in ("有阻断","受阻") for x in results)


def query_page(a,opened,request):
    opts={k:request[k] for k in request if k in _DEFAULTS}
    other={k:request[k] for k in request if k not in _DEFAULTS}
    if set(other)-{"count","limit","max_bytes","cursor","export","columns"}:
        raise ValueError("不支持的选项 "+str(set(other)-{"count","limit","max_bytes","cursor","export","columns"}))
    header,items=search(opened,opts)
    if opts.get("kind")=="ocr":
        opts=dict(opts,proofs=stamp(opened[1]["ocr"]))
    if opts.get("kind")=="dimension" and opened[1].get("geometry_probe"):
        opts=dict(opts,probe=opened[1]["geometry_probe"]["created"])
    return paginate(a.work,header,items,opts,**other)


def recheck(root, opened, a):
    record,data,db,meta=opened
    if a.evidence:
        key=a.evidence
        info=receipt(root,record,key,current=False)
        item=dict(identity(record),evidence=key,receipt=info,readbacks=[])
        for path in child(root,"notes",key[:16]).glob("*.json"):
            check=load(path)
            if stamp(check)[:24]!=path.stem:
                raise ValueError("图证复读记录已改动")
            if check["evidence"]==key and check["image"]==info["sha256"] and check["version"]==record["digest"]:
                item["readbacks"].append(check)
        if a.note or a.read_by:
            if not (a.note and a.note.strip() and a.read_by and a.read_by.strip()):
                raise ValueError("实际回图后同时登记 --read-by 和 --note")
            review=dict(evidence=key,version=record["digest"],image=info["sha256"],read_by=a.read_by,
                        observed=a.note,status=a.status,at=now())
            put(child(root,"notes",key[:16],stamp(review)[:24]+".json"),encode(review))
            item["readbacks"].append(review)
        return item
    if a.note or a.read_by:
        raise ValueError("先指定 --evidence")
    if a.views:
        records=[]
        for path in child(root,"jobs").glob("*.result.json"):
            prev=load(path)
            if prev["doc"]!=record["digest"][:24]:
                continue
            for row in prev["items"]:
                status="待复读"
                if row.get("evidence"):
                    try:
                        proof=receipt(root,record,row["evidence"],current=False)
                        checks=[]
                        for file in child(root,"notes",row["evidence"][:16]).glob("*.json"):
                            item=load(file)
                            if stamp(item)[:24]==file.stem and item["evidence"]==row["evidence"] and item["image"]==proof["sha256"]:
                                checks.append((item["at"],item["status"]))
                        if checks:
                            status=sorted(checks)[-1][1]
                        if proof.get("ocr_error"):
                            status="OCR 受阻"
                    except Exception as error:
                        status=f"须重取 · {error}"
                else:
                    status="未取到"
                records.append(dict(id=prev["job"]+"/"+row["name"],job=prev["job"],name=row["name"],
                                    status=status,evidence=row.get("evidence")))
        return paginate(root,identity(record),records,{"mode":"views","stamp":stamp(records)},**paging(a))
    info,items=search(opened,dict(kind="gap"))
    if record["kind"]=="pdf":
        info["visual_check"]=pdf_revisits(root,record,data)
    info.update(summary=record["counts"],usage="记录行可重叠。仅列可检出的缺口，不能证明图纸已看清")
    return paginate(root,info,items,{"kind":"gap"},**paging(a))


def paging(a):
    return dict(limit=a.limit,max_bytes=a.max_bytes,cursor=a.cursor,export=a.export,
                columns=getattr(a,"columns",None),count=a.count)


def make_job(a,record):
    if a.job:
        if a.area or a.id or a.page or a.box or a.ocr or a.hide_shx or a.turn or a.margin is not None:
            raise ValueError("窗口位置、OCR、红框等请在 --job 内指定")
        job=load(a.job)
    else:
        spec=dict(name=a.name,boxes=a.box or [],ocr=a.ocr,hide_shx=a.hide_shx,dpi=a.dpi,turn=a.turn)
        for key in ("area","page","id","margin"):
            if getattr(a,key) is not None:
                spec[key]=getattr(a,key)
        job={"sha256":record["sha256"],"windows":[spec]}
    if not isinstance(job,dict):
        raise ValueError("取景请求应是 JSON 对象")
    for key,value in [("method",a.method),("display_revision",a.display),("layout",a.layout)]:
        if value is not None:
            if key in job and job[key]!=value:
                raise ValueError("取景参数与请求文件冲突 "+key)
            job[key]=value
    return job


def execute(a):
    root=a.work
    if a.command=="batch":
        from view_queue import run
        return run(root,load(a.job),refresh=a.refresh)
    if a.command=="scan":
        return scan(a)
    if a.command=="recheck" and not a.doc and not a.retry and not a.evidence and not a.views:
        if a.note or a.read_by:
            raise ValueError("须指定对应图证")
        entries=catalog(root)
        if not entries:
            raise ValueError("该工作目录没有图纸，请先 scan")
        bad=any(row["status"] in ("受阻","有阻断") for row in entries)
        return {"documents":entries,"technical_review_completed":False},bad
    with open_doc(root,a.doc) as opened:
        record,data,db,meta=opened
        check_environment(record,meta)
        if a.command=="survey":
            from spatial import survey
            return survey(root,opened,load(a.job)),False
        if a.command=="expand" and a.probe_dimensions:
            if a.id or a.pane or a.raw or a.related or a.instances:
                raise ValueError("补读整张图天正尺寸时只用 --probe-dimensions")
            from reader_native import measure_dimensions
            return measure_dimensions(root,opened,a.refresh),False
        if (a.command in ("find","expand") and record["kind"]=="dwg"
                and (a.command=="expand" or a.kind=="dimension" or a.batch)):
            from reader_native import load_geometry
            data["geometry_probe"]=load_geometry(root,record)
        if record["kind"]=="pdf" and ((a.command=="find" and (a.kind=="ocr" or a.batch))
                or (a.command=="expand" and any(z.startswith("R:") for z in a.id or []))):
            from reader_capture import ocr_rows
            data["ocr"],data["ocr_blocked"]=ocr_rows(root,record)
        if a.command=="find":
            if a.batch:
                if any(getattr(a,k)!=v for k,v in _DEFAULTS.items()):
                    raise ValueError("批查请在请求文件内指定查询条件")
                queries=load(a.batch)
                if not isinstance(queries,list) or not 1<=len(queries)<=100:
                    raise ValueError("批查须有 1 至 100 行请求")
                result=[]
                for i,request in enumerate(queries):
                    if not isinstance(request,dict):
                        raise ValueError("批查每项必须为查询对象")
                    result.append(query_page(a,opened,{**paging(a),**request}))
                return dict(identity(record),queries=result),False
            request={k:getattr(a,k) for k in _DEFAULTS}
            return query_page(a,opened,dict(request,**paging(a))),False
        if a.command=="expand":
            if a.instances:
                if a.id or a.related or a.raw or a.pane:
                    raise ValueError("楼层核对只需 --instances")
                spec=load(a.instances)
                info,items=instances(opened,spec)
                return paginate(root,info,items,dict(instances=stamp(spec)),**paging(a)),False
            if a.pane:
                if a.id or a.raw or a.related:
                    raise ValueError("分格比对仅用 --pane 文件")
                from reader_panes import verify
                details=verify(opened,load(a.pane))
                return dict(identity(record),pane=details),False
            head,items=expand(opened,a.id,raw=a.raw,related=a.related)
            return paginate(root,head,items,dict(ids=a.id,raw=a.raw,related=a.related),**paging(a)),False
        if a.command=="capture" or a.retry:
            job=make_job(a,record) if a.command=="capture" else None
            head,items=capture(root,opened,job,refresh=a.refresh,retry=getattr(a,"retry",None))
            return dict(head,items=items),bool(head["pending"])
        return recheck(root,opened,a),False


def parser():
    p=argparse.ArgumentParser(description="建筑识图 · 只读原件，技术判断另行核定",allow_abbrev=False)
    sub=p.add_subparsers(dest="command",required=True)
    defs={}
    for name,help_text in [("scan","清点图纸及版本"),("find","按图位和条件查找"),("expand","按 id 展开原始属性、关联图位或窗格"),
                           ("survey","整图及局部空间实体清点"),("batch","自动按文件及布局合并取景"),("capture","局部取图或批量补图"),("recheck","复查缺口、图证及重试")]:
        q=defs[name]=sub.add_parser(name,help=help_text,allow_abbrev=False)
        q.add_argument("--work",type=Path,required=True,help="项目内独立的读图过程目录")
        q.add_argument("--max-bytes",type=int,default=8192)
        if name!="scan":
            q.add_argument("--doc",help="scan 返回的 doc，单文件版本可省略")
        if name in ("find","expand","recheck"):
            q.add_argument("--limit",type=int,default=20)
            q.add_argument("--cursor")
            q.add_argument("--count",action="store_true")
            q.add_argument("--export",action="store_true",help="另存完整匹配结果，控制台仍分页")
            q.add_argument("--columns",help="仅返回指定列，英文逗号分隔，保留 id")
        if name in ("scan","capture","batch","expand","recheck"):
            q.add_argument("--refresh",action="store_true")
    q=defs["scan"]
    q.add_argument("sources",type=Path,nargs="+")
    q.add_argument("--recursive",action="store_true")
    q.add_argument("--index",type=Path,help="复用同版下已校验的 v3 CAD 缓存，不启动 CAD")
    q.add_argument("--sheets",type=Path,help="经核定的同版图幅 JSON")
    q.add_argument("--host",default="auto",choices=["auto","core","t20","desktop"])
    q=defs["find"]
    q.add_argument("--kind",choices=TYPES,default="text")
    for opt in ("text","label","sheet","type","layer","layout","handle"):
        q.add_argument("--"+opt)
    q.add_argument("--page",type=int)
    q.add_argument("--area",nargs=4,type=float)
    q.add_argument("--scope",choices=["model","paper","all"])
    q.add_argument("--unlocated",action="store_true")
    q.add_argument("--issues",action="store_true")
    q.add_argument("--batch",type=Path)
    q=defs["expand"]
    q.add_argument("--id",nargs="+")
    q.add_argument("--raw",action="store_true")
    q.add_argument("--related",action="store_true")
    q.add_argument("--pane",type=Path)
    q.add_argument("--instances",type=Path)
    q.add_argument("--probe-dimensions",action="store_true",help="在专用原图副本内补读天正线性尺寸的夹点几何，须回图核读标注")
    defs["survey"].add_argument("--job",type=Path,required=True)
    defs["batch"].add_argument("--job",type=Path,required=True)
    q=defs["capture"]
    q.add_argument("--id")
    q.add_argument("--page",type=int)
    q.add_argument("--area",type=float,nargs=4)
    q.add_argument("--margin",type=float)
    q.add_argument("--layout")
    q.add_argument("--name",default="view")
    q.add_argument("--dpi",type=int,default=160)
    q.add_argument("--display")
    q.add_argument("--turn",type=int,choices=(0,90,180,270),default=0,help="按原图坐标裁取后，顺时针旋转输出图与红框")
    q.add_argument("--box",type=float,nargs=4,action="append")
    q.add_argument("--method",choices=("screen","plot","native","pdf"))
    q.add_argument("--job",type=Path)
    q.add_argument("--ocr",action="store_true")
    q.add_argument("--hide-shx",action="store_true")
    q=defs["recheck"]
    act=q.add_mutually_exclusive_group()
    act.add_argument("--views",action="store_true")
    act.add_argument("--evidence")
    act.add_argument("--retry")
    q.add_argument("--read-by")
    q.add_argument("--note")
    q.add_argument("--status",choices=["read","unclear"],default="read")
    return p


def main(argv=None):
    a=parser().parse_args(argv)
    a.work=a.work.resolve()
    import os
    os.environ['BUILDING_READER_TRACE']=str(a.work)
    start=time.perf_counter()
    try:
        if not 1536<=a.max_bytes<=262144:
            raise ValueError("字节上限为 1536～262144")
        from proxy_choice import drawing_profile
        from contextlib import nullcontext
        args=list(sys.argv[2:] if argv is None else argv[1:])
        if a.command=='scan':
            dwg=any(x.suffix.lower()=='.dwg' or (x.is_dir() and any(z.suffix.lower()=='.dwg' for z in (x.rglob('*') if a.recursive else x.iterdir()))) for x in a.sources)
        else:
            rec=(a.work/'records'/(a.doc+'.json')) if getattr(a,'doc',None) else None
            if rec is not None and (rec.parent!=a.work/'records' or not rec.is_file()):raise ValueError('请用本次的 doc 编号')
            inputs=[rec] if rec else list((a.work/'records').glob('*.json'))
            dwg=any(load(x).get('kind')=='dwg' for x in inputs)
        if a.command=="batch":
            selection={v['doc'] for v in load(a.job)}
            dwg=any(load(x).get('kind')=='dwg' and x.stem in selection for x in inputs)
        guard=drawing_profile(a.work,"capture" if a.command=="batch" else a.command,args) if dwg and not (a.command=="scan" and a.index) else nullcontext()
        with guard:
            result,failed=execute(a)
        reply=dict(ok=not failed,result=result)
        materialized=len(encode(reply))
        if materialized+1>a.max_bytes:
            brief={k:result[k] for k in ("doc","job","requested","images","reused","technical_review_completed") if k in result}
            if "documents" in result:
                brief["documents_count"]=len(result["documents"])
            if "pending" in result:
                brief["pending_count"]=len(result["pending"])
            reply=dict(ok=not failed,details_in_file=write_export(a.work,result),
                       reason="超过本次返回体积，完整结果留在本地，请按图位读取",**brief)
        raw=encode(reply)
        event=dict(at=now(),version=VERSION,operation=a.command,doc=result.get("doc"),
                   seconds=round(time.perf_counter()-start,4),prepared_bytes=materialized,
                   stdout_bytes=len(raw)+1,returned=result.get("returned"),total=result.get("total"),
                   images=result.get("images"),reused=result.get("reused"),unmarked_reuses=result.get("unmarked_reuses"),ok=not failed,
                   exported_bytes=(result.get("export") or reply.get("details_in_file") or {}).get("bytes",0))
        put(child(a.work,"usage",uuid.uuid4().hex+".json"),encode(event))
    except Exception as exc:
        raw=encode(dict(ok=False,error=type(exc).__name__,message=str(exc)[:400],technical_review_completed=False))
        failed=True
        if a.work.is_dir() and (a.work/"records").is_dir():
            try:
                put(child(a.work,"usage",uuid.uuid4().hex+".json"),encode(dict(at=now(),
                    version=VERSION,operation=a.command,ok=False,error=type(exc).__name__,
                    seconds=round(time.perf_counter()-start,4),stdout_bytes=len(raw)+1)))
            except (OSError, ValueError):
                pass
    sys.stdout.buffer.write(raw+b"\n")
    return 2 if failed else 0


if __name__=="__main__":
    raise SystemExit(main())
