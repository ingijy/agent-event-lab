# 喂食器还剩多少粮？

同一句话问两次。第 109 毫秒应答 **18 克**，第 110 毫秒应答 **当前读数未知**。读数在第 10 毫秒采样，第 20 毫秒才到，有效期从采样起算 100 毫秒。

## 从试用包根目录运行

首次使用请用 Python 3.10 或更高版本运行 `python -I -B -X utf8 start.py`。已有本包环境就跳过。以下用 Windows PowerShell。每次新建工作目录，原包文件不动。完整原文会落盘，只用本机合成数据。

```powershell
$py = './.eventlab-dev52/Scripts/python.exe'
$job = New-Item -ItemType Directory -Path "feed-$(New-Guid)"
$src = 'meters/feeder'
$files = 'meters/check.py', "$src/inputs.json", "$src/expected.json"
Copy-Item -LiteralPath $files -Destination $job

$out = "$job/run"
& $py -I -B -X utf8 "$job/check.py" --input
& $py -I -B -X utf8 meters/observe.py "$job/inputs.json" $out
$file = "$out/observed.json"
$sample = (Get-Content $file -Raw -Encoding UTF8 | ConvertFrom-Json).runs.feeder
$sample.received | ForEach-Object { "$($_[1]) ms  $($_[5])" }
& $py -I -B -X utf8 -m eventlab.replay "$out/case-0001" --digest $sample.replay.digest
& $py -I -B -X utf8 "$job/check.py" --compare $file
```

## 核对结果

- **6 行只回放 5 行。** `offers` 显示 501 克超过上限 500 克，入口就拒绝了。另有 64 克在第 70 毫秒到达，却标着第 75 毫秒采样。它进了队列，`sample_status` 记为 `future`，没有替换 18 克。
- **发出和实收应各吻合 3/3。** 第 50 毫秒先收到一次低值提醒，随后是两次答复。实收指模拟时钟下的内存写入，已略去问题回显。没有连接硬件或调用模型。

## 换输入或排错

在 `$job` 中改两份副本。把 `$out` 换成未用过的路径，如 `"$job/run2"`，从 `--input` 那行重跑。

- [输入](feeder/inputs.json)中的 `sample` 行依次写到达毫秒、操作、设备代号、连接代数、序号、采样毫秒、数值。
- [预期](feeder/expected.json)每行填起止毫秒、类别、设备代号和读数。读数写成 `[采样毫秒, 数值, 单位]`，明确未知用 `null`。

- 找不到 `eventlab` 时检查 `$py` 是否指向本包环境。提示输入摘要不一致时，确认运行的是工作目录中的 `check.py`。它固定读同目录的两份 JSON，输入连换行也要与采集时一致。
- 回放通过仍有差异时，对照 `received` 和预期时间。例如仅在采集命令末尾加 `--merge-ms 0`，关闭默认的 30 毫秒合并。提醒会提前到第 20 毫秒。回放仍能复现，按原预期发出和实收各只吻合 2/3。

## 设置回执也可以事先写入预期

新题可在预期中加入 `[起始毫秒,截止毫秒,"control",输入行号,"回执原文"]`。行号从 1 开始，指向 `ask` 或 `set` 的原始行。若某句 `ask` 实际要求更改设置，在运行前声明为 `control`，就不再要求它另外返回读数。工具会核对来源、窗口及实际回执。用[测试](test_control.py)看正反例。旧结果保留原预期。
