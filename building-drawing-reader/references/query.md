# 查询与复查

所有例子均为附在 `reader.py` 后的参数。工作目录用绝对路径。首次建议指定一套工程目录，后续沿用同一 `--work`。命令只访问本机，智能体阅读返回内容仍会消耗模型额度。

## 确定版本

- `scan --work W 原图1.dwg 原图2.pdf` 为每个文件创建工作副本和独立记录。目录只在明确需要时加 `--recursive`。图纸与过程目录分开，不扫描历史成果或此前答案。多图中某份失败，其余成功项保留。
- `recheck --work W` 列出各版本的 doc、状态、计数、限制和 CAD 缓存。若有多份图或版本，后续必须用 `--doc D` 指明，可用唯一前缀。同名 DWG 与 PDF 保留各自版本，指定哪个为主图后才能跨图对照。
- `recheck --work W --doc D` 列缺口。涉及旧原件、缓存变化时停止复用。回到本版原图再清点，改版不继承旧版结论。缓存损坏可加 `scan --refresh` 独立重读。工作副本本身损坏需另建干净目录。
- 返回的 `ok` 说明命令是否成功。仍须读 cautions、restrictions、未完成项。非零退出时也读 JSON，确认哪些文件或图位可用，禁止把部分结果当作完整成功。

## 查图

```text
find --work W --doc D --kind frame
find --work W --doc D --kind sheet
find --work W --doc D --text 消防控制室 --sheet 01
find --work W --doc D --text 防水层 --area X0 Y0 X1 Y1
find --work W --doc D --text 防水层 --unlocated
find --work W --doc D --kind opening --issues --columns label,width,height,invalid,missing,sheets
find --work W --doc D --kind opening --label C1524 --count
find --work W --doc D --kind opening --label C1524 --limit 10 --export
find --work W --doc D --kind dimension --layer DIM --columns start,end,measurement
find --work W --doc D --kind entity --type TCH_WALL --handle 1A2B
find --work W --doc D --kind text --layout 布局1 --text 楼梯
expand --work W --doc D --id O:1A2B T:47E/21 --related
```

图元 E、文字 T、洞口 O、图框线索 F、图幅 S、清点组 G、PDF 物理页 P、局部 OCR 文字 R。必须使用查询实际返回的编号，不能把裸句柄、实例路径和图号任意互换。文字检索是包含匹配，--label 是洞口精确标号。默认模型空间。布局按 --layout 指名。跨空间文字可用 --scope all，禁止混用不同布局坐标。--kind layer 为实际图层使用统计，group 只列共用规格。gap 和 recheck 都可查看失读情况。

文字命中不自动带齐业务字段，按 T 编号 expand 取对应原生属性；--related 仅列同号候选。--raw 取原始记录，只在核对必要属性时用。块定义的原始属性可能是局部坐标，位置应使用实例的 bounds、layout 和实例路径。同一处多窗口重叠要核实归属。

## 节省回传

- `--count` 只计数。默认上限 20 行、8192 字节。可用 --limit 1～200，--max-bytes 1536～262144，--columns 字段以英文逗号分隔，保留 id。超长记录在 details_in_file。读短表先认 columns，再逐列解释 rows。列为 null 表示该项无值或不适用，不能当作零。
- 分页用相同条件再加 `--cursor 上页next_cursor`。total 是符合本次检索条件的记录量。空间筛选的 unlocated / unknown_membership 为同条件、位置无法判定的候选量。若 exact_window_count 为 null，不认为区域已查全。显式 --unlocated 只取这些候选。
- `--export` 另存本地全量查询明细和摘要校验值。不能用首页替代全部。只需某些列时优先用 --columns，必要时按键重新取详细行。多词联合查找可用 `find --work W --doc D --batch 请求.json`，文件是 JSON 数组，例如 `[{"text":"电井","count":true},{"kind":"opening","label":"C1524","limit":5}]`。共用同一索引快照，逐项保留剩余量。
- usage 中按操作记录回传字节、时间和重试结果。实际 token、图像、模型缓存与费用由客户端计量，不能按字符或字节比例推断。
