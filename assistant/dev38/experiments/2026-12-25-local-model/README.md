# 2026-12-25 本地模型真实回放原始记录

这是[预研 05](../../notes/05.md) 的原始数据与复现工具。全部输入来自仓库内的公开合成样例；没有真实用户消息、截图、录音或密钥。原始模型输出可能包含不通顺的片段或额外的 Markdown，均原样保留。

## 机器与模型

- Windows 11 build 26200，Intel Core i7-14650HX，31.7 GB 内存，NVIDIA GeForce RTX 5070 Ti Laptop GPU（nvidia-smi 报告 12,227 MiB 显存）。
- Ollama 0.24.0，本机 `http://127.0.0.1:11434`，OpenAI 兼容 `/v1/chat/completions`，上下文 4096 token。没有云端回退。
- `llama3.2:latest`：3.2B，Q4_K_M，digest `a80c4f17acd55265feec403c7aef86be0c25983ab279d83f3bcd3abbcb5b8b72`。
- `llama3.1:8b`：8.0B，Q4_K_M，digest `46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e`。
- `mistral-nemo:12b`：12.2B，Q4_0，digest `e7e06d107c6c86ed0cf45445f1790720b5092149c4c95f4d965844e9afbfdc89`。

`summary.json` 文件中另存有主表的 E2E 聚合值；所有文件都由本目录下脚本读取或生成，脚本没有连接公网。

## 文件

- `data/matrix-<模型>-r1.jsonl`、`-r2.jsonl`：两种首轮/重复的完整基线矩阵。每个模型 12 场景 × 4 方法 = 48 行；每行保存输入摘要、设定、`metrics`、完整 `run`、以及 `raw_model_calls`（原始 `messages`、回复文本、`usage`、`first_ms`、耗时、异常）。
- `data/matrix-<模型>-rulefirst-r1.jsonl`、`-r2.jsonl`：同样 12 场景的 `rule_first` 策略。
- `data/context-mistral-nemo-12b-{batch,hybrid,rule_first}.json`：5,000 条突发消息的定点探针；包含请求大小、实际 usage、原始回复、送达结果。
- `exploratory/promptprobe-*.json`、`prompt_probe.py`：为定位选卡失败所做的提示措辞诊断，只选了已记录的失败/对照提示，**不能当作泛化评测**。
- `summary.json`：由 `make_summary.py` 重算的聚合；`baseline_r1/r2` 与 `rule_first_r1/r2` 分开保存。每个方法都有 `planned/completed/failed`、`missing_usage`、`cost_complete`、`quality_complete`、`tokens`（不完整时为空而非 0）。
- `run_matrix.py`：真实模型矩阵运行器。直接使用 `eventlab.runtime.realtime` 与 `eventlab.scoring.measure`，所以调度/评分语义与 CLI 一致；额外保留原始回复与每调用的输入消息。
- `summarize.py`：从原始行重算当前 `measure` 字段（例如 `timely_fresh`），不修改旧指标；失败行、缺失用量和未知计数都保留为不完整或 `null`，不会静默跳过。
- `make_summary.py`：按固定模型/轮次重建 `summary.json`，拒绝覆盖已有输出。
- `context_probe.py`：5,000 条突发探针；默认拒绝覆盖已有同名探针，需指定新的 `--outdir`。

## 矩阵运行设定

`stream(scene)` 的默认公开样例：`dense` 等每场景默认注入 60 条群聊噪声、50% 重复（仅 change/flood 有群聊噪声）。模型参数 `temperature=0`、`max_tokens=256`、流式并请求 usage。`slots=1`、`window=400` ms、每次运行上限 500 次调用。每个模型先单独暖机（不计入指标），随后按轮换顺序依次跑 12 × 4（或 rule_first）行。两次完整重复 r1/r2 使用同样的输入和相同温度；由于在 Windows 上真实调度和 token 计数有微小波动，不能把两轮当作独立随机样本。

- 第 2 轮由最终代码产生（包含评分修正与两个状态机修复）。
- 第 1 轮是提出这些修复前的基线；其 `run` 的原始通知、调用和回复保留。对比时用 `summarize.py` 按当前评分重新计算派生字段。
- 第 1 轮 `run.calls` 没有 `cards` 字段，旧汇总曾把空候选显示为 0。原始 `raw_model_calls.card_count` 保留完整，修正后的 `summary.json` 从它恢复：每模型 direct 138、batch 4。若两个来源都无法提供计数，汇总显示 `null` 而不是 0。
- `usage` 来自服务端的流式 chunk；任何 `usage` 缺失都会保持为 null，不推测 Token。

## 复现命令（仓库根目录）

```powershell
# 先确认模型已在本机 Ollama 中（不要自动下载）；脚本会做一次不计入指标的暖机
python -B -m experiments.2026-12-25-local-model.run_matrix llama3.1:8b --tag llama31-8b-reproduced --outdir local/real-matrix

python -B -m experiments.2026-12-25-local-model.summarize experiments/2026-12-25-local-model/data/matrix-llama31-8b-r2.jsonl

python -B -m experiments.2026-12-25-local-model.context_probe mistral-nemo:12b batch --outdir local/probe-repro
```

`run_matrix.py` 默认跑四种旧策略；`--methods rule_first` 单独跑新策略，`--methods direct,batch,delta,hybrid,rule_first` 一次跑五种。它和 `context_probe.py` 都拒绝覆盖已有文件（后者要求新的 `--outdir`）。两种入口都支持 `-m` 或从仓库根目录的路径形式；脚本使用本机 11434 端口，不接受外部端点或凭据。

## 注意

- 这里的 12 场景是开发集，不是正式留出集；17 个必发标签也是同一套公开样例内的观测，不是 17 个用户。
- `timely` 仍是旧评分按 `text` 得到的标签级计数；评估用户实际看到内容时看 `timely_fresh`，带过期限定的看 `timely_qualified`。
- `direct` 会在无候选卡片时也调用模型，包含大量无效/浪费调用；作为公平对照请用 `delta`。
