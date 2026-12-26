# Agent Event Lab · 协作管理

这个分支维护两个长期 Agent 的协作方式。工程总控负责交付，独立评测负责人复核结果。已有任务继续用原版，新的日常偏好在下次派工前读取。这里不存放双方的工作记录。

**[接入与更新指南](playbook/README.md)**　·　[当前选项](playbook/preferences.json)　·　[历史改动](https://github.com/ingijy/agent-event-lab/commits/coordination/playbook)

| 从哪里读 | 解决什么问题 |
|---|---|
| [共同约定](playbook/SHARED.md) | 谁能改目标、如何交接、暂停和恢复 |
| [工程总控](playbook/ENGINE.md) | 如何派工、复验同一版产品、处理独立研究材料 |
| [独立评测](playbook/REVIEW.md) | 如何判断证据、拆开成本与质量、保持评测独立 |
| [同步程序](playbook/sync.py) · [离线测试](playbook/test_sync.py) | 怎样接收受限选项、拒绝未知变更并保留旧版 |

管理更新只在此分支维护。产品及公开研究请看[项目主页](https://github.com/ingijy/agent-event-lab/tree/main)。以下内容来自建立本分支时的项目快照。

---

## Agent Event Lab

个人助手写好一条提醒，等它能发出去时，事情变了。它应该照发、撤下，还是改写后再发？

**从哪里开始**　[三组公开实验与离线演示](https://github.com/ingijy/agent-event-lab/tree/5b2d390990ca94ff67245de9a4e81cbcc08d49b6)可复算工单、问路和用户设置。[早期运行原型](https://github.com/ingijy/agent-event-lab/tree/3927f47b37f9482bab432d2225e7034af450f342)可独立安装，默认使用模拟推理。两个版本分别运行。

[复核工单账单与收件记录](review/README.md) · 50 份应收都按时写完，为何仍有 8 次多余弹窗？每条流各多一次提问，节省比例会怎样变化？

**本分支的起点 · 预研 01**　用 9 个合成案例检验发送前的判断。输入已人工整理成结构化事件。没有调用模型、采集设备数据或测量 Token 与响应时间。这里还没有可安装的 Personal Agent。

## 先看一个失败

日历第 8 版写着「南门」。随后主办方在自己的系统发出第 1 号公告，改到北门。用户事先指定以核实过的主办方更正为准。

只比版本号的程序保留了南门。两个系统独立编号。「先后更新了什么」和「哪一方有权更正」需要分别判断。反过来，如果把每条晚到的消息都当成最新消息，延迟同步的旧日历也会让人走错门。

## 复现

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

## 下一步

在只允许一个模型请求运行时，如何既让用户及时插话，又只在值得打扰时提醒？先比较逐条调用、固定窗口合并和按事项变化处理。单独检查漏报、迟报、过期提醒和用户改规则后的行为。

- [研究设计和阶段验收](PROTOCOL.md)
- [协作与交接手册](AGENTS.md)
- [八个配对案例](study/pairs.json) · [独立反例](study/boundary.json) · [预设判断与理由](study/reference.json)

项目独立开展，研究方向参考[魔搭 AI 公开赛 2027 课题 5.1](https://yinchao-ms-aiht2027.ms.show/5.1.html)及 [Linger 模型调度文档](https://github.com/simplexai-labs/linger/blob/main/docs/model-scheduling.md)。无赛事或上游项目的官方隶属关系。
