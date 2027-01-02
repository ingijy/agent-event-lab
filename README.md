# Agent Event Lab · 个人事件助手

开会时只暂停来信，名册导出失败和设备异常仍然要送到。会议结束后恢复来信，已经转给别人的事要及时更正。本项目把这些变化、提醒和用户对话放进同一条有序的事件流。开发者可以替换输入适配器和模型服务。

## 先试 dev54

**[下载 Windows 离线试用包](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev54.zip)** · [安装与操作](assistant/dev54/README.md) · [接入示例和原始收件](assistant/dev54/authority/README.md) · [开发者入口](assistant/dev54/开发试用.md) · [同版实测报告](assistant/dev54/comparison/REPORT.md)

放映室临时换班，屏幕正要提示你停下三件工作。这时，第七卷又交还给你了。你究竟该停哪两件？本版让能控制本地写出的应用在最后一刻再核对一次。和普通接收器放在同一段交错里，可以看到 R2 是怎么被误叫停的，也能看到保住 R2 的同时是否漏了新急件。

解压到新的可写目录，在含 `start.py` 的文件夹打开 PowerShell。请用带 pip 和 venv 的 Python 3.10 或 3.12。第一次启动会在解压目录内从随包安装件建立环境。下面的试用不需要账号、网络或模型。

```powershell
python -I -B -X utf8 start.py --trial
python -I -B -X utf8 start.py --projection
python -I -B -X utf8 start.py --first-status
python -I -B -X utf8 start.py --desk
```

- 第一条让办公来信、本机任务和声音信标接连出现。来信、外部设备用可复现的模拟输入，本机进程真实运行。
- 第二条可比对换班时真实终端写出的旧号。保护依赖本机能把快照更新与显示串行化，远端未到达的变化无法保证。
- 第三条展示只报一个打样任务。上游校准完成而且允许查询状态，助手才提醒。24 件合成任务中，先报上游和直接查状态都能送到 12/12 件，另外 12 件均安静。新接法将宿主主动上报从 57 次减到 24 次，仍需维护显式依赖和权限。
- 最后一条可以插话。试说“我还没进群的时候，想先看到接驳路线。”看清建议再照实际编号确认，输入 `/来一批`，等预览出来后输入 `取消群聊预览优先`，再来一批对照。输入 `退出` 结束。用 `python -I -B -X utf8 start.py --verify` 做完整离线复验。

### 哪些判断还不能交给它

工程内换了 12 组业务，完整说出公开主题名时，凭原话一次设置成功 0/12，允许按实际提示多答一句后 12/12。改用别称或描述时即使允许补答也只有 3/12。在不想修改的 12 次里都多给了选项。

两档并发下，八场合成回归各有 57/57 条应提醒按时收到，97 条推送中 40 条多余。总 Token 比逐个外部事件调用同一模型判断少 98.35%，但单封场景只降了 67.66%。质量与用量同时达到预定要求的各有 2/8 场。另测持续输入时，两档各有 4 次提问插入正在处理的摘要，均按时答对。以上为本机工程测量，尚无独立评测结论。本次为预研试用，正式演示与发布另行核验。

包的 SHA-256 为 `e658916f211a8c506b1dcfa09a969b184395d116a00642b9b49128628bce4433`。可对照[历次摘要](assistant/SHA256SUMS)。

## 历史试用 dev52 修订一

**[下载 Windows 离线包](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev52r1.zip)** · [安装与操作](assistant/dev52r1/README.md) · [逐条收件](assistant/dev52r1/linked/README.md) · [接入开发](assistant/dev52r1/先读我.md) · [比较报告](assistant/dev52r1/comparison/REPORT.md)

你收到一张要补材料的工单。别人接手后，你看到了“请停止”。稍后同一张工单重新交给你，助手应该提醒你继续办。如果你从未收到停办通知，原来的要求仍有效，重复通知只会再打扰你一次。新版会同时核对工单进度、当班名单和你实际收到过的更正。

解压到新的可写目录，打开 PowerShell，在含 `start.py` 的文件夹运行。请用带 venv 和 pip 的 Python 3.10 或 3.12。首次自动离线安装，合成演示无需模型或账号。

```powershell
python -I -B -X utf8 start.py --handover
python -I -B -X utf8 start.py --trial
```

第一条回放停办和交回。第二条可以在办公消息、本机状态和外部信标连续到来时插话。需要逐项复核时运行 `python -I -B -X utf8 start.py --verify`。本轮使用终端收件和标准回放。安装版本为 `0.4.0.dev52`，修订一修正三处验收入口引用。首包未通过两次安装后的完整验收，不再推荐。

### 试用时注意

- 在提供明确岗位和权限的 6 段新合成记录中，上个安装件和最初的简单表都没有完整办成一段。新安装件和能记住已送达停办的简单表各办成 6 段。暂停和缺少更正权限时屏幕仍可能保留旧指令。这里没有证明能从普通正文猜对责任人。
- 同一模型、同一批信号下，把同时运行的请求上限分别设成 1 和 2。每档在 8 场中的总用量都比逐条判断低 98.35%，单封回单场景只降了 67.66%。每档只有 2/8 场同时满足用量和质量条件。每档 57 条需要提醒的都及时送达，97 条实际推送中还有 40 条多余。另看磨豆机的 12 条旧请求，单听原话办成 1 条，脚本再按真实菜单选一次才办成 9 条。

## 历史试用 dev51

**[下载 Windows 离线试用包](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev51.zip)** · [安装与试用](assistant/dev51/README.md) · [本人实收](assistant/dev51/receipts/README.md) · [同版对照与失败](assistant/dev51/comparison/REPORT.md) · [接入来源](assistant/dev51/framework/经办与知会.md)

解压到新的可写目录，用带 venv 和 pip 的 Python 3.10 或 3.12。在有 `start.py` 的目录打开 PowerShell。第一次运行会离线安装，以下操作使用合成消息，无需账号或模型。

```powershell
python -I -B -X utf8 start.py --duties
python -I -B -X utf8 start.py --warning
```

第一条演示任务改派后又交回。你先收到一条补片要求，随后助手更正原号。任务交回来时只有查阅权，助手保持安静。恢复推送许可时，即便正文和上次相同，你也会再收到这件新任务。来源提供了经办人、进度和许可。单凭普通邮件正文，助手仍会多打扰人。

第二条让你亲自改预警线。逐行输入，观察终端的提醒。

```text
预警 m <= 19 米
/读数 19
/读数 80
预警 m 撤销
/读数 19
/读数 5
退出
```

第一次到 19 米有提醒。撤销后，19 米保持安静，原有的 5 米低余量告警仍然生效。换成 `--trial` 可以试办公来信、本机检查和音频信标连续到来时插话，换成 `--verify` 可在本地完整复验。

### 哪些事仍需自己看

- 新的两个合成业务中，每段都按实际写给本人的全部消息判定。旧安装件完成 4/12，首次内部构建 6/12，交付安装件与简单表各 12/12。该对照只含一个事项和明确的经办关系。两种接入方式结果相同，只计一次。
- 换设备和说法，24 条明确的个人设置没有一条凭原话办成。理想脚本按正确选项继续，默认方式办成 3/24，实验菜单 6/24。问了却没有合适选项的情况从 1 次增加到 4 次，实验菜单默认关闭。
- 本机 8B 模型八场对照，每档 344 个外部信号和 25 次本人操作。并发上限 1、2 时，逐条各 69,805 Token，当前各 1,154。各有 57/57 件重要提醒按时送到，97 次推送里各有 40 次多余，前台答对 23/25。单封场景只省 67.66%，同时达成成本和质量要求各 2/8 场。并发 2 的组件实验发生过中断，报告分列补测和未取得的计量。
- 这些是工程侧合成试用。独立评测与正式参赛验收另计。

试用包 SHA-256 为 `78337451680d606e7a792a8f74868c030fe37286d2452d94525dd44a497b9816`。[安装件、源码和测试](assistant/dev51/) · [复算方法](assistant/dev51/comparison/README.md) · [贡献与来源](assistant/dev51/来源与贡献.md) · [旧版校验](assistant/SHA256SUMS)

## 历史试用 dev50

**[下载 Windows 离线试用包](https://github.com/ingijy/agent-event-lab/raw/refs/heads/research/assistant-preview/assistant/AgentEventLab-dev50.zip)** · [上手说明](assistant/dev50/README.md) · [导览台录像](assistant/dev50/trial/导览台.mp4) · [本机回放](assistant/dev50/值班回放.html) · [同版实测](assistant/dev50/comparison/REPORT.md)

解压到新的可写目录。在含 `start.py` 的目录打开 PowerShell，使用带 venv 和 pip 的 Python 3.10 或 3.12。第一次运行会从随包安装件离线安装。默认不需要账号或模型，只使用合成材料。

```powershell
python -I -B -X utf8 start.py --trial
python -I -B -X utf8 start.py --counts --title 备货 --first 已备 --second 订单量 --unit 件
```

第一条演示来信、本机名册校验和 WAV 信标连续到达时，用户如何插话、暂停、单查和恢复。第二条让你自己设条件。先说“不够就提醒”，看清列名和顺序，选 `<`。每行输入一组数。

| 输入 | 你会看到什么 |
| --- | --- |
| `7 10`、`8 10`、`10 10` | 第一次缺货提醒一次，继续缺货不重响。备齐后更正原来的 R1 |
| 说“改成多了才提醒”，选 `>`，再输入 `11 10` | 现在只在超额时提醒，收到 R2 |
| `停用`、`查看`、`9 10`、`12 10` | 已停用。旧提醒 R2 失效时仍获更正，重新超额时不再新发 |

输入 `退出` 回到 PowerShell。用 `python -I -B -X utf8 start.py --desk` 可以在消息到来时[自己打字](assistant/dev50/trial/README.md)。两列示例一次处理一条业务记录，设置只在当次会话生效。

### 改派时，谁还在照着旧消息做事

送货人收到去六号餐车的通知。他暂时失去查看权限，后来权限恢复，自己却没再看。任务随后改派。上一版可能没有通知他停下。dev50 根据实际收件号和当下许可发更正，对相同编号下另一个来源的有效任务没有影响。更换接入方和业务后的八组条件、两种入口，从 4/16 到 16/16 通过。[原始事件、实际收件与限制](assistant/dev50/transfer/README.md)

只凭自由表达仍不稳。换成另一类设备后，12 条明确要求有 1 条一次办成，允许知道目标的脚本再答 4 次共办成 5 条。已见的 32 对直送信中，应提醒的 32 封都到了，可安静处理的 32 封也全响了。默认不允许模型直接替用户确认条件。

### 能少看多少消息

在同一安装件、同一本机 8B 模型、同一时刻表下投入 344 个外部信号和 25 次本人操作，并发上限分别为 1 和 2。两档的少打扰方案均及时收到 57/57 件重要提醒，多响 40/97 次，前台办对 23/25。相对逐条送模，各档总量从 69,805 降到 1,154 Token，少 98.35%。单封回单只省 67.66%。同时满足用量、质量和时限要求的仅 2/8 场。简单规则同样省量，漏掉 23/57 件。Linger 只比了入口组件。合成实验的本机写出不保证用户已经看到。

```powershell
python -I -B -S -X utf8 comparison/verify_live.py
python -I -B -X utf8 start.py --verify
```

同版报告可离线复算，保留未通过的业务场景。完整压缩包在本机两个全新环境通过工程自检，已通过原渠道交独评。正式评测另计。

[接入新来源](assistant/dev50/trial/source_example.md) · [更换模型与回放](assistant/dev50/comparison/README.md) · [源码](assistant/dev50/source) · [测试](assistant/dev50/tests) · [来源与贡献](assistant/dev50/来源与贡献.md) · [文件清单](assistant/dev50/SHA256.json) · [压缩包摘要](assistant/SHA256SUMS)

## 历史试用 dev49 修订一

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
