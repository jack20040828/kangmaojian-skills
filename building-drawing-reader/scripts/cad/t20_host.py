"""Read a copy in the installed Tianzheng host, including when COM cannot attach."""
import argparse
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

BRIDGE = Path(__file__).resolve().parent
sys.path.insert(0,str(BRIDGE.parent))
from review_env import cad_paths, read_state
_,TARCH,PROFILE=cad_paths()
sys.path.insert(0, str(BRIDGE))
import cad_local as cad

@contextmanager
def valid_temp():
    # Some launching shells export TMP as the input DWG. AutoCAD uses it for stdout.
    restore={}
    valid=Path(tempfile.gettempdir()).resolve()
    if not valid.is_dir():raise ValueError("没有有效的临时目录")
    for key in ("TEMP","TMP","TMPDIR"):
        original=os.environ.get(key)
        if original and not Path(original).is_dir():
            restore[key]=original
            os.environ[key]=str(valid)
    try:yield
    finally:os.environ.update(restore)


def validate(meta, *, allow_partial=False):
    if meta.get("host") != "desktop" or not any(
            n and kind.startswith("TDb") for kind,n in meta.get("custom_entities",{}).items()):
        raise ValueError("没有从桌面读到天正自定义实体，请核对宿主。")
    if meta.get("object_read_failures") or (not allow_partial and meta.get("proxy_counts", {}).get("graphical")):
        raise ValueError("天正对象仍有图形代理或读取失败，请定位缺口。")
    with closing(cad.readonly_index(Path(meta["cache"]))) as db:
        if not db.execute("SELECT 1 FROM entities WHERE is_entity=1 AND is_proxy=0 AND dxf GLOB 'TCH_*' LIMIT 1").fetchone():
            raise ValueError("未核实天正原生对象。")
    return meta


def rendering_styles(meta, cache):
    """Restore font hints recorded *before* any SHX substitution."""
    styles = meta.get("startup_font_styles") or json.loads(
        (Path(cache)/"native_summary.json").read_text(encoding="utf-8-sig")).get("fonts", [])
    applied = {n.lower() for n in meta.get("display_fonts", {})}
    result=[]
    for item in styles:
        missing=list(item.get("unresolved", []))
        for key in ("font","bigfont"):
            raw=item.get(key,"")
            if raw and Path(raw).with_suffix(".shx").name.lower() in applied and raw not in missing:
                missing.append(raw)
        result.append(dict(item,unresolved=missing))
    return result


def font_plan(source, styles):
    """Resolve local SHX by role. Never follow paths embedded in the drawing."""
    directory = cad.CORE.parent / "Fonts"
    plan = {}
    for style in styles:
        missing = {str(x).casefold() for x in style.get("unresolved", [])}
        for role, fallback in (("font","gbenor.shx"),("bigfont","gbcbig.shx")):
            ref = style.get(role,"")
            if not ref or ref.casefold() not in missing or not re.fullmatch(r"[\w@!+ .-]+",ref):
                continue
            name = Path(ref)
            if not ref.strip(" .") or name.suffix.lower() not in ("",".shx") or name.is_reserved():
                continue
            filename = name.with_suffix(".shx").name
            local = source.parent / filename
            installed = directory / filename
            if local.is_file() and local.resolve().parent == source.parent.resolve():
                selected = local
            elif installed.is_file():
                selected = installed
            else:
                selected = directory / fallback
            with selected.open("rb") as fp:
                header = fp.read(32).split(b"\r")[0].lower()
            if not header.startswith(b"autocad-") or (b" bigfont " in header) != (role=="bigfont"):
                raise ValueError(f"字体类型与主字体或大字体位置不符，请核对 {filename}")
            key = filename.casefold()
            if key in plan and plan[key]["role"] != role:
                raise ValueError(f"同名 SHX 同时指定为主字体和大字体，须核对 {filename}")
            label = "原图同目录字体" if selected == local else selected.name
            plan[key] = dict(filename=filename, source=selected, sha256=cad.sha(selected), role=role, label=label)
    return plan


def font_key(plan):
    return {k:[x["label"],x["role"],x["sha256"]] for k,x in plan.items()}


def prepare_fonts(stage, source, styles, *, plan=None):
    """Stage fonts beside only this session's private working file."""
    applied = {}
    if plan is None:
        plan = font_plan(source, styles)
    for item in plan.values():
        target = stage / item["filename"]
        if target.is_symlink() or target.resolve().parent != stage.resolve():
            raise ValueError("临时字体目录异常")
        if not target.exists():
            with item["source"].open("rb") as src, target.open("xb") as dest:
                shutil.copyfileobj(src,dest)
        if cad.sha(target) != item["sha256"]:
            raise ValueError("临时字体版本变化，请重新读图")
        applied[target.name]=item["label"]
    return applied


@valid_temp()
def run_profile(source, windows=(), timeout=480, styles=(), *, fonts_from=None, native=None, plain=False):
    """Separate CAD process. Only fixed reader commands and a private copy enter the script."""
    if cad.IDENTITY!=cad.cad_identity() or not cad.CORE.is_file():
        raise ValueError('请先重新检测本机 AutoCAD 2021–2024')
    profile=cad.IDENTITY['plain_profile'] if plain else PROFILE
    if plain and profile not in ('<<Unnamed Profile>>','<<未命名配置>>'):
        raise ValueError('未找到普通 AutoCAD 默认配置，请先在本机启动选定版本')
    if not plain and (not (TARCH/'sys24x64'/'tch_common.arx').is_file() or not read_state()[0].get('profile_key')):
        raise ValueError('未核实天正建筑 T20 V10 的安装和桌面配置。普通 CAD 可先查原生实体；涉及天正对象不得用空结果作结论。')
    stage = Path(tempfile.mkdtemp(prefix="WBFireCAD_"))
    root = stage.as_posix()
    if not root.isascii() or any(c in root for c in '"\n\r'):
        raise ValueError("天正启动脚本需要无引号的 ASCII 临时路径。")
    work = stage / "review.dwg"
    shutil.copyfile(source, work)
    plan=font_plan(fonts_from or source,styles)
    substitutions=prepare_fonts(stage,fonts_from or source,styles,plan=plan)
    digest = cad.sha(work)
    if digest != cad.sha(source):
        raise ValueError("工作副本版本与受审图不一致")
    marker = stage / "document.txt"
    commands = ['((lambda (f) (if f (progn (write-line (strcat (getvar "DWGPREFIX") (getvar "DWGNAME")) f) (write-line (getvar "ACADVER") f) (write-line (getvar "CPROFILE") f) (close f)))) (open "'+root+'/document.txt" "w"))']
    asset = cad.staged_asset("ReaderView.dll" if native is not None else ("LocalCadWriter.dll" if windows else "LocalCadReader.dll"))
    commands.append('(command "_.NETLOAD" "' + asset.as_posix() + '")')
    if native is not None:
        if windows:
            raise ValueError("原生视图与打印预览须分别取证")
        cad.save(stage/"views.json",dict(native, drawing=str(work)))
        commands.append("ARCH_READER_VIEW")
        markers=[stage/"views-result.json"]
    elif windows:
        markers = []
        for i, window in enumerate(windows):
            if not cad.finite_list(window, 4) or window[0]>=window[2] or window[1]>=window[3]:
                raise ValueError("无效的图证窗口")
            job, result = stage / f"job{i}.json", stage / f"result{i}.json"
            cad.save(job, dict(operation="preview", window=window, drawing=str(work),
                               result=str(result), output=str(stage / f"view{i}.png")))
            commands.extend(["WBLOCALJOB_V2", job.as_posix()])
            markers.append(result)
    else:
        commands.extend(["WBLOCALSCAN_V2", root])
        markers = [stage / "SCAN_COMPLETE.txt"]
    commands.extend(["FILEDIA","1","CMDDIA","1","_.QUIT", "_Y", ""])
    script = stage / "read.scr"
    script.write_text("\n".join(commands), encoding="ascii")
    exe = cad.CORE.with_name("acad.exe")
    arguments = subprocess.list2cmdline([str(work), "/nologo", "/p", profile, "/b", str(script)])
    from win32com.shell import shell, shellcon
    import win32event
    start_at=time.monotonic()
    env_path, env_tarch = os.environ.get("PATH",""), os.environ.get("TArchFolder")
    try:
        if plain:
            os.environ.pop("TArchFolder",None)
        else:
            os.environ["TArchFolder"] = str(TARCH)
            os.environ["PATH"] = str(TARCH / "sys24x64") + os.pathsep + env_path
        # 'open' applies ordinary Windows application launch and any OS consent.
        proc = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
                                    lpVerb="open", lpFile=str(exe), lpParameters=arguments,
                                    lpDirectory=str(cad.CORE.parent if plain else TARCH / "sys24x64"), nShow=0)["hProcess"]
    finally:
        os.environ["PATH"]=env_path
        if env_tarch is None: os.environ.pop("TArchFolder", None)
        else: os.environ["TArchFolder"]=env_tarch
    # Count actual desktop starts separately from client requests and cached windows.
    trace_root=os.environ.get("BUILDING_READER_TRACE")
    if trace_root:
        from reader_core import child,encode,put,now
        import uuid
        trace_path=child(Path(trace_root),"launches",uuid.uuid4().hex+".json")
        label="native" if native is not None else ("plot" if windows else "scan")
        trace=dict(at=now(),sha256=digest,profile=profile,kind=label,
                   windows=len(native["windows"]) if native else len(windows),completed=False)
        put(trace_path,encode(trace))
    cad.save(stage / "launch.json",dict(host="desktop",profile=profile,source_sha256=digest,
                                       script=str(script),private_shx=font_key(plan),display_fonts=substitutions,startup_font_styles=list(styles)))
    end = time.monotonic() + timeout
    try:
        while not all(p.is_file() for p in markers):
            if win32event.WaitForSingleObject(proc, 500)==win32event.WAIT_OBJECT_0 and not all(p.is_file() for p in markers):
                raise RuntimeError(f"CAD 已退出，未完成本次读取。工作副本 {stage}")
            if time.monotonic()>=end:
                raise TimeoutError(f"CAD 尚未返回结果，检查本次实例的提示窗口，保留过程 {stage}")
            time.sleep(.15)
    finally:
        try:
            if (all(p.is_file() for p in markers)
                    and win32event.WaitForSingleObject(proc,30000)!=win32event.WAIT_OBJECT_0):
                raise RuntimeError(f"读图已返回，专用副本尚未退出。请核实本次实例再继续。{stage}")
        finally:
            proc.Close()
    if trace_root:
        trace.update(exited=True,seconds=round(time.monotonic()-start_at,4))
        put(trace_path,encode(trace),replace=True)
    try:lines=marker.read_text(encoding="utf-8-sig").splitlines()
    except UnicodeDecodeError:lines=marker.read_text(encoding="mbcs").splitlines()
    if len(lines)<3 or Path(lines[0]).resolve()!=work.resolve() or not cad.matches_version(lines[1].strip()) or lines[2].strip()!=profile:
        raise ValueError("CAD 活动文档、版本或配置与本次副本不匹配。")
    if cad.sha(source)!=digest:
        raise ValueError("输入图版本变更，请重新读图。")
    for result in markers if (windows or native is not None) else ():
        if not json.loads(result.read_text(encoding="utf-8-sig")).get("ok"):
            raise ValueError("天正原生窗口出图失败 "+str(result))
    (stage/"cad.log").write_text("Verified drawing, version and profile. "+str(marker),encoding="utf-8")
    if trace_root:
        put(trace_path,encode(dict(trace,completed=True)),replace=True)
    return stage


def private_cleanup(stage):
    # A timed-out or unverified profile is never passed here.
    if stage.name.startswith("WBFireCAD_") and stage.resolve().parent==Path(tempfile.gettempdir()).resolve():
        shutil.rmtree(stage, ignore_errors=True)


@valid_temp()
def scan(source, cache_root, refresh=False, *, fonts_from=None, allow_partial=False, require_t20=True, core=None):
    source = source.resolve(strict=True)
    if source.suffix.lower() != ".dwg":
        raise ValueError("需要 DWG 工作副本")
    cache_root = cache_root.resolve()
    cache_root.mkdir(parents=True, exist_ok=True)
    fingerprint = cad.sha(source)
    dll = cad.sha(BRIDGE/"LocalCadReader.dll")
    def checked(m):
        if m.get("desktop_profile") != PROFILE or m.get("replayed_records"):
            raise ValueError("旧桌面索引未核验专用天正和配字，请重新读取")
        if m.get("private_shx") != font_key(font_plan(fonts_from or source, fonts)):
            raise ValueError("桌面配字已变化，请重新读取")
        return validate(m,allow_partial=allow_partial) if require_t20 else m

    if core is None:
        core = cad.read_drawing(source, "core", cache_root, refresh)
    if core["source_sha256"]!=fingerprint:
        raise ValueError("控制台预检副本与本版不符")
    fonts = json.loads((Path(core["cache"])/"native_summary.json").read_text(encoding="utf-8-sig")).get("fonts", [])
    if not refresh:
        cached, _ = cad.find_index(source, fingerprint, dll, "desktop", cache_root)
        if cached:
            try:
                return checked(cached)
            except ValueError:
                pass
    if not (TARCH/"sys24x64").is_dir() or not cad.CORE.with_name("acad.exe").is_file():
        raise RuntimeError("本机缺少 T20 天正或配套 AutoCAD。")
    with cad.cad_lock():
        stage = run_profile(source, styles=fonts, fonts_from=fonts_from)
        prefix = fingerprint[:20]+"_"+dll[:10]+"_desktop"
        meta = cad.publish_index(cache_root, prefix, source, fingerprint, "desktop", stage)
        private_cleanup(stage)
        return checked(meta)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("drawing",type=Path)
    p.add_argument("--cache-root",type=Path,required=True)
    p.add_argument("--refresh",action="store_true")
    a=p.parse_args()
    m=scan(a.drawing,a.cache_root,a.refresh)
    print(json.dumps({k:m.get(k) for k in ("cache","source_sha256","host","custom_entities","proxy_counts","limitations")},ensure_ascii=False))

if __name__=="__main__":
    main()
