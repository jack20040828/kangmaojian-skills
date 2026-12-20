# PDF 识读

```text
scan --work W 图纸.pdf
find --work W --doc D --kind sheet
find --work W --doc D --page 3 --text 楼梯
capture --work W --doc D --page 3 --area 100 80 850 620 --dpi 180
capture --work W --doc D --id P3:B7 --margin 1 --turn 270 --ocr
find --work W --doc D --kind ocr --text 楼梯
```

1. 物理页从 1 开始。P3 是物理第 3 页，B 为文字块、A 为注释。坐标为显示后的页面点，左上原点，按 x0 y0 x1 y1 裁取，不代替工程图毫米。先看纸张方向和图签。文字与 SHX 注释只供查找，标注、勾选状态以及节点必须读原图。
2. 同时需要上下文与细节时，用 --job 指定两个窗口，各给 name、page、area 和 dpi。单次图像不超过 3200 万像素，整页过大时先降低 DPI，再用局部高分辨率。只隐藏 AutoCAD SHX 文本注释标记时用 --hide-shx，保留原件与其他批注。必要时用 --box 标出目标。
3. 正文无字、扫描件或字符映射不可靠时，取原页图，按需用 --ocr 调用已安装的 Windows 本地识别语言。识别在本次裁图上进行，单独记录位置，不并入原 PDF 文字。find --kind ocr 仅查已识读的局部。页图成功但 OCR 受阻时，直接查看原页，按需缩小范围后重试。OCR 数值不得直接作为尺寸结论。
4. 图纸混合提交时，明确 DWG 和 PDF 的适用版本，不覆盖或合并未知版本。前后对照页码、图号、房间和尺寸边界。

5. 原页旋转后文字横倒时，--turn 90、180 或 270 只顺时针转正导出的图证和红框。窗口坐标仍以原 PDF 显示页为准。recheck 的 text_layer_alerts 表示无法提取正文的页数，visual_check 另列已复读的整页和仅查局部的页数。整页已看仍保留文字层限制。
