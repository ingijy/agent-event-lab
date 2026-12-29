# Agent Event Lab · 个人事件助手

办公消息、本机任务和设备读数一起到来时，你可以问“现在轮到我做什么？”，或者让助手只为急件打断你。来源更新、改派或收回授权后，助手会在送达前核对当前状态。部分自然问法仍需按菜单明确选择。

**先试完整版本**　[下载 dev36 修订一](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev36r1.zip) · [阅读上手说明](assistant/dev36r1/README.md) · [看值班录屏](assistant/dev36r1/值班试用与回放.mp4) · [看分场成本与失败](assistant/dev36r1/measurements/README.md)

把压缩包解到新的可写目录。在有 `start.py` 的目录打开 PowerShell，使用带 venv 和 pip 的 Python 3.10 或 3.12。首条命令会在当前目录创建隔离环境，使用随包安装件。默认离线，输入均为合成内容。

```powershell
python -I -B -X utf8 start.py --work --data framework/two_locations.json
```

1. 第一批提交后，问“冲压次数是多少？”，接着选“西机”。应看到最近上报的 52。
2. 输入“查看待办”，这时只是知会。输入“下一批”后改由你复核铅封，再看待办和“查读数 M2”。西机这次应为 63。
3. 输入“退出”。用 `python -I -B -X utf8 start.py --measure` 离线复算原始收件和用量。用 `python -I -B -X utf8 start.py --verify` 做整包复验。

## 给接入者

[下载 dev39 开发包](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev39-SDK.zip) · [安装说明](assistant/dev39/先读我.md) · [试暂停后的更正](assistant/dev39/framework/恢复提醒.md) · [源码](assistant/dev39/eventlab) · [回归测试](assistant/dev39/tests)

新开发包能更正暂停前已经送到、恢复时已确认失效的旧指示。多行提问也能作为同一任务提交。用开发包的随附安装件在新目录独立安装。源码测试可在 `assistant/dev39` 下执行 `python -B -X utf8 -m unittest discover -s tests`，涉及接口的测试使用本机临时回环服务。需要旧开发包可[从这里取 dev38](assistant/AgentEventLab-dev38-SDK.zip)。不同版本请分开安装。

**请先用合成数据。** [换批结果与失败](assistant/dev39/evidence/README.md)显示，剧团交接原来漏掉的三个旧号都得到更正，另一组改口仍是 0/3。有些用户无权查看的告警阈值会被当成公开设置。不要接入需要保密的阈值。四场满席实测的查读数和急件都及时，日常改口没生效，整体未通过。在 `assistant/dev39/evidence` 运行 `python -I -B -S -X utf8 score.py` 可离线复算，包括失败。

dev36 修订一是前一份整包预览，含标准回放、演示、录屏和分场计量。它也存在恢复收件的已知缺口。dev39 是单独的工程测试版，不沿用旧版的演示、评测或成本数字。没有正式验收结论，也没有测得相对成熟助手的真实收益。

[文件摘要](assistant/SHA256SUMS) · [此前的预研与复算](https://github.com/ingijy/agent-event-lab/tree/72990700a428913ac52cb4f30364dabbe1b4cf58) · [各阶段贡献与局限](assistant/dev36r1/来源与贡献.md)

项目负责人提出需求、定下目标并做取舍，工程 AI 协助完成实现、合成素材、验证与文档。个人手写代码和外部评审贡献只按已有证据说明。本分支供工程预览。
