# Agent Event Lab · 可以插话的提醒助手

**0.4.0.dev42 工程试用**　[先看实测结果和失败](REPORT.md) · [照着打字](trial/README.md) · [接入一个新来源](framework/接好第一条.md) · [开发者说明](先读我.md)

导览台正忙着收来信。名册校验失败，设备的信标也在变弱。你可以暂停邮件、查一次访客卡的原件、再恢复。暂停邮件不会关掉设备告警。

## 从空目录启动

下载同级 [AgentEventLab-dev42-lab.zip](../AgentEventLab-dev42-lab.zip)，完整解压到一个新目录。建议用 Windows、带 venv 和 pip 的 Python 3.10 或 3.12，在解压目录打开 PowerShell。只用本地材料。不要把私人邮件、文件或真实设备接进本次试用。

```powershell
python -I -B -X utf8 run_trial.py
```

第一次会在解压目录创建 `.ael-venv` 并离线安装随包 wheel。以后复用同一份环境。只看终端标为“提醒”“偏好”“答复”的输出。约 5 秒后应收到 9 条主动提醒，包括 3 条个人预警与两条原告警。若首装中断，保留原目录，重新解压到空目录。无需联网、账号、摄像头、麦克风或模型。

| 我想做什么 | 在同一个目录执行 |
|---|---|
| 只收消息，观察没有插话时的区别 | `python -I -B -X utf8 run_trial.py --listen` |
| 自动体验暂停、按次查阅和拒读 | `python -I -B -X utf8 run_trial.py --once` |
| 本人键盘插话，按 20 倍慢放 | `python -I -B -X utf8 run_trial.py --type --slow 20` |
| 不安装，复算两款模型每次请求和收件 | `python -I -B -X utf8 run_trial.py --report` |
| 不安装，核对换单位、插话和陌生说法 | `python -I -B -X utf8 run_trial.py --evidence` |
| 先安装，再核对演示、回归和失败能否复现 | `python -I -B -X utf8 run_trial.py --verify` |

**手动操作**　见到导览器和路线图后输入 `暂停邮件提醒`。等第一笔 67 格后约 4 秒，输入 `只查一次来信 同时包含「访客卡」「标记」`，再问 `查来信 访客卡`。第一次应显示原信，第二次应拒读。输入 `恢复邮件提醒`，旧件不会补弹。设备仍能告警。另开一场，输入 `导览台的信标强度低于63格时提醒我`，再用 `查看导览台的个人预警` 核查。输入 `退出` 结束。更完整的时序在[操作指南](trial/README.md)。

## 自己换消息或换模型

执行过首次安装后，先用附带的配件柜样本核对接收路径。输出路径须为新的。使用 `--simulate` 时由受控程序代答，不能用于估算真实 Token 或生产时延。

```powershell
$py = ".\.ael-venv\Scripts\python.exe"
& $py -I -B -X utf8 compare_local.py --simulate --input transfer/stock/scene.json --target transfer/stock/goal.json --out stock-a --slots 1
```

复制 [scene.json](transfer/stock/scene.json) 到新位置，编辑原文或读数，保留时间顺序、来源、版本和单位，再用 `--input 新文件.json`。先去掉旧的 `--target`，这时只采集实收，不会把旧答案套用到新消息上。量化判定需要独立新目标与输入摘要。参考 [goal.json](transfer/stock/goal.json) 和 [绑定检查](portable/run.py)。对话和原文会写入选定的新输出目录，只用合成数据。

已有本机 Ollama 和相应模型时，可自行选择以下实测。请先把服务并发配置成与每次运行相同的值，分别核对服务端记录。程序只连回环地址，不安装或启动模型。下面的命令会实际占用本机算力，默认对比当前方案和逐条调用，目录内保留原始结果。

```powershell
& $py -I -B -X utf8 compare_local.py --model llama3.1:8b --case brief --slots 1 --out live-a
& $py -I -B -X utf8 compare_local.py --model llama3.1:8b --case brief --slots 2 --out live-b
```

`--case` 可选 brief、quiet、sound、shadow、new、fresh。用 `--routes focus rule_first simple batch linger direct` 选全对照。linger 只允许使用已绑定的六组历史准入判定。新输入须去掉该项。模型不同、机器繁忙或没有预热，结果都可能不同。用 `python -I -B -X utf8 read.py --json` 导出首款模型的完整离线复算，追加 `--second` 查看另一款。

[源码](source/eventlab)和安装件属于同一版。[回归测试](tests)是可以在本包独立运行的子集。开发者可直接使用这里的虚拟环境，无需再执行[开发者说明](先读我.md)中的第二次安装。版本、脚本和原始记录由 `files.json` 绑定。试用仅含合成内容。真实场景的漏报、误扰和长期使用效果仍待验证。这里没有正式提交、真人试用或独立评测结论。
