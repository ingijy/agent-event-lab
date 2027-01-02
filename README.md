# Agent Event Lab

**低并发模型下的事件驱动 Personal Agent 框架与高频信号处理**

[试用 dev54](https://github.com/ingijy/agent-event-lab/raw/40501cea226ca47c4d28084f8d41add09286e658/assistant/AgentEventLab-dev54.zip) · [架构](docs/architecture.md) · [版本对照](benchmarks/README.md) · [研发历程](docs/research-log.md) · [路线图](docs/roadmap.md)

个人助手同时接收办公消息、本机进程状态和外部设备信号。当模型只能并行处理一两个请求时，哪些变化可以直接处理，哪些需要模型判断？用户临时修改要求后，队列里的提醒又该如何更新？

本项目提供可替换来源与模型的 Python 原型，以及按实际收件记录计分的回放工具。**当前为工程预研，仅建议使用合成数据。**

## 运行路径

```mermaid
flowchart TD
  A[消息 · 进程 · 外部信标] --> B[统一事件流]
  B --> C[核对身份、权限和状态变化]
  U[用户对话与设置] --> C
  C --> D[本地过滤、合并与路由]
  D --> E[提醒与更正]
  D --> F[模型队列 · 问答与摘要]
  F --> E
  E --> G[接收回执与回放评分]
```

[接入开发](https://github.com/ingijy/agent-event-lab/blob/40501cea226ca47c4d28084f8d41add09286e658/assistant/dev54/开发试用.md) · [状态读取与写出检查](https://github.com/ingijy/agent-event-lab/blob/40501cea226ca47c4d28084f8d41add09286e658/assistant/dev54/authority/README.md) · [完整实验报告](https://github.com/ingijy/agent-event-lab/blob/40501cea226ca47c4d28084f8d41add09286e658/assistant/dev54/comparison/REPORT.md)

## 快速开始

将 [dev54 离线包](https://github.com/ingijy/agent-event-lab/raw/40501cea226ca47c4d28084f8d41add09286e658/assistant/AgentEventLab-dev54.zip) 解压到空目录，在含 `start.py` 的目录运行。推荐 Python 3.12，需 pip 和 venv。首次从包内安装，无需模型、密钥或网络。[校验值](https://github.com/ingijy/agent-event-lab/blob/40501cea226ca47c4d28084f8d41add09286e658/assistant/SHA256SUMS)

```sh
python -I -B -X utf8 start.py --trial
python -I -B -S -X utf8 comparison/verify_live.py
```

第一条运行三源演示，办公来信和外部信标为模拟输入，本机进程实际运行。第二条从历史模型输出复算指标。想交互修改关注规则，可运行 `python -I -B -X utf8 start.py --desk`。

> **版本说明**　[dev54 源码及记录](https://github.com/ingijy/agent-event-lab/tree/40501cea226ca47c4d28084f8d41add09286e658/assistant/dev54) 固定在工程分支的已发布快照。当前主分支根目录仍保留 [dev39 源码与复现实验](docs/results.md)，直接克隆后运行根目录脚本得到的是历史版。

## 在同一批输入上，进步了吗？

**dev52 修订一 → dev54，核心指标持平。** 八场公开合成回放，Llama 3.1 8B，并发 1 和 2 分别计算。下列结果在两版、两档均相同。

| 每档八场 | 简单规则 | 当前策略 focus |
|---|---:|---:|
| 按时收到 / 应收到 | 34 / 57 | 57 / 57 |
| 多余推送 | 18 | 40 |
| 前台操作按时正确 | 23 / 25 | 23 / 25 |
| 任务 Token | 1,154 | 1,154 |
| 质量与成本同时达标 | 2 / 8 | 2 / 8 |

同等用量下，focus 多按时送达 23 条，也多发了 22 条。两种策略都只用模型处理对话。相对逐条调用的 69,805 Token，任务总量下降 98.35%（预热另计），单封场景仅下降 67.66%。本地写出不代表用户已读。每档每路线跑一次，尚无独立泛化结论。

[复算两版差异](benchmarks/README.md) · [局部改进与反例](docs/research-log.md) · [下一步验证](docs/roadmap.md)

---

[AIHT 2027 · 5.1](https://modelscope.cn/active/AIHT2027) · [Linger 调度参考](https://github.com/simplexai-labs/linger/blob/main/docs/model-scheduling.md) · [早期实验约定](PROTOCOL.md)

独立预研。负责人提出问题、确定验收与取舍，AI 协助实现、实验、复核与文档。暂未获得赛事验收。
