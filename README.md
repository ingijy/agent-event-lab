# Agent Event Lab

助手开始写提醒时，日历上的集合地点还是南门。交付前，主办方改成了北门。用户正在问路。旧提醒、正在生成的答复和新公告，哪一条应该到达用户？

这是一个可独立运行的个人智能体事件回放实验。它把三个时刻分开记录，分别是信息到达、占用模型和最终发出。它可以检查同一组输入在不同并发上限、调度策略和用户设置下的结果。

**预研 02–04 · 可试用**　已有离线模拟和可选本机推理接口。没有大模型实测成绩，尚未验证 80% Token 降幅。项目独立开展，与赛事和上游无官方隶属关系。

## 两分钟开始

下载本分支的 [ZIP](https://github.com/ingijy/agent-event-lab/archive/refs/heads/research/event-replay.zip)，解压后在项目根目录运行。需要 Python 3.10 或以上，离线回放只用标准库。Windows 可以把 `python` 换成 `py`。

```sh
python -m eventlab gallery
```

双击生成的 `eventlab.html`，不用起服务器。默认比较跨来源版本号引发的错误和混合调度。拖动“更正时刻”，试试把更正放在回复完成前后。再到页面下方，把同一条请求放进 5,000 条群聊中。页面不上传试用反馈。

| 想做的事 | 命令 |
| --- | --- |
| 比较同一条输入流上的 9 种策略 | `python -m eventlab compare` |
| 只看临时改规则和提醒记录 | `python -m eventlab run --method hybrid` |
| 加入一条临时用户规则 | `python -m eventlab run --scene day --inject "0:接下来1秒，暂停所有提醒"` |
| 测试 2 个模型位置、单次占用 900 毫秒 | `python -m eventlab compare --slots 2 --service 900` |
| 重新识别样例截图，需 Tesseract 英文数据 | `python -m eventlab compare --ocr` |
| 输出完整参数组合及失败明细 | `python -m eventlab sweep --out grid.json` |
| 复现时序与断联问题 | `python -m eventlab.probes` |
| 检查群聊里的隐蔽请求 | `python -m eventlab.pressure` |
| 运行两套测试和全部预研实验 | `python verify.py` |

已有同名输出时，请通过 `--out` 指定新文件。另可用 `python -m pip install .` 安装为本地命令 `eventlab`。输入格式、模型接口和计量说明见[运行手册](notes/run.md)。

## 三个结果，三个限制

1. **发之前再检查一次。** 在同一组 606 种时间组合中，直接沿用提问时的状态会有 280 次答非当前所问。交付前比较最新状态后，错误为 0。这里检验的是单一问路场景的结构化答复。
2. **不要只比调用次数。** 5,000 条合成群聊里藏一条直接提及。固定窗口和混合策略都用了 3 次模拟请求，输入正文相差超过两个数量级。后者依靠局部规则和抽样，若不告诉它用户负责演示，3 条只提职责的请求全部漏报。
3. **快一点也有代价。** 288 组参数下，固定窗口的模型首段更快，混合策略按时送达的提醒更多。让两类明确授权的通知跳过模型又能减少迟报，但短暂波动也会直接打扰用户。增加观察期时还要区分持续异常与设备断联。

所有数据来自公开合成样例，模型服务时间为设定值。模型首段、最终完整回复和主动提醒是不同指标。参见[实验结果、失败分布与局限](notes/results.md)。

## 项目导航

- [原始研究问题及协作阶段](PROTOCOL.md) · [AI 协作与交接](AGENTS.md)
- [预研 01 的 9 个案例](study/) · [预研 02 的工作记录](notes/02.md) · [预研 03 的直达对照](notes/03.md) · [预研 04 的压力测试](notes/04.md)
- [信号适配](eventlab/feeds.py) · [事件与状态](eventlab/domain.py) · [调度与发送](eventlab/runtime.py) · [模型接口](eventlab/model.py) · [独立评分](eventlab/scoring.py)
- [开发与接手清单](notes/handoff.md) · [测试](tests/)

研究问题参考[魔搭 AI 公开赛 2027 课题 5.1](https://yinchao-ms-aiht2027.ms.show/5.1.html)及 [Linger 模型调度文档](https://github.com/simplexai-labs/linger/blob/main/docs/model-scheduling.md)。代码和文档使用了 AI 辅助。当前分支未选定开源许可证。
