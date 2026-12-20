"""AutoCAD 2021–2024天正读图。受控读图时显示代理图形，退出恢复用户值。"""
from contextlib import contextmanager
import os,sys,datetime

from review_env import read_state, cad_identity
import re
_key=read_state()[0].get('profile_key','')
PROFILE=_key if re.fullmatch(r"SOFTWARE\\Autodesk\\AutoCAD\\R24[.][0-3]\\ACAD-[0-9A-F]+:[0-9A-F]+\\Profiles\\TArch20V10\\General",_key,re.I) else ""
_id=cad_identity()
if not _id['t20'] or ('\\R'+_id['cad_release']+'\\'+_id['cad_product']+'\\') not in PROFILE:
    PROFILE=''
TARGET={'ShowProxyGraphics':1,'ShowProxyDialog':0}
VALUES=tuple(TARGET)
def read_value(reg,key,name):
    try:
        v,kind=reg.QueryValueEx(key,name)
        if kind!=reg.REG_DWORD: raise ValueError('意外的代理选项类型 '+name)
        return v
    except FileNotFoundError:return None

@contextmanager
def second_option(reg,key,emit):
    before={v:read_value(reg,key,v) for v in VALUES}
    touched=[]
    try:
        emit('before',before)
        for v in VALUES:
            if before[v]!=TARGET[v]:
                reg.SetValueEx(key,v,0,reg.REG_DWORD,TARGET[v])
            touched.append(v)
        chosen={v:read_value(reg,key,v) for v in VALUES}
        if chosen!=TARGET:raise RuntimeError('未能确认代理选项')
        emit('active',chosen)
        yield
    finally:
        problems=[]
        for v in reversed(touched):
            try:
                current=read_value(reg,key,v)
                if current==before[v]:continue
                # AutoCAD 退出时会删除取默认值 1 的显示项，仍需恢复用户原有的显式值。
                default_display=(v=='ShowProxyGraphics' and current is None and before[v] is not None)
                if current!=TARGET[v] and not default_display:
                    problems.append(v+' 有其他改动，保留现场值');continue
                if before[v] is None:reg.DeleteValue(key,v)
                else:reg.SetValueEx(key,v,0,reg.REG_DWORD,before[v])
            except OSError as exc:problems.append(str(exc))
        after={v:read_value(reg,key,v) for v in VALUES}
        emit('restored' if before==after else 'changed',after)
        if problems or before!=after:raise RuntimeError('代理选项变化，请核对本批 proxy.jsonl '+str(problems))

@contextmanager
def drawing_profile(w,verb,args):
    if verb not in ('scan','capture','recheck') or (verb=='recheck' and '--retry' not in args):
        yield;return
    if verb=='scan' and '--host' in args and 'core' in args:
        yield;return
    if verb=='scan' and any(x.lower().endswith('.pdf') for x in args) and not any(x.lower().endswith('.dwg') or os.path.isdir(x) for x in args):
        yield;return
    if verb=='capture' and '--page' in args:
        yield;return
    if not PROFILE:
        yield;return
    import winreg as reg,win32event,win32api,json
    def emit(state,values):
        w.mkdir(exist_ok=True,parents=True)
        with (w/'proxy.jsonl').open('a',encoding='utf8') as fp:
            fp.write(json.dumps(dict(time=datetime.datetime.now().isoformat(),verb=verb,state=state,values=values,
                        choice='显示代理图形',note='显示已保存的代理图形，属性及缺口仍需复查'),ensure_ascii=False)+'\n')
    mutex=win32event.CreateMutex(None,False,'Local\\BuildingFireLiteTArch20V10Proxy')
    acquired=win32event.WaitForSingleObject(mutex,30000)
    if acquired not in (0,128):
        win32api.CloseHandle(mutex)
        raise RuntimeError('另一端正在使用读图宿主，完成后重试。')
    try:
        try:
            key=reg.OpenKey(reg.HKEY_CURRENT_USER,PROFILE,0,reg.KEY_QUERY_VALUE|reg.KEY_SET_VALUE)
        except FileNotFoundError:
            emit('no_profile',{})
            yield;return
        except PermissionError as e:
            raise PermissionError('需在允许本机 CAD 和天正用户配置的环境运行 read 命令；不改系统权限。') from e
        with key,second_option(reg,key,emit):yield
    finally:
        win32event.ReleaseMutex(mutex)
        win32api.CloseHandle(mutex)
