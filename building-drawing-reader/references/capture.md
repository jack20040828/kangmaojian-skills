# 原图取证和失败恢复

优先从 find 或 expand 返回的 id 取景。DWG 使用 WCS 左下和右上坐标，PDF 见 [PDF 识读](pdf.md)。窗口内应包含决定问题的对象、相邻构造与读数。超出单位或图位能力时不能自动量算。

```text
capture --work W --doc D --id T:图元编号 --margin 2 --display 已核显示版本
capture --work W --doc D --method native --area X0 Y0 X1 Y1 --box x0 y0 x1 y1 --display 已核显示版本
capture --work W --doc D --job 取景.json
recheck --work W --doc D --views
recheck --work W --doc D --retry 任务号
recheck --work W --doc D --evidence 图证号 --read-by 核图者 --note 实际读回的关键内容 --status read
```

- 天正图先用 native。partial_native 时只返回局部诊断图，保留未解代理和限制。查看 text_visibility 抽查结果，blank 大于零时按 examples 里的句柄定位，并放大复取。sampled 为零表示窗口内没有可抽查的完整文字框。检查仅识别疑似纯色空白，表线和红框也可能挡住空白，必须打开图像核实具体内容。存在配字或代理时不要改走未配字的 screen。
- native 用本机普通 AutoCAD 或天正 T20 与配套 AutoCAD 的专用副本，核文档和布局、原生视口范围及像素尺寸，在真实绘图区图像标出红框。通过已确认的模型或布局坐标取图。若底色、图层或标注不满足主图要求，就扩大或缩小范围重取，天正图的 screen 只辅助定位。
- plot 为原生打印预览，仅辅助定位，不能作为 CAD 绘图区主图。screen 只控制已在前台打开的本次只读工作副本。指定实际 --layout，退出浮动模型视口，确保 WCS 正视、前台无遮盖和显示版本已核，不对用户原件执行。需要时将 scan 的 work_copy 相对于 --work 解析，在桌面以只读方式打开。屏幕取图期间不得切换文件。
- --display 为图层、外参、字体、视口和显示条件的实际版本说明，变化时必须更新，有疑问就加 --refresh。外参不明时回图核实。禁止用上次图证冒充本次显示。原生视口自动核图版和显示指纹。人工改变图层、配字、外参等条件还须更新显示说明。
- 图片在 evidence。查看 PNG 实际读数、相邻定位、开口线、字体与比例；红框不得穿过决定性数字。纸面输出另按专项的脱敏、图证位置和 Word 规则复核。读不清时记 --status unclear，补图并复核后再用于审查。
- 出错读取 pending 与失败原因，纠正环境后只续办受阻项。若范围指定错误，另交修正后的窗口。不要关闭其他任务打开的桌面，不改用户字库、图层或原件。

批量取景使用同一图纸版本的 JSON。窗口名不得重用。可选 id、area、layout、margin、turn 和 boxes。margin 表示向每侧额外扩展长边的倍数。提供 id 与 area 时须包含目标对象。

```json
{"sha256":"实际文件指纹","method":"native","display_revision":"已核实的显示条件版本",
 "windows":[{"name":"对象及相邻房间","layout":"Model","area":[0,0,100,100],"boxes":[[25,25,70,80]]},
            {"name":"门窗表","id":"T:文字编号","margin":3}]}
```

多项任务失败时成功项单独保存。任务只在本项目下保存请求、图证、校验和复读记录。调度 CAD 使用同一把锁，遇到阻断先核对本次进程，不能并发启动多个宿主反复尝试。

红框可能穿过文字外框时，结果会显示 text_crossings，按编号核图并调整。文字外框只是初筛，尺寸线、图例和未提取字符还需实际查看。原生视口图像、打印预览和裁切后的证据均不得代替几何实测。
