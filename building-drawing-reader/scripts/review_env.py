"""共用配置。只保留本机位置和环境能力，工作图纸、项目答案及授权不进入配置。"""
from pathlib import Path
import contextlib, datetime, json, os, platform, re, subprocess, sys, tempfile, time

def config_home():
    if os.getenv('BUILDING_REVIEW_HOME'):return Path(os.environ['BUILDING_REVIEW_HOME']).expanduser().resolve()
    user_base=Path.home()/'AppData/Local'
    local=Path(os.environ.get('LOCALAPPDATA') or user_base)
    # Some packaged clients redirect LOCALAPPDATA to a different disposable folder per invocation.
    if any(part.lower().startswith('#!sandbox') for part in local.parts) or ('packages' in str(local).lower() and 'ac' in [p.lower() for p in local.parts]):
        local=user_base
    return (local/'BuildingReview').resolve()
HOME=config_home()
CONFIG=HOME/"settings.json"
SCRIPTS=Path(__file__).resolve().parent
IS_FIRE=(SCRIPTS/'fire.py').is_file()
CAD_YEARS={f'24.{i}':2021+i for i in range(4)}
DEFAULT_PROFILE='TArch20V10'
NOW=lambda:datetime.datetime.now().astimezone().isoformat(timespec='seconds')
def folder(s):
    name=os.path.expandvars(str(s).strip().strip(chr(34)).strip(chr(39))).strip()
    if not name or not Path(name).expanduser().is_absolute():
        raise ValueError('请提供非空的完整路径，含盘符和文件夹名称。')
    return Path(name).expanduser().resolve()
def read_state():
    try:
        d=json.loads(CONFIG.read_text("utf-8-sig"))
        if not isinstance(d,dict) or d.get("schema")!=1:raise ValueError('未知版本')
        for k in ('cad','t20','python','kb','profile_key','profile'):
            if k in d and not isinstance(d[k],str):raise ValueError(k)
        return d,None
    except FileNotFoundError:return {},None
    except (UnicodeError,ValueError):return {},'invalid'
    except OSError:return {},'inaccessible'

def save_state(updates):
    # 升级和多个客户端同时配置时仅合并本次已核字段。
    import msvcrt
    HOME.mkdir(exist_ok=True,parents=True)
    with (HOME/'settings.lock').open('a+b') as lock:
        if not lock.tell():lock.write(b'1');lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_LOCK,1)
        try:
            state,error=read_state()
            if error=='inaccessible':raise PermissionError("无法读取本机配置，未覆盖")
            if error=='invalid':
                copy=HOME/f'settings.broken-{time.time_ns()}.json'
                copy.write_bytes(CONFIG.read_bytes())
            state.update(updates)
            state.update(schema=1,updated=NOW())
            with tempfile.NamedTemporaryFile('w',encoding='utf8',delete=False,dir=HOME) as tmp:
                json.dump(state,tmp,ensure_ascii=False,indent=2)
            os.replace(tmp.name,CONFIG)
            return state
        finally:
            lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)

def cad_ok(p):
    return bool(p) and all((Path(p)/exe).is_file() for exe in ('acad.exe','accoreconsole.exe'))

def t20_ok(p):
    return bool(p) and (Path(p)/'sys24x64'/'tch_common.arx').is_file()

def cad_paths():
    state,_=read_state()
    return (Path(state['cad']) if state.get('cad_release') in CAD_YEARS and version_at(state.get('cad'))==state['cad_release'] else HOME/'未配置AutoCAD',
            Path(state['t20']) if t20_ok(state.get('t20')) else HOME/'未配置天正',
            state.get('profile') or DEFAULT_PROFILE)

def registry(hive,key,field=None):
    if os.name!='nt':return None
    import winreg
    try:
        with winreg.OpenKey(getattr(winreg,hive),key,0,winreg.KEY_READ) as h:
            if field is None:return [winreg.EnumKey(h,i) for i in range(winreg.QueryInfoKey(h)[0])]
            return winreg.QueryValueEx(h,field)[0]
    except OSError:return None

def word_info():
    cls=registry('HKEY_CLASSES_ROOT',r'Word.Application\CLSID','')
    entry=registry('HKEY_CLASSES_ROOT','CLSID\\'+str(cls)+'\\LocalServer32','') if cls else ''
    if not entry:return {'registered':False,'note':'未读到桌面 Word 自动化登记。仍可读图并保留审查记录。'}
    match=re.search(r'(?i)([a-z]:\\[^"]*?WINWORD\.EXE)',entry)
    ok=bool(match and Path(match[1]).is_file())
    return {'registered':ok,'note':'本机 Word 接口已登记。实际生成时核验分页。' if ok else '桌面 Word 接口暂未核实'}

def version_at(path):
    """Check the actual executable, not a year in an arbitrary directory name."""
    if not cad_ok(path):return ''
    try:
        import win32api
        exe=str(Path(path)/'acad.exe')
        for lang,code in win32api.GetFileVersionInfo(exe, r'\VarFileInfo\Translation'):
            try:
                val=win32api.GetFileVersionInfo(exe,fr'\StringFileInfo\{lang:04x}{code:04x}\ProductVersion')
                match=re.match(r'^R?(\d+\.\d+)(?:\.|$)',val.strip(),re.I)
                if match:return match[1]
            except Exception:continue
    except (ImportError,OSError,ValueError):pass
    except Exception:return ''
    return ''

def candidates():
    lm,cu='HKEY_LOCAL_MACHINE','HKEY_CURRENT_USER'
    base=r'SOFTWARE\Autodesk\AutoCAD'
    found,other,tangents=[],[],[]
    def consider(path,version=None,product=''):
        if not path or not Path(path).is_absolute() or not cad_ok(path):return
        path=str(folder(path))
        actual=version_at(path)
        if actual not in CAD_YEARS or (version and version!='R'+actual):
            other.append(dict(version=actual or 'unknown',path=path))
            return
        if any(row['path'].casefold()==path.casefold() and (not product or row['product']==product) for row in found):return
        key=base+'\\R'+actual+'\\'+product+r'\Profiles'
        names=(registry(cu,key) or []) if product else []
        profile=next((x for x in names if x.lower()==DEFAULT_PROFILE.lower()),'')
        plain=next((x for x in ('<<Unnamed Profile>>','<<未命名配置>>') if x in names),'')
        found.append(dict(path=path,version=actual,product=product,plain=plain,
            key=key+'\\'+profile+r'\General' if profile else ''))
    for ver in registry(lm,base) or []:
        for product in registry(lm,base+'\\'+ver) or []:
            if not re.fullmatch(r'ACAD-[0-9A-F]+:[0-9A-F]+',product,re.I):continue
            key=base+'\\'+ver+'\\'+product
            consider(registry(lm,key,'AcadLocation') or registry(lm,key,'Location'),ver,product)
    for hive in (lm,cu):
        for sub in (r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'):
            for key in registry(hive,sub) or []:
                loc=sub+'\\'+key
                name=registry(hive,loc,'DisplayName') or ''
                if not re.search(r'天正建筑|T20[- ]?Arch|AutoCAD 202[1-4]',name,re.I):continue
                path=registry(hive,loc,'InstallLocation')
                if not path or not Path(path).is_absolute():continue
                if 'AutoCAD' in name:consider(path)
                elif t20_ok(path) and re.search('V?10[.]|T20V10',name+str(path),re.I):
                    tangents.append(str(folder(path)))
    if os.name=='nt':
        import ctypes
        for i in range(26):
            disk=chr(65+i)+':\\'
            if ctypes.windll.kernel32.GetDriveTypeW(disk)!=3:continue
            for year in CAD_YEARS.values():
                for parent in ('Program Files/Autodesk','Program Files',''):
                    consider(Path(disk)/parent/f'AutoCAD {year}')
            for rel in ('Tangent/TArchT20V10','Program Files/Tangent/TArchT20V10'):
                path=Path(disk)/rel
                if t20_ok(path):tangents.append(str(path))
    return found,list(dict.fromkeys(tangents)),other

def select(rows,state,has_t20):
    eligible=[row for row in rows if row['version'] in CAD_YEARS]
    def priority(row):
        saved=row['path'].casefold()==state.get('cad','').casefold()
        return (bool(has_t20 and row['key']),bool(row['product']),saved,
                row['product'].endswith(':804'),CAD_YEARS[row['version']])
    return max(eligible,key=priority,default={})

def machine(state,manual_cad=None,manual_t20=None):
    rows,tangents,other=candidates()
    saved=state.get('t20')
    troot=saved if t20_ok(saved) and (saved in tangents or 't20v10' in saved.lower()) else next(iter(tangents),'')
    if manual_t20:
        path=folder(manual_t20)
        if path.is_file():path=path.parent
        if not t20_ok(path) or (str(path) not in tangents and 't20v10' not in str(path).lower()):
            raise ValueError('未能确认天正建筑 T20 V10 的安装目录')
        troot=str(path)
    selected=rows
    if manual_cad:
        path=folder(manual_cad)
        if path.is_file():path=path.parent
        if version_at(path) not in CAD_YEARS:raise ValueError('需要可核实的 AutoCAD 2021–2024 完整安装目录')
        selected=[row for row in rows if Path(row['path'])==path]
        if not selected:raise ValueError('未发现匹配的产品注册信息，请先正常启动一次 AutoCAD')
    picked=select(selected,state,troot)
    version=picked.get('version','')
    return dict(cad=picked.get('path',''),cad_release=version,cad_year=CAD_YEARS.get(version),
                cad_product=picked.get('product',''),plain_profile=picked.get('plain',''),
                t20=troot,profile=DEFAULT_PROFILE,profile_key=picked.get('key','') if troot else '',
                other_versions=other,cad_candidates=[x['path'] for x in rows],
                t20_candidates=tangents,word=word_info(),checked=NOW())

def cad_identity():
    state=read_state()[0]
    return {k:state.get(k,'') for k in ('cad','cad_release','cad_product','plain_profile','t20','profile_key')}

def interpreter():
    return dict(python=sys.executable,python_version=platform.python_version(),platform=platform.system()+' '+platform.release(),architecture=platform.machine())

def ocr():
    # 字符识别是扫描页可选功能。这里只查询引擎及语言，实际图页才做 OCR。
    if os.name!='nt':return '未验证'
    ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    try:
        x=subprocess.run([str(ps),'-NoProfile','-NonInteractive','-Command',
           "[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]::AvailableRecognizerLanguages.LanguageTag -join ','"],
           capture_output=True,timeout=15)
        return (x.stdout.decode('ascii','ignore').strip() if not x.returncode else '') or '未读到语言，请用扫描页实测'
    except (OSError,subprocess.TimeoutExpired):return '暂未验证'
