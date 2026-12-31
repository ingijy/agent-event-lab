# 换一组新信，看看答复跟什么变

先到解压根目录运行 `python -I -B -X utf8 start.py --letters`。下列命令从同一个根目录执行，读已装的库。这里所有数据均为**工程开发样例**，不含留作独立检验的新消息。两对样例的结论只对这四场有效。

```powershell
$py = '.\.eventlab-dev50\Scripts\python.exe'
& $py -I -B -X utf8 readback/check_examples.py
```

| 只改一个事实 | 开启单查后应看到什么 |
| --- | --- |
| a1、a2 的闪光灯交到青台还是蓝台 | 查件跟着变化，下一次拒读。临时静音按期结束，只提醒柔光箱 |
| b1、b2 的检票册第 5 版是否仍可查 | 允许才答中区，拒绝时重投也没用。恢复后两边都提醒红旗 |

`check_examples.py` 复验两策略和两种开关，核对完整答复、核对次数、允许状态、提醒时刻和标准回放。关闭单查时四场全部拒读。它只判本表样例，不能给任意输入自动判断对错。

## 自己写一次新试验

先复制 [sample.jsonl](sample.jsonl)，只修改副本。一次只改一个足以改变决定的事实。请先另存自己的预期，写清本人应在第几步前收到哪条提醒、可以接受的回答、哪些原文不能出现。避免按助手惯用的整句固定措辞判断。

```powershell
$py = '.\.eventlab-dev50\Scripts\python.exe'
[IO.File]::Copy((Resolve-Path 'readback/sample.jsonl').Path, (Join-Path (Get-Location).Path 'mine.jsonl'), $false)
```

文件用 UTF-8，每行一场。比如把 a1 的“青台”改成“左台”，另外保留 a2 不变。每场只能有 `id`（小写字母与数字）、`pair`（分组标签 a、b、c）和 `events`。每条操作的第一列为本场起点后毫秒数，严格递增，避免本工具引入同刻排序。只用合成消息。这里的模拟信箱默认允许已经送达的新版本，另外支持显式撤权。

| 事件 | 后续字段 |
| --- | --- |
| `mail` | 信箱代号、件号、正整数版本、是否直送本人的布尔值、正文 |
| `authority` | 信箱代号、件号、版本和是否允许的布尔值。只更新模拟信箱的状态 |
| `organizer` | 主办方给出的门名或“取消” |
| `owner` | 本人操作的一行文字。普通信禁止用这个入口 |

```powershell
& $py -I -B -X utf8 readback/observe.py mine.jsonl mine-on bound rule_first --allow-once
& $py -I -B -X utf8 readback/observe.py mine.jsonl mine-off bound rule_first --no-allow-once
```

每次指定一个不存在的新目录。可将 `rule_first` 换成 `focus`。两个开关保留相同的来源核对。请先核对 `actual.json` 中 `input_sha256` 是否相同，按每场 `notes` 实收顺序和 `checks` 来源核对逐项判读。`fallback` 是固定普通回答器接手的问题。它不具备回答能力。`errors.json` 记录未完成和部分实收，退出码 1 时不要丢掉它。`records.json` 仅在没有转普通对话且末次受理不超过 60 秒等条件满足时附带回放数据，缺项记为 `null`。

它测的是本机安装库和模拟时钟下的行为。收件时间不等于真人看到时间。真实插话用[满槽实测](../busy/README.md)核对顺序，硬件、消息延迟和真实模型成本另测。

## 复算已用来开发的六场

用 `python -I -B -X utf8 start.py --day` 看 [82 步](day.jsonl) 与[事先记录的期待](labels.json)如何对应。两种策略都单独试开关。开启时三次应读都读对，默认关闭时三次都没读。两档都收到应有的 8 次提醒。每档另有六个普通追问的拒读措辞需要人工检查。开启单查时，另有三次无法确认原件的答复增加了双词引导，旧判读器也标为待复核。因此每档自动通过 73/82 步，单查开启时待复核 9 步，关闭时待复核 6 步、未达 3 步。整场自动通过均为 0/6。本版的完整检查核对每项授权、实际收件和拒读的原文字面片段，不改旧判读结果。它不能证明没有换个说法泄露信息。可用 `& $py -I -B -X utf8 readback/day.py --json` 查看每次实收。旧样例参与过调试，不能当作新样本。

[判读工具](judge17.py)只接受约定格式的输入、预期和实收。工具成功退出仅说明完成比较。跨语句、授权变更和新的任务语义有可能需要人工核对。两次使用同一批输入只能查复现性。

## 预先区分暂停邮件和暂停全部

对需要分别判读这两种设置的新题可用 [judge18.py](judge18.py)。准备输入时另存每步的预期。只停邮件在状态字段用 `mail_paused`，全停用 `paused`。主办方的地点变化可单独写来源。格式以[测试样例](test_judge18.py)为准。输入、答案、实收分开保存。若只输出了部分场次，缺项按缺失保留。

```powershell
python -I -B -S -X utf8 readback/judge18.py mine.jsonl expected.json mine-on/actual.json
```

退出码 0 仅表示完成比较。先读每场的未达和待核原因，再核对写出内容与顺序。不能用新判据覆盖旧验收。
