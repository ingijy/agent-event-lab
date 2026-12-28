# Agent Event Lab

**一个事件驱动的个人 AI 助手原型，附带可复现的回放工具。** 当群消息、设备信号和用户指令同时到达，助手要在有限的模型并发下及时回答用户、送达急事，也要能撤下已经过时的提醒。

[看 77 秒值班回放](https://github.com/ingijy/agent-event-lab/blob/72990700a428913ac52cb4f30364dabbe1b4cf58/duty/返修台值班-实测回放.mp4) · [下载交互演示](https://github.com/ingijy/agent-event-lab/archive/3927f47b37f9482bab432d2225e7034af450f342.zip) · [查看原型代码](https://github.com/ingijy/agent-event-lab/tree/3927f47b37f9482bab432d2225e7034af450f342)

## 试一试，改口能不能赶上发送

用户问集合地点，助手正在写「南门」，主办方此时改到了北门。拖动演示里的「更正时刻」，观察消息到达、模型开始处理和答复真正发出这三个时刻怎样改变结果。再把一条求助放进 5,000 条群消息，看看哪些策略会漏掉它。

解压上面的**交互演示**，在解压后的项目根目录运行以下命令。需要 Python 3.10 或以上，Windows 可用 `py`。默认离线模拟，无需密钥。

```sh
python -m eventlab gallery
python -m eventlab compare
```

打开生成的 `eventlab.html` 交互回放。第二条命令在同一输入流上比较九种调度策略。演示和下方的模型实测分别固定在对应版本，`main` 保留最初的判断实验与复核入口。

## 怎么看助手有没有帮上忙

[返修台值班实验](https://github.com/ingijy/agent-event-lab/tree/72990700a428913ac52cb4f30364dabbe1b4cf58/duty)里，旧版策略应该提醒 70 次，实际也提醒了 70 次，却漏了 8 次求助。它把「谁方便来补位」漏掉了，又把「门牌装好了」当成了需要打扰人的事。逐条核对**收件人、内容和送达时间**，才能看出差别。

这组实验用合成事件和实际模型调用记录，送达以本地写入为准。可以[复算结果与用量](https://github.com/ingijy/agent-event-lab/tree/72990700a428913ac52cb4f30364dabbe1b4cf58)，也可以看[工单、问路和用户设置对照](https://github.com/ingijy/agent-event-lab/tree/5b2d390990ca94ff67245de9a4e81cbcc08d49b6)及[工单账单复核](review/README.md)。这些结果只适用于对应版本与输入，真实日常使用效果仍待验证。

<details>
<summary>复现 main 分支的 9 个合成案例，看看版本号为什么会误导助手</summary>

这组早期实验直接使用结构化事件，未调用模型或测量 Token 与响应时间。

### 跨来源更正

日历第 8 版写着「南门」。随后主办方在自己的系统发出第 1 号公告，改到北门。用户事先指定以核实过的主办方更正为准。

只比版本号的程序保留了南门。两个系统独立编号。「先后更新了什么」和「哪一方有权更正」需要分别判断。反过来，如果把每条晚到的消息都当成最新消息，延迟同步的旧日历也会让人走错门。

### 在 main 上复现

下载此仓库并解压，在根目录运行。只用 Python 标准库，已在 Python 3.12 上验证。Windows 也可把 `python` 换成 `py`。

```sh
python study/check.py
python -m unittest discover -s study -v
```

| 在提醒真正发出前采用的判断 | 4 对案例中符合参考判断的数量 | 另测 09，跨来源更正 |
| --- | ---: | --- |
| 沿用原稿 | 4 / 8 | 错，仍发南门 |
| 每次都撤下 | 3 / 8 | 错，漏掉北门 |
| 看事项和当前规则，按到达顺序处理 | 6 / 8 | 对，改到北门 |
| 再检查版本号 | 8 / 8 | **错，仍发南门** |

每对的开头完全相同，草稿生成后才出现两种结局。两种结局要求不同动作。只在生成前做一次决定，每对最多答对一个。这里的 4/8 是题目构造的结果。第 09 例故意挑战版本假设，和前 8 例都属于公开设计样例。不能据此估算实际正确率。

单元测试会检查已知失败是否如实再现。全部通过只表示实验可以复现。

</details>

## 研究与协作

- [研究设计和阶段验收](PROTOCOL.md)
- [协作与交接手册](AGENTS.md)
- [八个配对案例](study/pairs.json) · [独立反例](study/boundary.json) · [预设判断与理由](study/reference.json)

项目独立开展，研究方向参考[魔搭 AI 公开赛 2027 课题 5.1](https://yinchao-ms-aiht2027.ms.show/5.1.html)及 [Linger 模型调度文档](https://github.com/simplexai-labs/linger/blob/main/docs/model-scheduling.md)。无赛事或上游项目的官方隶属关系。
