"""Save a crop of the already positioned, visible AutoCAD drawing. Coordinates are pixels."""
from pathlib import Path


def enclosed(rect, bounds):
    x, y, right, bottom = rect
    return bounds[0] <= x < right <= bounds[2] and bounds[1] <= y < bottom <= bounds[3]


def visible_area(doc, drawing, layout, crop):
    import win32gui

    if Path(doc.FullName).resolve() != Path(drawing).resolve() or doc.ActiveLayout.Name != layout:
        raise ValueError("活动图纸或布局与指定图位不一致。")
    app_window = int(doc.Application.HWND)
    viewport = int(doc.HWND)
    if int(doc.Application.ActiveDocument.HWND) != viewport:
        raise ValueError("当前活动文档与目标绘图区不一致。")
    if win32gui.GetForegroundWindow() != app_window or win32gui.IsIconic(app_window):
        raise ValueError("请将目标 CAD 绘图区切到前台并确认无遮挡。")
    if not enclosed(crop, win32gui.GetClientRect(viewport)):
        raise ValueError("取景超出当前图纸客户区。")
    left, top = win32gui.ClientToScreen(viewport, tuple(crop[:2]))
    right, bottom = win32gui.ClientToScreen(viewport, tuple(crop[2:]))
    for px in (left, (left + right) // 2, right - 1):
        for py in (top, (top + bottom) // 2, bottom - 1):
            cover = win32gui.WindowFromPoint((px, py))
            if cover != viewport and not win32gui.IsChild(viewport, cover):
                raise ValueError("取景范围有其他窗口遮挡。")
    return left, top, right, bottom


def capture(doc, drawing, layout, crop, boxes, output):
    from PIL import ImageDraw, ImageGrab
    screen = visible_area(doc, drawing, layout, crop)
    image = ImageGrab.grab(bbox=screen, all_screens=True)
    if screen != visible_area(doc, drawing, layout, crop):
        raise ValueError("截图期间活动窗口、图纸或布局发生变化，请重取。")
    if all(low == high for low, high in image.convert("RGB").getextrema()):
        raise ValueError("绘图区空白，须检查图位、字体和显示状态。")
    pen = ImageDraw.Draw(image)
    for box in boxes:
        if not enclosed(box, (0, 0, image.width, image.height)):
            raise ValueError("红框须完全位于入稿图内。")
        x, y, x2, y2 = box
        pen.rectangle((x, y, x2 - 1, y2 - 1), outline=(255, 0, 0), width=max(2, round(min(image.size) / 250)))
    import io
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    with Path(output).open("xb") as handle:
        handle.write(stream.getvalue())
