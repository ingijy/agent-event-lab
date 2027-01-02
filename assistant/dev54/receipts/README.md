# 改派之后，用户实际收到了什么

在解压根目录运行 `python -I -B -X utf8 start.py --duties`。观察拼花任务交给别人后，旧编号是否失效。任务再交回时，先允许查询，后开放推送。用户应在允许推送时重新收到要求，接下来的权限刷新应保持安静。

## 复核本版

首次试用装好本地环境后，在解压根目录的 PowerShell 运行。第一条只演示一个事项。第二条完整复核收件、个人设置和短序列，并用本次实收展示指定事项。

```powershell
$py = ".\.eventlab-dev54\Scripts\python.exe"
& $py -I -B -X utf8 receipts/verify.py --show C7B03
& $py -I -B -X utf8 receipts/verify.py --show C7A04 --matrix
```

[索引](index.json)记录安装件、输入、历史版本和实收的摘要。本版 dev54 每次核验都用随包安装件重走指定路径。历史版本只按原件复算。两种入口的收件和计分必须逐条一致，合计时只算一次。

|核对内容|本版记录|如何理解|
|---|---|---|
|[改派与撤权](stories/criteria.md)|[通知](stories/dev54/notify.json)、[刷新](stories/dev54/refresh.json)、[逐步核对](stories/dev54/notify.grade.json)|12 段共 73 步。每段只跟踪一件事，间隔 220 个模拟毫秒。|
|[权限恢复](regression/criteria.md)|[两种入口](regression/dev54.json)|12 段共 61 步。|
|[短序列](matrix.py)|[计数、实收摘要与失败项](regression/matrix.json)|625 段共 2500 步。只在完整复核加上 `--matrix` 时重跑。|
|[个人预警设置](settings/original/criteria.md)|[默认](settings/dev54-standard/a-selected.json)、[双选项](settings/dev54-opt/a-selected.json)|两批各 24 句话，分别记录仅凭原话和允许按实收菜单补一次的结果。|

全部是已见的合成回归。核对成功表示本次结果与所附原件一致。判断完成率时还要看每组分母和失败项。模拟时钟不测机器速度。脚本不会访问真实信箱、设备或模型。

## 区分历史收件和对照

同一组改派题保留 [dev50](stories/dev50/notify.json)、[dev51 首包](stories/dev51-first/notify.json) 和 [dev51 修订包](stories/dev51/notify.json) 和 [dev52](stories/dev52/notify.json) 的原记录。另有[简单表](stories/table/table.json)只记上次实际送达的要求，每次完整核验都重算。它只处理一个事项，没有并发变化或写出失败。

设备设置保留[初始输入](settings/original/a.json)和[另一批](settings/original/b.json)。计分所用的 [A](settings/a.json) 和 [B](settings/b.json) 给查阅和撤销补了空值。模拟者只会在菜单里出现正确选项时回复，成绩不能说明真人也会选对。

## 试自己的合成消息

将[输入样例](stories/stories.json)复制到包外的“新输入”目录，在副本内修改消息，保留不同的段落编号。先采集到一个尚不存在的目录，再独立准备与输入对应的 [keys.json](stories/keys.json) 放入“新输入”并计分。比较简单表时换一个空路径，给两条命令末尾都加上 `table`。

```powershell
& $py -I -B -X utf8 receipts/history.py observe ..\新输入 ..\本次输出
& $py -I -B -X utf8 receipts/history.py evaluate ..\新输入 ..\本次输出
```

[判据](contract.py)根据业务标签和许可推导预期。[计分器](score_history.py)只识别随包的几种更正表达，换助手后要先核实标签和表达。
