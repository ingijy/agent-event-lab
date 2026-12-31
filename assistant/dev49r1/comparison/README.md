# 用同一条合成输入比较 dev49 的处理方案

在试用包根目录，用已安装随包 dev49 的 Python 3.10 或更新版本执行。虚拟环境应直接位于包根下，配套的 `验安装.py`、`bench/compare_raw.py` 和 `comparison/` 保持原位。入口不安装环境或启动服务。不带参数只显示帮助。

## 先离线核对

```text
python -I -B -X utf8 comparison/compare_local.py --dry --case brief --routes focus direct
python -I -B -X utf8 comparison/compare_local.py --simulate --case brief --routes focus direct --slots 1 --out offline-01
```

`--dry` 核对安装件、输入结构、目标绑定和所选入口，不投递、不写文件。`--simulate` 用受控程序按真实时钟重放，模拟回复没有实测用量，也不能说明本机模型速度。

## 显式选择本机实测

仅在确认服务使用本机已装模型、不会转发或下载时使用。替换模型全名与端口。只用合成数据，勿使用真实账户或隐私内容。

```text
python -I -B -X utf8 comparison/compare_local.py --live --model my-local-model --port 11434 --case brief --routes focus simple direct --slots both --out live-01
```

只连 `127.0.0.1`。先从 `/v1/models` 核对唯一同名条目，拒绝标为远程或云端的模型。接口须支持 `/v1/chat/completions` 流式输出、结构化选择和用量回执。模型列表无法独立证明后台没有转发。入口不使用凭据，不跟随重定向，不重试。

- `--routes` 后写一项、两项或多项。默认 `focus direct`。可选 `focus`、`rule_first`、`simple`、`batch`、`direct`、`linger`。其中 `direct` 逐件送审，`batch` 分批送审，`linger` 只接受与已固定上游决策完全一致的输入。
- `--case` 后可列出多个随包案例。默认 `brief`。自备数据时将它换成 `--input scene.json --target target.json`，格式参考 `comparison/portable/brief.json` 和同目录的 `brief.target.json`。每份为 UTF-8 JSON，至多 256 KiB。自备输入省略目标仅核实投递和调用，不判任务成败。
- `--slots 1` 为默认，`2` 使用两个客户端并发位，`both` 依次测两档。第一档按列出的方案顺序执行，第二档倒序。每档实测先单独预热一次。每路最多 96 次请求，每次最多输出 256 个词元。例中为 2 次预热、6 路测量。用户自行保持模型版本、服务端并发、硬件和其他负载一致。

## 如何读结果

指定现有父目录下的新目录。各路使用相同输入、时点、收件角色和版本权限，方案收到的模型请求可以不同。目标只用于绑定和评分。保留同一输入摘要、相同并发、完整调用账和相近投递速度的各路一起比较，同时报告失败路。不要仅按词元少判优。

`plan.json` 记录输入摘要和执行顺序。`summary.json` 的 `completed` 表示采集流程结束。每路先保存 `receipts.json` 再写 `observed.json`，看 `audit.ok`、`same_speed` 和 `metrics.ok`，逐项核对漏收、迟到、误扰、本人缺答及错误。实测的 `calls.jsonl` 逐次记录开始和结束，`status.json` 保留该路账目。预热另列，汇总含预热。用量缺失时 `total` 为空，已知输入和输出小计不折算成货币。未返回整路记录时查看已有调用记录和错误类型。

退出码 0 表示所选检查未报差异，1 表示采集后发现差异，2 表示参数、核验或执行中断。复跑请换新目录。
