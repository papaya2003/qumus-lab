# L3 测量表

**English summary:** `l3-measurements.csv` (new format, 2026-12-04) has one row per position to measure, grouped
into five bench rounds (left arm, tape, microscope and sample stage, right arm, stamp). Each row has a fixed
field format (arm slots `X Y Z θ`, other arm points `X Y Z`, sample stage `rail x y`, stamp `rail x y z`, ...),
the value the program uses now ("现在采用的值", checked against `config/` by `tests/test_l3_sheet.py`), where that
value came from, and an empty "这次测量值" for this reading. θ is a slot's nozzle angle: degrees turned after
picking from the slot so the object sits square on the work stage (the debug page's "since pick"). The same
rounds and rows are in the bench page [`l3-plan.html`](l3-plan.html) (opens offline; "页面 id" links a row to
the page). Heater curves are in `l3-later.csv` (needs the operator's OK). Measured values go back into
`config/` with `source: measured`, `measured_by`, `date`.

去实验室量的时候用 [`l3-plan.html`](l3-plan.html)：浏览器直接打开，分 5 轮，每轮一页，填完点“复制填好的读数”发给 Claude。
在 claude.ai 上打开同一个页面时，读数会自动存到云端，Claude 能直接读到。

表格 [`l3-measurements.csv`](l3-measurements.csv)（UTF-8，Excel 可直接打开）和页面是同一份内容，一共 98 行。
右臂新增同半径中转圈（约 230 mm，Z140），按 2026-12-04 操作员指定记录；右臂各点的可达性和路径尚待逐点验证。

## 每一列

| 列 | 意思 |
| --- | --- |
| 轮次 | 第几轮（一次去实验室能做完的量）；“不量”= 这个点不用量，写了原因 |
| 编号 | 和配置里的名字对应，例如 `arm_left.slot_S3` |
| 位置 | 中文名字 |
| 格式 | 这一行要填哪几个数，按顺序，例如 `X Y Z θ` |
| 现在采用的值 | 程序**现在真正在用**的值（按“格式”的顺序）。没有值的写“无”“未知”“未量” |
| 来源 | 现在这个值从哪来：11-14 实测、v1、草图、程序值 |
| 这次测量值 | 这次量到的数，按“格式”的顺序，用空格隔开 |
| 测量人 / 日期 | 写回配置时的 `measured_by`、`date` |
| 怎么量 | 简单做法 |
| 写回哪里 | 量好后改 qumus-lab 的哪个配置；“不写回”的只用来核对 |
| 页面 id | 在 `l3-plan.html` 里对应的那一行 |

## 要点

1. 人站在仪器旁边，一次只动一台。用调试网页（8780）。
2. 每轮开始先对参考标记（台面上贴一小块美纹纸画十字）。读数和上次差 0.2 mm 以上就停下。
3. θ：从槽里吸起物体（since pick 自动归零），送到台子上方一点点转到放正，抄 since pick。
4. 芯片对焦交给自动对焦；印章碰到芯片的高度由显微镜照片每次现找，都不用量。
5. 中间板（左臂）程序里现在还是 v1 的值，Go to point 会走到 v1 的位置：这一节直接重新量。
6. 填完后由 Claude 把数写进 `config/`，标 `source: measured`，开 PR。
