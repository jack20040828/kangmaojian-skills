"""Recoverable native drawing views, PDF regions and evidence receipts."""
from __future__ import annotations

from contextlib import contextmanager
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from reader_core import (cad, child, stamp, put, encode, load, now, validate_files, same_file,
                         identity, HERE, box4, window, contained)
from reader_query import resolve
from reader_scan import _environment
import t20_host
import reader_native
import view_cache


def _location(opened, request):
    record, data, _, _ = opened
    pdf = record["kind"]=="pdf"
    permitted={"id","name","area","layout","page","boxes","margin","dpi","hide_shx","ocr","turn","min_pixels"}
    if not isinstance(request,dict) or set(request)-permitted:
        raise ValueError("取景窗口包含未知字段")
    key=request.get("id")
    item=resolve(opened,key) if key else {}
    area=request.get("area")
    original=item.get("bounds")
    if key and (not box4(original) or item.get("space")=="block"):
        raise ValueError("没有可直接使用的实例坐标，须先确定父块及实际位置")
    if area is not None and key and not contained(original,window(area)):
        raise ValueError("指定窗口不包含对应图元")
    if pdf:
        if "layout" in request:
            raise ValueError("PDF 不使用 CAD 布局")
        page=request.get("page",item.get("page"))
        if type(page) is not int or not 1<=page<=len(data["pages"]) or (key and page!=item["page"]):
            raise ValueError("PDF 物理页或图位不匹配")
        frame=data["pages"][page-1]["rect"]
        area=area if area is not None else (original or frame)
        layout=None
    else:
        if request.get("page") is not None or request.get("ocr") or request.get("hide_shx"):
            raise ValueError("CAD 使用布局。--ocr、--hide-shx 仅限 PDF")
        page=None
        models=[v["name"] for v in data["inventory"]["layouts"] if v["model"]]
        layout=request.get("layout") or item.get("layout") or (models[0] if models else None)
        if not layout or not any(x["name"]==layout for x in data["inventory"]["layouts"]):
            raise ValueError("请指定当前图纸的实际布局名称")
        if key and item.get("layout")!=layout:
            raise ValueError("图元及指定布局不一致")
        area=area if area is not None else original
    rect=window(area)
    margin=request.get("margin",.25 if key and "area" not in request else 0)
    if type(margin) not in (int,float) or not math.isfinite(margin) or not 0<=margin<=10:
        raise ValueError("扩图比例应在 0 至 10")
    if margin:
        x,y,w,h=rect
        pad=max(w-x,h-y)*margin
        rect=window([x-pad,y-pad,w+pad,h+pad])
    if pdf:
        if not contained(window(area),frame):
            raise ValueError("窗口超过显示后的 PDF 页面")
        rect=window([max(rect[0],frame[0]),max(rect[1],frame[1]),min(rect[2],frame[2]),min(rect[3],frame[3])])
    boxes=request.get("boxes",[])
    if not isinstance(boxes,list) or any(not contained(window(box),rect) for box in boxes):
        raise ValueError("红框须完全位于取景窗口内")
    turn=request.get("turn",0)
    if type(turn) is not int or turn not in (0,90,180,270):
        raise ValueError("转正角度仅支持顺时针 0、90、180、270")
    dpi=request.get("dpi",160)
    if type(dpi) is not int or not 24<=dpi<=600:
        raise ValueError("DPI 应为 24 至 600 整数")
    for opt in ("ocr","hide_shx"):
        if type(request.get(opt,False)) is not bool:
            raise ValueError("OCR 与 SHX 选项须为布尔值")
    least=request.get("min_pixels")
    if least is not None and (pdf or not isinstance(least,list) or len(least)!=2 or
            any(type(v)!=int or v<1 for v in least)):
        raise ValueError("min_pixels 仅用于 DWG 原生图，须指定两个正整数")
    return dict(id=key, page=page, layout=layout, area=rect, boxes=boxes, dpi=dpi, turn=turn,
                **({"min_pixels":least} if least else {}),
                ocr=request.get("ocr",False),hide_shx=request.get("hide_shx",False))


def _png(raw, boxes=None, area=None, dpi=None):
    from PIL import Image, ImageDraw
    with Image.open(io.BytesIO(raw)) as im:
        if im.format!="PNG":
            raise ValueError("图证不是 PNG 格式")
        im.load()
        if all(x==y for x,y in im.convert("RGB").getextrema()):
            raise ValueError("画面空白，请核范围、字体或显示状态，不能推断缺项")
        if boxes:
            pen=ImageDraw.Draw(im)
            offset=(math.floor(area[0]*dpi/72),math.floor(area[1]*dpi/72))
            for rect in boxes:
                a=[min(im.size[j%2]-1,max(0,round(v*dpi/72-offset[j%2]))) for j,v in enumerate(rect)]
                window(a)
                pen.rectangle(a,outline=(255,0,0),width=max(2,round(min(im.size)/250)))
            target=io.BytesIO()
            im.save(target,format="PNG")
            raw=target.getvalue()
        return raw, list(im.size)


def _turn(raw,angle):
    from PIL import Image
    if not angle:
        return raw
    with Image.open(io.BytesIO(raw)) as source:
        target=source.transpose({90:Image.Transpose.ROTATE_270,180:Image.Transpose.ROTATE_180,
                                 270:Image.Transpose.ROTATE_90}[angle])
        stream=io.BytesIO()
        target.save(stream,format="PNG")
        return stream.getvalue()


def undo_turn(rect,width,height,angle):
    x,y,right,bottom=rect
    if angle==90:
        return [y,height-right,bottom,height-x]
    if angle==180:
        return [width-right,height-bottom,width-x,height-y]
    if angle==270:
        return [width-bottom,x,width-y,right]
    return rect


def _ocr(raw, spec):
    """Use Windows' offline language, not an external OCR endpoint."""
    if os.name!="nt":
        raise ValueError("仅支持本机 Windows OCR，原页仍可取证")
    path=HERE/"ReaderOcr.exe"
    with tempfile.TemporaryDirectory() as temp:
        file=Path(temp)/"view.png"
        file.write_bytes(_turn(raw,spec["turn"]))
        r=subprocess.run([str(path),str(file.resolve())],capture_output=True,timeout=90,
                         creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode:
            raise ValueError("本机 OCR 不可用，缩小区域或直接查图 · "+r.stderr.decode("utf-8","replace")[:350])
        answer=json.loads(r.stdout.decode("utf-8-sig"))
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as src:
        width,height=src.size
    scale=spec["dpi"]/72
    start=[math.floor(x*scale) for x in spec["area"][:2]]
    for line in answer["lines"]:
        for word in line["words"]:
            clip=undo_turn(word["pixels"],width,height,spec["turn"])
            word["display_pt"]=[(v+start[i%2])/scale for i,v in enumerate(clip)]
    answer["usage"]="OCR 仅作查找线索，须回原图验证"
    return answer


def _pdf_picture(copy, spec):
    import reader_pdf
    raw=reader_pdf.render(copy,spec["page"],spec["area"],spec["dpi"],hide_shx=spec["hide_shx"])
    extra={}
    if spec["ocr"]:
        try:
            extra["ocr"]=_ocr(raw,spec)
        except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired) as exc:
            extra["ocr_error"]=str(exc)
    image,size=_png(raw,spec["boxes"],spec["area"],spec["dpi"])
    return image, size, extra


def _retry_com(fn):
    for attempt in range(10):
        try:
            return fn()
        except Exception as error:
            if getattr(error,"hresult",None) not in (-2147418111,-2147417846) or attempt==9:
                raise
            time.sleep(.15)


class ActiveView:
    """Late-bound automation only for operations on the checked document."""
    def __init__(self, dispatch):
        self.dispatch=dispatch

    def __getattr__(self, name):
        if name in ("ZoomWindow","ZoomCenter","GetVariable"):
            return lambda *args: _retry_com(lambda:self.dispatch.invoke(name,1,*args))
        value=_retry_com(lambda:getattr(self.dispatch,name))
        return ActiveView(value) if isinstance(value,cad.DesktopDispatch) else value


@contextmanager
def screen_reader(copy, meta, layout):
    """Operate only on our foreground read-only copy. Never close a user session."""
    import ctypes
    import win32gui
    from cad_capture_batch import xyz,preflight,position
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    app=ActiveView(_retry_com(cad.active_app))
    if meta["custom_entities"] and not any(x in win32gui.GetWindowText(app.HWND) for x in ("T20","天正")):
        raise ValueError("请在匹配天正宿主中打开工作副本")
    doc=app.ActiveDocument
    preflight(doc,copy,layout)
    center,height=tuple(doc.GetVariable("VIEWCTR")),float(doc.GetVariable("VIEWSIZE"))
    try:
        def grab(spec):
            preflight(doc,copy,layout)
            with tempfile.TemporaryDirectory() as tmp:
                png=Path(tmp)/"actual.png"
                position(doc,copy,layout,spec,png)
                return png.read_bytes()
        yield grab
    finally:
        if (app.ActiveDocument.HWND==doc.HWND and Path(doc.FullName).resolve()==copy
                and doc.ActiveLayout.Name==layout and doc.ReadOnly):
            app.ZoomCenter(xyz(*center[:2]),height)


def _cad_raws(record,data,meta,copy,pending,method):
    """All desktop calls are serialized. A failed batch never inherits another viewport."""
    layouts={item["name"]:item["model"] for item in meta["layouts"]}
    if method=="screen":
        with cad.cad_lock():
            for layout in dict.fromkeys(spec["layout"] for _,spec in pending):
                with screen_reader(copy,meta,layout) as grab:
                    for name,spec in pending:
                        if spec["layout"]==layout:
                            yield name,grab(spec)
        return
    if any(not layouts[s["layout"]] or s["boxes"] for _,s in pending):
        raise ValueError("原生打印预览仅限模型且不带红框。布局或正式出证请用 --method screen")
    if meta["proxy_counts"].get("graphical") or meta["object_read_failures"]:
        raise ValueError("当前宿主仍有代理或读取错误，请先用匹配宿主读图，再取原生视图")
    if meta["host"]=="desktop" and meta["custom_entities"]:
        styles=t20_host.rendering_styles(meta,record["cache"])
        # Avoid launching a desktop per crop.
        for index in range(0,len(pending),16):
            part=pending[index:index+16]
            with cad.cad_lock():
                stage=t20_host.run_profile(copy,[s["area"] for _,s in part],
                    timeout=max(480,len(part)*30),styles=styles,fonts_from=Path(record["source"]))
                try:
                    for i,(name,spec) in enumerate(part):
                        yield name,(stage/f"view{i}.png").read_bytes()
                finally:
                    t20_host.private_cleanup(stage)
    else:
        for name,spec in pending:
            stage,result=cad.writer_job(copy,"core",{"operation":"preview","window":spec["area"]})
            try:
                yield name,Path(result["output"]).read_bytes()
            finally:
                if stage.name.startswith("WBLocalCAD_") and stage.resolve().parent==Path(tempfile.gettempdir()).resolve():
                    import shutil
                    shutil.rmtree(stage,ignore_errors=True)


def _checked_id(key):
    if not isinstance(key,str) or not re.fullmatch(r"[a-f0-9]{32}",key):
        raise ValueError("需要32 位取图任务号或图证号")
    return key


def _render_identity(record):
    if record["kind"]=="pdf":
        import reader_pdf
        return dict(renderer=cad.sha(HERE/"reader_capture.py"),reader=cad.sha(HERE/"reader_pdf.py"),
                    pdf=reader_pdf.fitz.VersionBind,ocr=cad.sha(HERE/"ReaderOcr.exe") if (HERE/"ReaderOcr.exe").exists() else None)
    return {f.name:cad.sha(f) for f in (HERE/"reader_capture.py", HERE/"view_cache.py", HERE/"proxy_choice.py", HERE/"cad_capture_batch.py",
        HERE/"save_cad_view.py",cad.ROOT/"LocalCadWriter.dll",cad.ROOT/"ReaderView.dll",HERE/"reader_native.py",cad.ROOT/"t20_host.py",cad.ROOT/"cad_local.py")}


def receipt(root, record, key, *, current=True):
    path=child(root,"evidence",_checked_id(key)+".json")
    data=load(path)
    checksum=data.pop("checksum")
    if (stamp(data)!=checksum or stamp(data["identity"])[:32]!=key or
            data["identity"]["version"]!=record["digest"] or
            (current and data["identity"]["renderer"]!=_render_identity(record))):
        raise ValueError("图证回执、程序或版本已变，须补读")
    png=path.with_suffix(".png")
    same_file(png,data["sha256"],"图证像素文件缺失或已被改动")
    if data["identity"]["method"]=="native":
        view_cache.base_bytes(root,data["base"])
    return data


def frame_warnings(opened,spec):
    """A box that cuts a text extent needs viewing. Never auto-label a component as wrong."""
    rec,data,db,meta=opened
    if not spec["boxes"]:
        return []
    if db is None:
        hits=[(it["id"],it["bounds"]) for it in data["pages"][spec["page"]-1]["entries"]]
    else:
        x,y,r,t=spec["area"]
        hits=[("T:"+z[0],z[1:5]) for z in db.execute(
              "SELECT id,x0,y0,x1,y1,scope FROM texts WHERE x1>=? AND y1>=? AND x0<=? AND y0<=?",
              (x,y,r,t)) if cad.layout_name(z["scope"],meta)==spec["layout"]]
    risks=[]
    for ident,rect in hits:
        if not box4(rect):
            continue
        for x,y,w,h in spec["boxes"]:
            cut_x=(rect[0] < x < rect[2] or rect[0] < w < rect[2]) and rect[1]<h and rect[3]>y
            cut_y=(rect[1] < y < rect[3] or rect[1] < h < rect[3]) and rect[0]<w and rect[2]>x
            if cut_x or cut_y:
                risks.append(ident)
                break
    return risks


def _brief(root, key, name, info, reuse):
    row=dict(name=name, status="待回图核对", evidence=key, reused=reuse, size=info["size"],
             png=str(child(root,"evidence",key+".png")))
    if info.get("base"):
        row.update(base_id=info["base"]["id"],from_base=info.get("from_base",False))
    if info.get("diagnostic_only"):
        row.update(diagnostic_only=True,status="天正局部预览，仍有代理，须逐处回图")
    if info.get("text_crossings"):
        row.update(text_crossings=info["text_crossings"][:8],
                   crossing_count=len(info["text_crossings"]),status="红框可能穿过文字，须检查并调整")
    if "ocr" in info:
        row["ocr_lines"]=len(info["ocr"]["lines"])
        row["ocr_file"]=str(child(root,"evidence",key+".json"))
    if info.get("ocr_error"):
        row.update(ocr_error=info["ocr_error"],status="原图已取得，OCR 受阻")
    if info.get("text_visibility"):
        row["text_visibility"]=info["text_visibility"]
        if row["text_visibility"]["blank"]:
            row.update(status="文字位置疑似空白，须放大复核图层、字体及天正显示")
    return row


def _publish(root,record,identity,name,pixels,size,extra):
    validate_files(root,record)
    if record.get("partial_native"):
        extra=dict(extra,diagnostic_only=True,remaining_proxy_layers=record["proxy_layers"])
    if identity["spec"]["turn"]:
        pixels,size=_png(_turn(pixels,identity["spec"]["turn"]))
    key=stamp(identity)[:32]
    target=child(root,"evidence",key+".png")
    put(target,pixels,replace=True)
    note=dict(identity=identity,sha256=cad.sha(target),size=size,created=now(),verified=False,
              text_crossings=identity["text_crossings"],
              source_sha256=record["sha256"],usage="回原图核对，未作技术判定",**extra)
    put(target.with_suffix(".json"), encode(dict(note,checksum=stamp(note))),replace=True)
    return _brief(root,key,name,note,False)


def check_environment(record,meta):
    if record["kind"]=="dwg" and _environment(Path(record["source"]),meta)!=record["environment"]:
        raise ValueError("同目录字体已变化，请重新清点并核对显示")


def read_job(root, record, job_id):
    req=load(child(root,"jobs",_checked_id(job_id)+".json"))
    if stamp(req)[:32]!=job_id or req["doc"]!=record["digest"]:
        raise ValueError("取景请求已改变或来自不同读图版本")
    return req


def ocr_rows(root,record):
    """Keep optional OCR distinct from the PDF text layer."""
    rows=[]
    blocked=[]
    renderer=_render_identity(record)
    for path in sorted(child(root,"evidence").glob("*.json")):
        try:
            meta=load(path)
            if meta["identity"]["version"]!=record["digest"] or not meta["identity"]["spec"].get("ocr"):
                continue
            note=receipt(root,record,path.stem,current=False)
            if note["identity"]["renderer"]!=renderer:
                blocked.append(dict(proof=path.stem,archived=True,reason="不同版本的渲染，保留历史记录，不参与本次 OCR"))
                continue
            spec=note["identity"]["spec"]
            if note.get("ocr_error"):
                blocked.append({"proof":path.stem,"reason":note["ocr_error"]})
                continue
            for i,line in enumerate(note["ocr"]["lines"]):
                bounds=[w["display_pt"] for w in line["words"] if box4(w.get("display_pt"))]
                if not bounds:
                    area=None
                else:
                    area=[max(spec["area"][0],min(a[0]for a in bounds)),max(spec["area"][1],min(a[1]for a in bounds)),
                          min(spec["area"][2],max(a[2]for a in bounds)),min(spec["area"][3],max(a[3]for a in bounds))]
                    if not box4(area):
                        area=None
                rows.append(dict(id=f"R:{path.stem}:{i}",text=line["text"],page=spec["page"],bounds=area,
                                 kind="ocr_only",evidence=path.stem,words=line["words"]))
        except (OSError,ValueError,TypeError,KeyError) as error:
            blocked.append({"proof":path.stem,"reason":str(error)})
    return rows,blocked


def capture(root,opened,job,*,refresh=False, retry=None):
    record,data,db,meta=opened
    pdf=record["kind"]=="pdf"
    if retry:
        job=read_job(root,record,retry)["job"]
    if not isinstance(job,dict) or job.get("sha256")!=record["sha256"]:
        raise ValueError("取景请求须匹配本版原图 SHA-256")
    if set(job)-{"sha256","windows","display_revision","method","layout"}:
        raise ValueError("取景任务含未知选项")
    windows=job.get("windows")
    if not isinstance(windows,list) or not windows or any(not isinstance(r,dict) for r in windows):
        raise ValueError("请提供一个或多个取景窗口")
    names=[r.get("name") for r in windows]
    if not all(isinstance(k,str) and 0<len(k.strip())<=120 for k in names) or len(set(names))!=len(names):
        raise ValueError("窗口须使用不同的简短名称")
    method=job.get("method","pdf" if pdf else (
        "native" if meta["host"]=="desktop" or any(w.get("boxes") for w in windows) else "plot"))
    if method not in (("pdf",) if pdf else ("plot","screen","native")):
        raise ValueError("PDF 用 pdf，DWG 用 native、plot 或 screen")
    if record.get("partial_native") and method!="native":
        raise ValueError("天正仍有代理，限用 --method native 作局部显示诊断")
    display=job.get("display_revision","")
    if not isinstance(display,str) or (method=="screen" and not display.strip()):
        raise ValueError("屏幕图证须指定 --display，记录本次图层、外参、字体和视口状态")
    copy=child(root,record["copy"])
    check_environment(record,meta)
    if pdf and any(str(w.get("id","")).startswith("R:") for w in windows):
        data["ocr"],_=ocr_rows(root,record)
    req=dict(doc=record["digest"],job=job)
    job_id=stamp(req)[:32]
    put(child(root,"jobs",job_id+".json"),encode(req))
    renderer=_render_identity(record)
    can_reuse=not record.get("environment",{}).get("external_references")
    if method=="native":
        display,can_reuse=view_cache.display_state(opened,display)
    selected,identities,answers,failed={},{},{},{}
    for name,r in zip(names,windows):
        try:
            if job.get("layout") and r.get("layout",job["layout"])!=job["layout"]:
                raise ValueError("任务布局与分项不符")
            spec=_location(opened,{**({"layout":job["layout"]} if job.get("layout") else {}),**r})
            identities[name]=dict(version=record["digest"],spec=spec,display=display,
                                  text_crossings=frame_warnings(opened,spec),
                                  method=method,renderer=renderer)
            key=stamp(identities[name])[:32]
            if not refresh and can_reuse and (pdf or display.strip() or retry):
                try:
                    info=receipt(root,record,key)
                    if not info.get("ocr_error"):
                        answers[name]=_brief(root,key,name,info,True)
                        continue
                except (KeyError,ValueError,TypeError,OSError):
                    pass
            selected[name]=spec
        except (ValueError,TypeError,KeyError) as error:
            failed[name]=str(error)
    if pdf:
        for name,spec in selected.items():
            try:
                answers[name]=_publish(root,record,identities[name],name,*_pdf_picture(copy,spec))
            except Exception as error:
                failed[name]=str(error)
    elif selected and method=="native":
        # Combine equal windows even when their final red boxes or orientation differ.
        groups={}
        def finish(name,spec,raw,info,link,from_base):
            pixels,view=reader_native.viewport_crop(raw,info,spec)
            check_raw=pixels
            if spec["boxes"]:
                check_raw,_=reader_native.viewport_crop(raw,info,{**spec,"boxes":[]})
            visible=reader_native.text_visibility(db,meta,spec,check_raw,view)
            pix,size=_png(pixels)
            if spec.get("min_pixels") and any(a<b for a,b in zip(size,spec["min_pixels"])):
                raise ValueError("原生取图像素仍不足，缩小范围或分块重取，不得放大代替")
            answers[name]=_publish(root,record,identities[name],name,pix,size,
                 dict(view=view,text_visibility=visible,base=link,from_base=from_base))
        for name,spec in selected.items():
            group=view_cache.basis_key(record,renderer,display,spec["layout"])
            if can_reuse and not refresh:
                cached=view_cache.find_base(root,group,spec)
                if cached:
                    try:
                        finish(name,spec,*cached,True)
                        continue
                    except (ValueError,KeyError,OSError,TypeError):
                        pass
            groups.setdefault(group,{}).setdefault(tuple(spec["area"]),[]).append((name,spec))
        for group,coords in groups.items():
            pending=list(coords.values())
            for i in range(0,len(pending),16):
                batch=pending[i:i+16]
                probe=(not record["restrictions"] and meta["host"]=="desktop" and meta["custom_entities"]
                       and not reader_native.geometry_path(root,record).exists())
                try:
                    _,views=reader_native.take(root,opened,[series[0][1] for series in batch],
                                               measure=bool(probe),raw_views=True)
                except Exception as exc:
                    for series in batch:
                        for name,_ in series:failed[name]=str(exc)
                    # A stuck host is not restarted while its window may still exist.
                    if isinstance(exc,(TimeoutError,RuntimeError)):
                        for series in pending[i+16:]:
                            for name,_ in series:failed[name]="宿主异常，待恢复后继续"
                        break
                    continue
                for series,result in zip(batch,views):
                    if isinstance(result,str):
                        for name,_ in series:failed[name]=result
                        continue
                    raw,info=result
                    try:link=view_cache.persist(root,group,info,raw,series[0][1]["area"])
                    except OSError as exc:
                        for name,_ in series:failed[name]=str(exc)
                        continue
                    for pos,(name,spec) in enumerate(series):
                        try:finish(name,spec,raw,info,link,bool(pos))
                        except Exception as exc:failed[name]=str(exc)
        if view_cache.display_state(opened,job.get("display_revision",""))[0]!=display:
            raise ValueError("取证期间运行环境变化，须重新校验")
    elif selected:
        try:
            for name,raw in _cad_raws(record,data,meta,copy,list(selected.items()),method):
                try:
                    pixels,size=_png(raw)
                    answers[name]=_publish(root,record,identities[name],name,pixels,size,{})
                except Exception as error:
                    failed[name]=str(error)
        except Exception as error:
            for name in selected:
                if name not in answers:
                    failed.setdefault(name,str(error))
    check_environment(record,meta)
    validate_files(root,record)
    rows=[answers.get(n) or dict(name=n,status="未取到",reason=failed.get(n,"未执行")) for n in names]
    unsuccessful=[v["name"] for v in rows if not v.get("evidence") or v.get("ocr_error")]
    result=dict(identity(record), job=job_id, method=method, work_copy=str(copy),
                requested=len(names),images=len(answers),reused=sum(r["reused"] for r in answers.values()),
                pending=unsuccessful, unverified=True,
                unmarked_reuses=sum(bool(i.get("from_base")) and not i["reused"] for i in answers.values()),
                purpose="打印预览辅助定位，不替代绘图区主图" if method=="plot" else "逐张检查定位、邻接、关键读数和清晰度")
    if record.get("partial_native"):
        result.update(diagnostic_only=True,purpose="天正局部显示诊断，代理和未读范围待核，禁止作为完审依据")
    put(child(root,"jobs",job_id+".result.json"),encode(dict(result,items=rows)),replace=True)
    return result,rows
