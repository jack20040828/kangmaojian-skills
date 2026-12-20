"""首次检测、共享设置和按需修复。全部提示由当前会话呈现。"""
import argparse,datetime,importlib,sys,json,os,platform,tempfile,subprocess
from pathlib import Path
from review_env import (CONFIG,HOME,IS_FIRE,SCRIPTS,NOW,interpreter,read_state,save_state,
                        machine,folder,ocr,word_info,cad_ok,t20_ok)
PACKAGES={'pymupdf':'PyMuPDF>=1.24.3,<2','PIL':'Pillow>=10,<14',
          'win32com.client':'pywin32>=306'}
def sibling():
    if not IS_FIRE:return SCRIPTS/'reader.py'
    direct=SCRIPTS.parents[1]/'building-drawing-reader/scripts/reader.py'
    if direct.is_file():return direct
    # 部分导入器会更改文件夹名称，只在本客户端同级查找声明的技能。
    import re
    hits=[]
    for f in direct.parents[2].glob('*/SKILL.md'):
        if f.parent.name.startswith(('.','_')):continue
        try:
            meta=f.read_text('utf-8-sig').split('---',2)[1]
            if re.search(r'(?m)^name:\s*["'+"'"+r']?building-drawing-reader["'+"'"+r']?\s*$',meta) and (f.parent/'scripts/reader.py').is_file():
                hits.append(f.parent/'scripts/reader.py')
        except (IndexError,OSError,UnicodeError):pass
    return hits[0] if len(hits)==1 else direct
def reader_version(reader):
    import re
    try:raw=reader.with_name('reader_core.py').read_text('utf-8-sig')
    except (OSError,UnicodeError):return None
    found=re.search(r'''(?m)^VERSION\s*=\s*["']([^"']+)["']''',raw)
    return found[1] if found else None

def modules():
    states={}
    for mod,pkg in PACKAGES.items():
        try:
            loaded=importlib.import_module(mod)
            if mod=='pymupdf':
                with loaded.open() as doc:
                    page=doc.new_page()
                    page.insert_text((15,26),'CHECK-11')
                    with loaded.open(stream=doc.tobytes(),filetype='pdf') as temp:
                        if 'CHECK-11' not in temp[0].get_text():raise ValueError('PDF 回读失败')
            elif mod=='PIL':
                from PIL import Image
                Image.new('RGB',(2,2))
            elif mod=='docx':loaded.Document()
            elif mod=='win32com.client':
                import pythoncom,win32api,win32gui,win32event,pywintypes
            states[mod]='ok'
        except Exception as e:states[mod]='不可用 '+str(e)[:140]
    return states
def install(a):
    if not a.approved:raise ValueError('尚未确认。先向用户说明缺失包、网络下载和专用环境位置，得到明确允许后再执行。')
    import venv
    base=HOME/'venv'
    exe=base/'Scripts/python.exe'
    if not exe.exists():venv.create(base,with_pip=True)
    if not exe.is_file():raise RuntimeError('未能建立独立环境')
    subprocess.run([str(exe),'-B','-m','pip','--disable-pip-version-check','install','--only-binary=:all:',*PACKAGES.values()],check=True)
    return subprocess.run([str(exe),'-B','-X','utf8',__file__,*[x for x in sys.argv[1:] if x not in ('--install','--approved')],'--refresh']).returncode
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--task',choices=['auto','pdf','dwg','t20','all'],default='auto')
    for key in ('kb','cad','t20','project'):p.add_argument('--'+key)
    for flag in ('status','refresh','install','approved'):p.add_argument('--'+flag,action='store_true')
    a=p.parse_args()
    if a.install:return install(a)
    if a.kb and not IS_FIRE:raise ValueError('识图不需要知识库，请在消防轻量版中设置')
    old,err=read_state()
    if a.status:
        print(json.dumps(dict(settings=str(CONFIG),reader=str(sibling()),state=old,error=err),ensure_ascii=bool(os.getenv('BR_JSON_ASCII'))))
        return 0
    update=interpreter()
    result=dict(version='1.4',skill='fire' if IS_FIRE else 'reader',settings=str(CONFIG),**update)
    reader=sibling()
    result['reader']=str(reader)
    blocked=[];warnings=[]
    result['reader_version']=reader_version(reader)
    if not reader.is_file():blocked.append('未找到本客户端的建筑识图技能，请安装配套包并启用')
    elif result['reader_version']!='1.4':blocked.append('本客户端识图版本不匹配，请在同端成对安装 V1.4')
    if err=='invalid':warnings.append('原设置格式损坏，将原样备份后重建')
    if err=='inaccessible':raise PermissionError('配置暂时不可读。请核对当前用户的文件权限')
    state=modules()
    result['modules']=state
    need={'pymupdf','PIL'}
    if a.task in ('auto','dwg','t20','all'):need.add('win32com.client')
    missed=[k for k,v in state.items() if v!='ok']
    result['missing_packages']=[PACKAGES[k] for k in missed]
    if not IS_FIRE:
        paired=SCRIPTS.parents[1]/'building-fire-review-lite/generated/fire.json'
        if paired.is_file():
            try:result['fire_version']=json.loads(paired.read_text('utf-8-sig'))['version']
            except (ValueError,KeyError,OSError):result['fire_version']=None
            if result['fire_version']!='1.4':warnings.append('同端消防版本不匹配，独立识图可用，消防审核须同端成对升级')
    if set(missed)&need:blocked.append('本次操作所需的 Python 组件不可用，核对 missing_packages')
    elif missed:warnings.append('部分功能所需的组件未就绪，可继续办理不受影响的事项')
    refresh=a.task in ('auto','dwg','t20','all') or a.refresh or a.cad or a.t20 or not old.get('checked') or any(old.get(k) and not valid(old[k]) for k,valid in [('cad',cad_ok),('t20',t20_ok)])
    if a.task in ('auto','dwg','t20','all') and (not old.get('cad') or not old.get('profile_key')):refresh=True
    if refresh:
        update.update(machine(old,a.cad,a.t20))
        update['ocr_languages']=ocr()
    temp={**old,**update}
    if not temp.get('ocr_languages'):update['ocr_languages']=ocr()
    if IS_FIRE or a.refresh:update['word']=word_info()
    temp.update(update)
    for k in ('cad','cad_year','cad_release','cad_product','plain_profile','t20','profile_key','other_versions','ocr_languages','word'):result[k]=temp.get(k)
    if a.task in ('auto','dwg','t20','all') and not temp.get('cad'):blocked.append('未找到当前支持的 AutoCAD 2021–2024，可先使用 PDF')
    if a.task in ('auto','dwg','t20','all') and not (temp.get('t20') and temp.get('profile_key')):
        message='天正 T20 V10 或桌面配置未核实，天正图受限，普通 DWG 可以单独读取和取景。请确认已安装并在 Windows 正常启动过一次。'
        (blocked if a.task=='t20' else warnings).append(message)
    if IS_FIRE and (not temp.get('word',{}).get('registered') or {'docx','win32com.client'}&set(missed)):
        warnings.append('Word 实际分页暂不可用，请保留检查与证据。PDF 读图不受此限制。')
    if a.project:
        path=folder(a.project)
        try:
            if not path.is_dir():raise ValueError('应提供现有项目文件夹')
            with os.scandir(path) as h:next(h,None)
            with tempfile.TemporaryFile(dir=path) as fp:fp.write(b'test')
            result['project_access']='read/write'
        except (OSError,ValueError) as ex:
            result['project_access']='blocked'
            warnings.append('项目目录读写受限，请为过程资料另选可写目录。'+str(ex))
    if IS_FIRE:
        import library
        chosen=a.kb if a.kb is not None else old.get('kb')
        result['need_knowledge']=False
        if chosen is not None:
            try:
                path=folder(chosen)
                details=library.check(path)
                result['knowledge']=details
                if a.kb:
                    update['kb']=str(path)
                    update['kb_set_at']=NOW()
                if not old.get('kb') and not a.kb and os.environ.get('BUILDING_FIRE_KNOWLEDGE_ROOT'):
                    warnings.append('检测到旧版环境变量。只使用本机已验证的路径。')
                if not details['b_pdf'] or details['unreadable'] or details['missing']:
                    warnings.append('资料尚不齐全，已有部分可用。只报告依据可核实的事项。')
            except (OSError,ValueError) as ex:
                result['knowledge_error']=str(ex)
                result['need_knowledge']=True
                if a.kb:
                    result['question']='这次提供的新路径没有通过验证。请按提示重新选择资料文件夹。'+('原有设置已保留。' if old.get('kb') else '')
                else:
                    result['question']='原路径暂不可用，未覆盖已有设置。请确认移动盘连接，或发送另一个知识库路径。'
                if old.get('kb'):result['previous_path']=old['kb']
        else:
            result.update(need_knowledge=True,question=library.QUESTION)
    update['modules']=state
    if not old or any(old.get(k)!=v for k,v in update.items()):save_state(update)
    result.update(blocked=blocked,warnings=warnings,first_time=not bool(old))
    result['status']='ask_knowledge' if result.get('need_knowledge') else 'blocked' if blocked else 'limited' if warnings else 'ready'
    print(json.dumps(result,ensure_ascii=bool(os.getenv('BR_JSON_ASCII'))))
    return 2 if blocked and not result.get('need_knowledge') else 0
if __name__=='__main__':
    try:sys.exit(main())
    except Exception as e:
        print(json.dumps(dict(status='error',message=str(e),settings=str(CONFIG)),ensure_ascii=bool(os.getenv('BR_JSON_ASCII'))))
        sys.exit(2)
