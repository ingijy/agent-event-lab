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

[下载 dev38 开发包](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev38-SDK.zip) · [接入第一条来源](assistant/dev38/framework/接好第一条.md) · [浏览源码](assistant/dev38/eventlab) · [回归测试](assistant/dev38/tests)

[新版开发说明](assistant/dev38/先读我.md)介绍如何换来源、查一项待办、分开查阅与推送许可，以及让已就绪的急件不等普通合并。源码目录可直接运行 `python -B -X utf8 -m unittest discover -s tests`，少数接口测试使用本机临时回环服务。要用安装件请按开发包说明在新目录解压并安装。两版不要混装，开发版没有继承旧版的验收和成本成绩。

**边界**　dev36 修订一提供整包试用、标准回放、测试、演示、录屏、计量和实验记录。dev38 供开发试接。新接入的样衣室已经能按授权明确查件，但自由提问尺寸时仍会只给菜单。多行提问也会被单行输入接口拒绝。上述是工程合成实验，并未取得正式独立评测结论，不能推算真人长期采用或相对成熟助手的收益。

[文件摘要](assistant/SHA256SUMS) · [此前的预研与复算](https://github.com/ingijy/agent-event-lab/tree/72990700a428913ac52cb4f30364dabbe1b4cf58) · [各阶段贡献与局限](assistant/dev36r1/来源与贡献.md)

项目负责人提出需求、定下目标并做取舍，工程 AI 协助完成实现、合成素材、验证与文档。个人手写代码和外部评审贡献只按已有证据说明。本分支供工程预览。
