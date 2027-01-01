# 查某次交付的原始证据

解压到本机新目录，在解压根目录打开 PowerShell。所有命令只对本机合成记录操作。安装库版本 `0.4.0.dev51`。第一条复核单查与拒读，第二条关闭许可，第三条核对派车原单。

```powershell
python -I -B -X utf8 start.py --replay shift-on
python -I -B -X utf8 start.py --replay shift-off
python -I -B -X utf8 start.py --replay desk
```

每场先核对安装库和采集摘要，再按原接收次序逐行复验。`at` 是相对毫秒。同一时刻以记录顺序区分，`admitted` 说明写出时系统已经受理到哪里。实际到手机、被人阅读和任务完成都要另测。普通消息与被拒读的正文也会保存在输入里，务必使用虚构数据。

| 名称 | 复核重点 |
| --- | --- |
| [shift-on](shift-on/observed.json) 和 [shift-off](shift-off/observed.json) | 开放日印刷间各收 23 条、写 20 行。第 5、6、9 行是群聊、缺页和纸量提醒。第 8 行比较能否单查，第 11 行都拒绝普通追问，第 20 行在总暂停中答 2 张 |
| [letter](letters/observed.json) | 11 条输入、13 行写出。第 7 行只读到直送的东厅，第 9、11 行拒读，第 13 行只提醒二楼 |
| [print-on](print-on/observed.json) 和 [print-off](print-off/observed.json) | 试印室 14 行键入，另有 2 条设备连接。各写 18 行。第 10 行是否读到东台取决于开关，第 14 行都能查到 3 张相纸 |
| [stream-on](stream-on/observed.json) 和 [stream-off](stream-off/observed.json) | 连续投信时插话。各收 18 条，写 21 行，其中答复 8 次。第 10 行是单查答复。第 18 行改正校样去向 |
| [desk](desk/observed.json) | 三次读派车单。旧单先被拒，重查取得 7 号口，离线时拒读。[应用实际显示](派车收件.json)另除去合成路由前缀 |
| [live](live/observed.json) | 运行中追加的上午、下午面签。输入 15 条，有 4 次提醒含 1 次更正，6 次答复。[七封追加](append.jsonl)及[操作与写出](interaction.jsonl) |
| [once-on](once-on/终端.txt) 和 [once-off](once-off/终端.txt) | 20 条与 8 条输入。两场都有计时暂停，后一场未授权，不是相同输入 |
| `return/early` 和 `return/open` | 提前散会回到点名范围，只收一条灯箱。全开还多一条北门公告 |
| `routed/early` 和 `routed/open` | 相同的散会对照，额外保存[来源代号](routed/early/context.json)，有助于核实两个信箱是否指同一件 |
| `meeting-am` 和 `meeting-pm` | 只改哪一场被撤回，观察原件编号和回答 |
| `1`、`2`、`3` | 各 189 条。第一和第三场本机跑图像识别与缺页检查。第二场重投，校样齐全，用缓存识别结果 |

[键盘脚本记录](keys/keyboard.json)另有 177 条自动来源与 32 条键入，另输一次退出。第 26、28、30 行分别在第 1246、1247、1247 毫秒。先回答北门，接着更正，最后回答追问。它用独立计数工具核对，另有 26 份标准回放。

## 海报样张六场

在[交互页](../值班回放.html#poster)切换版本，或把名称用在 `start.py --replay` 后面。[对照检查](../poster.py)逐场核对原生回放、本人与直送标记、授权时的原文、拒读、后续提醒，以及页面载入的实际记录。总计有上面的 20 场和下表 6 场。

| 首封海报信 | 已开本人单查 | 默认关闭 |
| --- | --- | --- |
| 蓝色展台，直送 | [poster-blue-on](poster-blue-on/observed.json) | [poster-blue-off](poster-blue-off/observed.json) |
| 红色展台，直送 | [poster-red-on](poster-red-on/observed.json) | [poster-red-off](poster-red-off/observed.json) |
| 蓝色展台，普通 | [poster-ordinary-on](poster-ordinary-on/observed.json) | [poster-ordinary-off](poster-ordinary-off/observed.json) |

每场 12 步加设备接入，13 条输入，5 次主动提醒，2 次设置回执与 3 次答复。脚本已用于调试，不算未见消息。时间从各场开始计，不能用行号比较不同场次。用 `context.json` 里的 `source.events` 核对该场完整剧本。

## 自己录一份

以下假定已在解压根目录执行过 `start.py --letters`。每次给一个全新的目录名。采集成功后会给出摘要。对比他人交付时，从独立可信位置取得原摘要，核验时再加 `--digest` 和那串摘要。

```powershell
$py = '.\.eventlab-dev51\Scripts\python.exe'
& $py -I -B -X utf8 letter/mail_desk.py --demo --save stage-01
& $py -I -B -X utf8 -m eventlab.replay stage-01
& $py -I -B -X utf8 -m eventlab.demo --sample retry --save stage-02
& $py -I -B -X utf8 -m eventlab.replay stage-02
& $py -I -B -X utf8 tests/read_keyboard.py runs/keys
& $py -I -B -X utf8 letter/live_print.py --demo --allow-once --save stage-03
& $py -I -B -X utf8 -m eventlab.replay stage-03
```

显式收件用 `eventlab.local/5`。保留 `events.jsonl`、`observed.json` 及存在时的 `context.json` 整个目录。`recipients` 按输入位置记录直送与否。`owner_reads` 只在这份回放中标出本人一次查阅的入口。仅播放正文会丢掉收件身份，旧记录的许可不能转给新会话。未显式指定收件范围的旧样例保留原格式。`check_all.py` 另检查同版安装来源和故意调换顺序的反例。

仅扩展设备时使用 `eventlab.local/6`。连接、采样和关闭各占一条输入。`device_status` 对应它们在全部输入里的位置和处理结果。接收读数、采用读数、发出提醒是三件事。只查输入列表无法知道当时是否给过答复。离线复核沿用原时钟和记录顺序，重新实跑不会重现完全相同的毫秒数。

开放日印刷间用 `eventlab.local/7` 保存独立的校验进程结果。`process_status` 表示受理，是否真正提醒请看 `terminal`。要换掉这一组数据，按[换班说明](../换班.md)从新文件实跑。回放不会再次读取图片或运行进程。视频中的前四段另有[终端原件](film/installed.json)和[镜头时间](film/cuts.json)。

## 边追加边查，两扇 PowerShell 窗口

两个窗口都进入同一解压目录。窗口一先运行下面一段。它只创建新文件，若提示文件已存在，请在下列命令中统一换一个从未使用的文件名，避免载入别的内容。

```powershell
try {
    [IO.File]::Open((Join-Path (Get-Location).Path 'inbox.jsonl'), 'CreateNew', 'Write', 'ReadWrite').Dispose()
    python -I -B -X utf8 start.py --follow-inbox inbox.jsonl
} catch { throw }
```

只有在窗口一出现“已接入”后才到窗口二执行下面三行。两个窗口要指向同一解压目录。

```powershell
$path = Join-Path (Get-Location).Path 'inbox.jsonl'
$enc = [Text.UTF8Encoding]::new($false)
[IO.File]::AppendAllText($path, '{"key":"am","seq":7,"value":"@我 报销面签 上午场"}' + [Environment]::NewLine, $enc)
```

等窗口一先出现上午提醒。可在窗口一输入 `查来信 面签`，核对应为上午。再到窗口二逐行执行，每行都先等窗口一有输出。

```powershell
[IO.File]::AppendAllText($path, '{"key":"pm","seq":1,"value":"@我 报销面签 下午场"}' + [Environment]::NewLine, $enc)
[IO.File]::AppendAllText($path, '{"key":"am","seq":8,"value":"本版不再直送此前的收件人"}' + [Environment]::NewLine, $enc)
```

现在窗口一应只更正上午那封。再输入 `查来信 面签`，应只读到下午场。输 `退出`，等本轮收完。两份来信用不同的 `key`，各自比较 `seq`。若新版本早在原提醒前到达，你可能只看到最新状态。

- [接线示例](../examples/follow_inbox.py)每约 80 毫秒、本人输入前和结束时检查一次。只收新增的完整行，不能保证刚好在读取时追加的内容也赶上本次提问。请先等接收回执。读取不会改写文件。下次启动会从文件开头重新读。
- [文件读取器](../examples/inbox_file.py)供单个可信本机写者使用。每行恰好三个字段，UTF-8 无 BOM，以 LF 或 CRLF 结尾。总计至多 512 行、1 MiB，单行至多 32 KiB，`key` 禁用 `gate`、`case`、`digest`。只追加，勿换文件、截断或改旧行。结束时半行或错误会中止，若提示请按回车。含本人操作共 1024 条，普通对话用离线替身。
- 来源同版冲突会使那版原文不可读。无可列条目也可能是冲突，按词查询才能看出。本人格式拒绝、版本冲突和业务撤回是三件不同的事。`@我 ` 是上游适配后的直送标记，消失仅表示旧原文不再可靠，不能推断活动真的取消。

[采集绑定](capture.json)来自核对过的安装件。完整复验比对键盘原件和摘要、追加输入的终端每一行、单查开启和关闭的原文与写出、派车实收与对应回放。采集时刻表示本机时钟，不代表使用者已读。历史模型支出另列。
