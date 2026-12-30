# Agent Event Lab

个人 AI 助手发出一条提醒后，事情还会变。**它能记得你收到过什么，及时告诉你哪条已经作废吗？**

[下载源码](https://github.com/ingijy/agent-event-lab/archive/refs/heads/main.zip)　·　[研发历程](docs/research-log.md)　·　[系统架构](docs/architecture.md)　·　[实验与复现](docs/results.md)　·　[下一步](docs/roadmap.md)

![剧团字幕交接记录。暂停期间 R1 改派，R2 撤回，R3 撤去查阅权，R4 仍有效。恢复时 dev38 漏了三条更正，dev39 逐条更正并保留 R4。](docs/receipts.svg)

剧团的字幕校对员收到四条指示，排练时暂停了提醒。日场和晚场恰好有同名唱段，连各自系统里的件号都相同。等校对员回来，只给他一张最新清单，他怎么知道手里哪几条旧指示不能继续照做？

[这次回放](evidence/字幕预设.md)中，助手按**本人实际收到的编号**更正了三条旧指示。三条来自同一次交接。换到古籍校勘，用户答复后再改口的三个请求仍全部失败。[逐条核对结果与退步](evidence/README.md)

## 在本机看一次更正

下载并解压，在有 `pyproject.toml` 的目录打开终端。使用 Python 3.10 以上版本，以下操作仅用标准库、合成输入和本地文件，无需安装或密钥。

```sh
python -m framework.start
```

这段短演示自动走完两件事。蓝盒标签核对完成，白袋编号的查阅权被撤回。你会看到 **R1、R2 各收到一条更正**。最后再查 R2，助手只提示无法核实，不再显示白袋正文。

想亲自试试？[暂停后再恢复](framework/恢复提醒.md)　·　[接入两台模拟设备](framework/two_points.md)　·　[查看演示源码](framework/start.py)

## 消息变多，模型忙不过来时

```sh
python -m eventlab gallery
python -m eventlab compare
```

打开生成的 `eventlab.html`，拖动地点更正的时刻，再试着把一条求助放进 5,000 条消息里。第二条命令在相同输入上比较十种策略与对照。这里模拟处理时序，模型用量另看实测。

| 从哪个问题开始 | 证据 |
| --- | --- |
| 提醒数刚好对上，为什么还漏了 8 次求助？ | [值班回放 · 77 秒](https://github.com/ingijy/agent-event-lab/blob/72990700a428913ac52cb4f30364dabbe1b4cf58/duty/返修台值班-实测回放.mp4) |
| 少调用模型，在日常低频场景也能省八成吗？ | [dev36 修订一 · 分场账单](https://github.com/ingijy/agent-event-lab/blob/380a07ce78b42f26b270cda157fd1c314051b183/assistant/dev36r1/measurements/by-scene.md) |
| 模型忙时急件都送到了，四场为什么都没通过？ | [dev39 · 满载实验](evidence/README.md) |

**当前为 dev39 工程预览。** 接收器确认写出只能证明本机收到了消息。已知部分受限告警阈值仍会显示，请只用合成数据，勿接入保密设置或用于实际值班。[离线复算与缺失档案](docs/results.md)

---

[核心源码](eventlab/)　·　[测试](tests/)　·　[实验约定](PROTOCOL.md)　·　[分工与来源](https://github.com/ingijy/agent-event-lab/blob/380a07ce78b42f26b270cda157fd1c314051b183/assistant/dev36r1/来源与贡献.md)

独立研究项目，方向参考 [AIHT 2027 课题 5.1](https://yinchao-ms-aiht2027.ms.show/5.1.html) 和 [Linger 调度设计](https://github.com/simplexai-labs/linger/blob/main/docs/model-scheduling.md)。负责人确定目标和取舍，工程 AI 参与实现、实验、复核与文档整理。尚无正式赛事评测结论。
