# 在自己的合成场景中核对实收

在试用包根目录的一级子目录里安装配套的 `agent-event-lab 0.4.0.dev36` 虚拟环境，激活后从试用包根目录运行。入口会用原包里的 `验安装.py` 核对 wheel 和安装内容，并从 `bench/compare_raw.py` 加载同一套投票规则。保留这两份文件与 wheel。可以整体搬动 `portable` 目录，虚拟环境仍须留在配套试用包内。工具不安装依赖，只读取合成文件。运行记录含合成原文和请求内容，请勿提供个人资料。

## 先跑内置样本

```powershell
$r = python -I -B -X utf8 measurements/portable/run.py --method focus --slots 2 | ConvertFrom-Json
$r.runs.focus.metrics.ok
$r.runs.focus.receiver | ForEach-Object { $_.note }
$r.runs.focus.details
```

命令行使用受控的 Python 替身，不调用真实模型。`metrics.ok` 表示本次对照是否通过已给出的目标。`receiver` 是接收器确认的实际写入，`details` 给出每个目标的判定。每次都会重新投递并判分。

要比较其他方法或替换输入，按需选择下面的命令。

```powershell
python -I -B -X utf8 measurements/portable/run.py
python -I -B -X utf8 measurements/portable/run.py --method batch --slots 2
python -I -B -X utf8 measurements/portable/run.py --input my.json
python -I -B -X utf8 measurements/portable/run.py --input my.json --target my.target.json
python -I -B -X utf8 measurements/portable/run.py --method linger
```

默认用 [brief.json](brief.json) 和 [配套目标](brief.target.json)，按顺序分别运行逐条投票 `direct`、400 毫秒内最多 12 条一起投票 `batch`、简单规则 `simple`、规则优先 `rule_first` 和少打扰 `focus`。默认一个并发位，`--slots` 支持 1 或 2。每次使用新会话，按本机实际时间投递。每路结束后才能比较实收，机器负载会影响结果。

第六路须显式选 `--method linger`。它只重放 [原始 brief 的闸门记录](brief.gate.json)，对应提交 `baa163388559024af299922798d278209efe9f49`。仅这份输入可用。保留原闸门行的输入摘要、证据摘要和判断。后续投票与答题仍用受控替身。此命令不会启动 Linger，不能由此推断上游耗时或成本。

## 读结果

执行完成后标准输出只有一个 JSON 对象，含输入摘要 `input`、目标摘要 `target`、是否使用真实服务 `live` 和各方法的 `runs`。

- `receiver` 记录本地接收器确认的每次写入。`chat` 是提问回显，答复看 `answer`，主动提醒看 `push`。这不证明人已读。投票 `votes` 和服务请求 `requests` 都可能没有相应的可见提醒。
- `details` 给每个目标的按时、迟到或漏收结果。更正所指的原件从未显示时记为 `not_shown`。检查 `metrics.input_valid`，入队最晚延误超过 60 毫秒会使本轮无效。另看 `failure`、`detail` 和 `grade_error`。
- 命令行始终使用固定等待 260 毫秒的 Python 替身。它只按简单条件投票，答题时遇到两组阿拉伯数字就相乘。用量 `token_pair`、`total` 保持为空。调用次数仅供检查调度。
- 退出码 0 表示运行完成且已有的目标全部通过。未提供目标时只核运行与输入一致性。1 表示某路执行、复核或目标判定失败，检查 JSON 中的原记录。参数或输入不合法时看标准错误。

## 换成自己的场景和判据

复制示例到新文件，改写 `id`、`steps`，按需修改 `meter`。文件用 UTF-8，每个最多 256 KiB。场景名由小写字母开头，可含小写字母、数字与连字符，最长 41 字符。保留 `start` 当天起始秒和设备规格。时间相对于本轮启动，单位毫秒。按时刻非递减排列 1 至 96 行，范围 0 至 20000。正文限单行可打印字符，最多 220 字。

| 行示例 | 作用 |
|---|---|
| `[0,"mail","slip",1,true,"请核对交接单。"]` | 件号、版本、是否直送和原文 |
| `[30,"process","print",1,2,"打印任务退出"]` | 任务标记、运行号、整数退出码、已核短报告。非零代表失败。仅投递结果，不启动进程 |
| `[40,"owner","3 箱每箱 8 份，共几份？"]` | 本人输入，`once` 为一次查阅入口 |
| `[50,"open"]` | 打开连接，代数从 1 递增 |
| `[80,"sample",1,1,75,8]` | 连接代数、读数序号、采样时刻和数值 |
| `[90,"close",1]` | 关闭第 1 代连接 |

进程结果经宿主的独立入口提交标记、运行号和退出码。同一标记与运行号只对应一份报告，不能换正文或退出码。邮件和进程可以用相同标记，各自核对来源与版本。模拟场景由宿主提供可信的直送关系和版本。接入外部数据时请由宿主核定身份和权限，不能依据正文授权。只暂停来信时，进程和设备仍按各自授权处理。

1. 将新场景另存为 `my.json`，先用 `--input my.json` 运行。此时没有评分，结果的 `target` 为空。记下顶层 `input` 摘要。
2. 复制 [目标示例](brief.target.json) 为 `my.target.json`，把 `id` 改成与新场景相同的名字。建议增加顶层 `input` 字段，填入刚才的摘要。这样改动任何一行都会拒绝旧目标。不填时只核对场景名、行、时窗和部分原文等关系。
3. 填写 `targets` 与 `never`，后者列出禁止向本人展示的正文片段。每个目标使用独立 `id`，`row` 从 1 起算，`earliest` 等于该行时刻，`latest` 是允许收件的最晚相对时刻。邮件和进程目标分别写 `kind` 为 `mail`、`process`，`body` 取对应行的独有文字片段。乘法题填 `kind=owner`、`action=math`、答案 `value`，`seq` 按本人 `owner` 与 `once` 输入合计从 1 起算。
4. 运行 `--input my.json --target my.target.json`。检查实收和每项目标。出题人负责答案和时窗的正确性。可只改一项目标答案复算，检查新判据能否指出错误。

原判据见 [score.py](score.py) 的 `matches` 和 `score`。正文按片段匹配，数学题按答复序号和固定格式匹配，仪表判据含“格”，重复正文和任意单位的泛化能力有限。目标内容不会传给替身。

## 接入自己的服务

安装后也可在同一隔离解释器中用 `runpy.run_path("measurements/portable/run.py")["evaluate"]` 取得函数，传入解析好的 `scene`、可选 `target`，以及关键字 `method`、`slots`、`provider`。每次对照建议使用新的无状态服务对象。命令行不会加载外部服务。

只在已获授权时接入自己的服务。服务对象需声明布尔属性 `real`，可调用且支持选定的并发数。它接收一个 `job`，返回 `eventlab.model.Reply`。普通答题看 `job.messages()`。事件投票还要遵循 `job.response_schema()`，按编号逐项答“是”或“否”，返回完整的 JSON 对象。成功回复指定 `finish_reason="stop"`。只在确有真实用量时标注 `real=True` 并传 `usage=(输入数, 输出数)`。调用方负责服务权限、超时和数据范围。替换服务会改变对照条件，外部返回值未经独立审计。

本工具复用同版的来源绑定、权限检查和对照策略。[score.py](score.py) 仅将 `WHEEL` 更新为配套 dev36 安装包摘要，逐项匹配、计时和判分规则保持不变。这里只核对单次实收，不汇总其他场景，也不代替真实模型同场测量。
