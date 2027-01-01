# 自己换一批消息

如果没有可靠的经办人字段，可在本机[按来源和原词关注](关注.md)。下文先试有明确参与和签署记录的事项。

在试用包根目录运行以下命令。桌面默认离线。第一次启动会创建本地 Python 环境。

```powershell
python -I -B -X utf8 start.py --work --allow-once
```

依次输入“查看待办”“下一批”“上一条”。先等前置材料，后收到东门借用单。再输入“下一批”。本人已签署，助手会收回这条提醒。电量提示仍可单独出现。再“下一批”会出现新的南门借用单。输入“/停”，看到已暂停后输入“只查一次来信 南门”。再输入“查看待办”，不能继续读取。输入“/开”可重新开启。最后一批撤回前置材料，用旧 R 号也不能再打开。每一步等收件后再试，连续提交时应以最新资料和授权为准。输入“退出”离开。

## 只改数据

[样本](sample.json)中有三种来源。可以复制到本机新文件，改变签过字的人、某次读数或记录状态。保持标题不变，只交换 signed 中的人，再看同一问题会不会得到不同结果。新文件可放在试用包外。只用合成数据。第一批自动提交，以后每次输入“下一批”提交一组。

```powershell
Copy-Item -LiteralPath .\framework\sample.json -Destination .\mine.json
python -I -B -X utf8 start.py --work --data .\mine.json
python -I -B -X utf8 start.py --work --data .\mine.json --route refresh
```

文件至多 1 MB，包含 person、feeds、watches、lead_ms 和 batches。每批用 source 和 key 唯一标识一行 row，同行变化须升版本。事实入口只接记录，不能发本人命令。入口脚本对合成记录内的主体开放示例用途。真实业务须在宿主里单独核对每条记录的每种权限。不能把别人发来的文件或消息接到本人的键盘流。

## 写自己的接入

看[接入说明](接入.md)、[第一条程序](first.py)和[包外接线](bridge.py)。接线示例只做字段转换、信任范围和订阅。核心在 [Feed](../source/eventlab/facts.py)、[EventHub](../source/eventlab/hub.py) 和 [Session](../source/eventlab/session.py)。接入需要稳定身份、来源、件号和递增版本。对没有业务关系的任意正文，不能承诺识别该谁处理。

若已有可信任的本机兼容模型，可用 `--work --model 模型名 --port 11434 --slots 1`。只在已配置的本机端点试合成话语。未识别的本人问法将交给模型建议操作。程序不会自动下载模型。模型给出选择不能代替本人点选。已有的普通问答和忙时改口分别见[主入口](../README.md)。

## 复算

以下命令从已安装的虚拟环境运行。单独指定输出时要用尚不存在的文件或目录。可以改 seed。测试覆盖结构化条件和授权，不能替代盲评。

```powershell
.\.eventlab-dev51\Scripts\python.exe -I -B -X utf8 framework\check.py
.\.eventlab-dev51\Scripts\python.exe -I -B -X utf8 framework\permutations.py new-rows.json --seed sample-7
.\.eventlab-dev51\Scripts\python.exe -I -B -X utf8 framework\exercise.py new-receipts
```

第三行运行[归档案例](判据.md)的两人两入口和两档并发配置。会生成 receipts.json 与标准回放。使用随附的虚构用户操作和[原始合成输入](changes.jsonl)，不可替换成陌生人的用户命令。不要混淆两个入口，desk.py 只把键盘视为本人。exercise.py 是受控试验，生成成功只说明采集完成。实际效果按实收另核。
