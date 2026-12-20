"""Batch WCS crops on one active, read-only work copy. No commands sent to CAD."""
import math
import time

from save_cad_view import capture, enclosed, visible_area


def rectangle(rect):
    if (not isinstance(rect, (list,tuple)) or len(rect)!=4
            or not all(type(v) in (int,float) and math.isfinite(v) for v in rect)
            or rect[2]<=rect[0] or rect[3]<=rect[1]):
        raise ValueError("取景或红框需要有效的 WCS 左下、右上坐标")
    return rect


def pixels(rect, client, screen, center, height):
    width, rows = screen
    if (abs(client[2]-width)>12 or not 0 <= client[3]-rows <= 80 or
            min(width, rows, height) <= 0):
        raise ValueError("视口与绘图区尺寸不一致，请在单视口中核对")
    scale = rows/height
    x,y = center[:2]
    left, bottom, right, top = rectangle(rect)
    return (math.floor(client[2]/2+(left-x)*scale), math.floor(client[3]-rows/2-(top-y)*scale),
            math.ceil(client[2]/2+(right-x)*scale), math.ceil(client[3]-rows/2-(bottom-y)*scale))


def preflight(doc, drawing, layout):
    import win32gui
    if not doc.ReadOnly or int(doc.GetVariable("DBMOD")) & 1:
        raise ValueError("须使用无对象修改的只读工作副本")
    client = win32gui.GetClientRect(int(doc.HWND))
    screen = tuple(doc.GetVariable("SCREENSIZE"))
    if not doc.ActiveLayout.ModelType and int(doc.GetVariable("CVPORT"))!=1:
        raise ValueError("布局中请退出浮动模型视口，按图纸空间取景")
    if (tuple(doc.GetVariable("VIEWDIR"))!=(0.,0.,1.) or abs(doc.GetVariable("VIEWTWIST"))>1e-9
            or doc.GetVariable("PERSPECTIVE") or not doc.GetVariable("WORLDUCS")):
        raise ValueError("当前视图非世界坐标平面正视，请使用已核对的像素裁图入口")
    pixels([0,0,1,1], client,screen,(0,0),1)
    visible_area(doc,drawing,layout,(client[2]//2-2,client[3]//2-2,client[2]//2+2,client[3]//2+2))
    return client,screen


def xyz(x,y):
    import pythoncom
    from win32com.client import VARIANT
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, (float(x),float(y),0.))


def position(doc, drawing, layout, window, target):
    import win32gui
    def current():
        return (tuple(doc.GetVariable("VIEWCTR")), float(doc.GetVariable("VIEWSIZE")))

    a,b,c,d = window["area"]
    dx,dy = .08*(c-a), .08*(d-b)
    app = doc.Application
    app.ZoomWindow(xyz(a-dx,b-dy),xyz(c+dx,d+dy))
    until = time.monotonic()+3
    while time.monotonic()<until:
        center,height = current()
        time.sleep(.12)
        if (current()==(center,height) and math.isclose(center[0],(a+c)/2,abs_tol=1e-5)
                and math.isclose(center[1],(b+d)/2,abs_tol=1e-5)):
            break
    else:
        raise ValueError("缩放后图位未稳定，停止本批")
    client,screen = preflight(doc,drawing,layout)
    win32gui.UpdateWindow(int(doc.HWND))
    crop = pixels(window["area"],client,screen,center,height)
    boxes = []
    for rect in window.get("boxes",[]):
        box = pixels(rect,client,screen,center,height)
        boxes.append(tuple(value-crop[i%2] for i,value in enumerate(box)))
    capture(doc,drawing,layout,crop,boxes,target)
    if current()!=(center,height) or preflight(doc,drawing,layout)!=(client,screen):
        raise ValueError("截图期间视口发生变化")
