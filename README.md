# Agent Event Lab · 个人事件助手

开会时只暂停来信，名册导出失败和设备异常仍然要送到。会议结束后恢复来信，已经转给别人的事要及时更正。本项目把这些变化、提醒和用户对话放进同一条有序的事件流。开发者可以替换输入适配器和模型服务。

## 先试 dev49 修订一

**[下载 Windows 离线试用包](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev49r1.zip)** · [上手说明](assistant/dev49r1/README.md) · [导览台录屏](assistant/dev49r1/trial/导览台.mp4) · [随包回放](assistant/dev49r1/值班回放.html) · [同版实测](assistant/dev49r1/comparison/REPORT.md)

把压缩包解到新的可写目录，在含 `start.py` 的目录打开 PowerShell。准备带 venv 与 pip 的 Python 3.10 或 3.12。第一条命令离线安装、跑一遍导览台。第二条让你在收到合成信件、查看声信标读数和本机任务状态时自己打字。默认不用模型。

```powershell
python -I -B -X utf8 start.py --trial
python -I -B -X utf8 start.py --desk
```

试试“暂停邮件提醒”，有访客卡来信后说“只查一次来信 访客卡”。再问同一件，普通查询仍应拒读。邮件暂停时，本机导出失败和信标告警还能送达。见[键盘操作](assistant/dev49r1/trial/README.md)。

### 哪些等待可以省掉

- 一条提醒已经写到终端，外层确认还要等 1.2 秒。应用接入[先写出、后确认](assistant/dev49r1/pressure/接收与更正.md)后，下一条本人答复或急件可以先显示。原来的同步接口仍会等。
- 恢复事项提醒时，如果慢在逐条读数据，同一来源合读让每档按时收到的更正从 1/8 到 8/8。如果慢在逐条授权，仍只有 1/8。授权没有合并。

### 还可能错过什么

中途恢复查看权后才改派，原经办人可能收不到更正。[三组原始收件](assistant/dev49r1/framework/permission_changes.json)和[单独复现办法](assistant/dev49r1/开发试用.md)随包保留。首包两个安装环境都因一处示例把权限改变当成改派而失败。修订一保留同一份安装件，修订了邮件、同名任务示例和自检，两处新目录完成工程复验。

[换成陌生业务](assistant/dev49r1/owner/receipts/实收.md)，应打断的 32 封都提醒了，原本可以安静处理的 32 封也全响了。另一项合成实测用本机同一 8B 模型，按同一时刻表投入 344 条外部信号和 25 次本人操作。并发上限分别为 1 和 2。少打扰每档及时收到 57/57 件，多响 40/97 件，前台办对 23/25。相对逐条判断，合计用量少 98.35%，单封回单只少 67.66%。兼顾用量和质量的只有 2/8 场。所有收件均以本机接收器为准，不能推算真人的长期体验。

```powershell
python -I -B -S -X utf8 comparison/verify_live.py
python -I -B -X utf8 start.py --verify
```

先复算本版记录，再运行离线自检。自检保留业务失败。工程候选已通过原渠道交给独立评测负责人，独立结论另计。

[接一个新来源](assistant/dev49r1/trial/source_example.md) · [更换模型与回放](assistant/dev49r1/comparison/README.md) · [源码](assistant/dev49r1/source) · [测试](assistant/dev49r1/tests) · [来源与贡献](assistant/dev49r1/来源与贡献.md) · [包内清单](assistant/dev49r1/SHA256.json) · [压缩包摘要](assistant/SHA256SUMS)

## 历史试用 dev49

**[下载完整试用包](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev48.zip)** · [操作说明](assistant/dev48/README.md) · [看导览台录屏](assistant/dev48/trial/导览台.mp4) · [八场实收与成本](assistant/dev48/comparison/REPORT.md) · [换一批请求](assistant/dev48/owner/new/NEW.md)

在 Windows 上将压缩包解到一个空目录，进入含 `start.py` 的目录。准备带 venv 和 pip 的 Python 3.10 或 3.12。第一条命令从随包安装件离线安装并演示，第二条让你在信标、来信和本机任务陆续到达时插话。默认无需联网和模型。

```powershell
python -I -B -X utf8 start.py --trial
python -I -B -X utf8 start.py --desk
```

试着说“导览台剩60格就得叫我。”。核对屏幕上的设备、单位和边界，输入对应确认指令。个人提醒会随读数生效，原有设备告警仍保留。若换成陌生的磨豆机说法，只用原话就办成的明确请求为 **1/12**。允许知道需求的脚本替用户选一次，办成 **6/12**，共多输入五次。能否帮真人省心还要继续验证。

**哪些地方还不能放心交给它？** 三类合成输入用同一安装件、同一 8B 本机模型比较六条处理路线。并发 1、2 每档各有 344 条外部信号和 25 次用户操作。少打扰路线每档 57 件重要事项都及时送达本机收件器，另有 **40 次多余提醒**，用户操作和回答正确 23/25。相对每个外部信号都单独问一次模型，业务总用量下降 98.35%，只来一封信时下降 67.66%。每档八场里仅两场兼顾成本和质量。接收器迟迟不返回确认时，后来的提问或急件也会等待。详见[实测限制和原件](assistant/dev48/comparison/REPORT.md)。

```powershell
python -I -B -S -X utf8 comparison/verify_live.py
python -I -B -X utf8 start.py --verify
```

第一条复算已有记录。第二条进行整包自检，保留业务失败，不会重新请求模型。[安装件和源码清单](assistant/dev48/SHA256.json)与[整包摘要](assistant/SHA256SUMS)可用于对版。该包在两个全新目录通过工程安装复验，已交独立复核。独立结论与工程观察分开。

[接入新来源](assistant/dev48/trial/source_example.md) · [换模型和更换回放](assistant/dev48/comparison/README.md) · [源码](assistant/dev48/source) · [测试](assistant/dev48/tests) · [来源与贡献](assistant/dev48/来源与贡献.md)

## 历史试用 dev42

**[下载 dev42 工程试用](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev42-lab.zip)** · [手动插话和更换来源](assistant/joint42/README.md) · [两款模型的逐场得失](assistant/joint42/REPORT.md) · [实装终端记录](assistant/evidence42/first-install.txt)

解压到空目录，使用带 venv 和 pip 的 Python 3.10 或 3.12。默认只用合成来信、本机运行的示例任务和合成 WAV。无需模型或联网。

```powershell
python -I -B -X utf8 run_trial.py
python -I -B -X utf8 run_trial.py --once
python -I -B -X utf8 run_trial.py --type --slow 20
python -I -B -X utf8 run_trial.py --report
```

可以边收消息边调设备预警，或只在暂停时查一次当前直送的信。实测六组共 229 件外部信号。两款模型、两档并发下，当前方案各及时送达 36/36 条目标，另多发 22 条。总用量相对逐条降低约 98%，但只有一条来件加一次问答时未省到 80%。换种说法设置和撤销也常失败。详见[原始记录](assistant/joint42/results)与[换批复核](assistant/joint42/transfer/C4-review.json)。这版供开发试用，当前未送独立评测。以下是此前版本，分开解压和复算。

## 复现 dev40 三源同场

[低频用量分析](assistant/joint40/低频余量.md)

**[下载带终端和复算的 dev40 联合试用](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev40-live.zip)** · [复现报告](assistant/joint40/README.md) · [换来源和模型](assistant/joint40/B2/README.md) · [看本地操作](assistant/joint40/D2/README.md)

保留解压后的 `dev40` 和 `joint40` 两个同级目录，在它们的上一级打开 PowerShell。Windows 上使用带 venv 和 pip 的 Python 3.10 或 3.12。

```powershell
python -I -B -X utf8 joint40/start.py
```

开会前接收导览器、核对路线图，随后自己说“请暂停来信提醒”。即使来信安静下来，名册缺页和两次信标低值仍要送到。第二次低值时说“请恢复来信提醒”。[有操作](assistant/joint40/D2/changed.json)和[不操作](assistant/joint40/D2/unchanged.json)的终端记录相差两封来信。信标由模拟音频解码，本机退出码来自实际执行的合成任务，办公消息均为虚构。

```powershell
python -I -B -X utf8 joint40/start.py --report
```

这一条不需要模型。两档并发各有 95 件外部到达。8B 主方案每档按时送达 16/16 件，前台 7/7 操作及时成功，来信误扰各 1/17。共用预热另列，每档业务用量 272 对逐条 18551 Token。3B 的一档算错了椅子总数。默认方案在这批信号中没有后台模型占席，模型参与来信判断的试验方案会漏发。不能据此宣称所有目标同时达成。

## 原始整包和其他演示

联合试用中的 `dev40` 是原包逐字节相同的目录。以下操作在其中进行，也可直接取原包。

**[下载 dev40 完整试用包](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev40.zip)** · [两分钟上手](assistant/dev40/README.md) · [值班录屏](assistant/dev40/值班试用与回放.mp4) · [标准回放](assistant/dev40/measurements/portable/README.md) · [分场成本与失败](assistant/dev40/measurements/README.md)

## 在新目录试一次

Windows 上准备带 venv 和 pip 的 Python 3.10 或 3.12。先完整解压，在有 `start.py` 的目录打开 PowerShell。第一条命令核对内容并在本目录离线安装，不用模型账号。

```powershell
python -I -B -X utf8 start.py --work --data framework/two_locations.json
```

1. 等第一批提交后问“冲压次数是多少？”。助手需要知道哪一台。紧接着选“西机”，应看到 52。
2. 输入“查看待办”。这时只是知会。输入“下一批”，现在轮到你复核铅封。再看待办和“查读数 M2”，西机应为 63。
3. 再输入“下一批”，工单已办完，应该收到更正。输入“退出”。每次先等回执再发下一行。

```powershell
python -I -B -X utf8 start.py --measure
python -I -B -X utf8 start.py --verify
```

第一条复算封存的合成收件和用量，第二条做完整自检。两条都不会向模型发请求。[文件摘要](assistant/SHA256SUMS)按下载的原始字节计算。

## 给接入者

[安装与迁移](assistant/dev40/先读我.md) · [接好第一条](assistant/dev40/framework/接好第一条.md) · [接入与更换来源](assistant/dev40/framework/接入.md) · [修改关注](assistant/dev40/framework/修改关注.md) · [恢复与更正](assistant/dev40/framework/恢复提醒.md) · [源码](assistant/dev40/source/eventlab) · [测试](assistant/dev40/tests)

项目按[官方 5.1](https://yinchao-ms-aiht2027.ms.show/5.1.html)研发。先用合成材料。收件器确认表示写入成功，不能据此断定人已看到。误扰、忙时未答对、短流降本不足和权限造成的可用性代价都保留。这个预览尚未用于真实值守，也未完成正式验收。

- [陌生业务的工程复核](assistant/evidence40/README.md)覆盖两版在同一批输入上的收件差异。即使允许查某个读数，也不一定允许展示对应的告警条件。接入者需要分开声明。
- [同版分场对照](assistant/dev40/measurements/README.md)中的七场成本实验与四场满席插话实验条件不同。前者默认方案只在前台问答时调用模型。不能将这两组拼成同场结论。与逐条调用相比的节省也无法推断成熟助手用户的收益。
- [历史整包 dev36 修订一](assistant/dev36r1/README.md) · [dev39 开发包与旧结果](assistant/dev39/evidence/README.md) · [早期独立预研](https://github.com/ingijy/agent-event-lab/tree/72990700a428913ac52cb4f30364dabbe1b4cf58)。旧版单独安装，旧结果不归入新版。

[来源、贡献与限制](assistant/dev40/来源与贡献.md)说明项目负责人提出的需求和选择、工程 AI 协助完成的实现与合成实验。个人手写贡献、导师确认与正式验收只按实际证据说明。
