# 固定回归 · 八场 × 两档

[首页](../README.md) / [dev52 修订一报告](https://github.com/ingijy/agent-event-lab/blob/40501cea226ca47c4d28084f8d41add09286e658/assistant/dev52r1/comparison/REPORT.md) / [dev54 报告](https://github.com/ingijy/agent-event-lab/blob/40501cea226ca47c4d28084f8d41add09286e658/assistant/dev54/comparison/REPORT.md)

下载 [dev52r1](https://github.com/ingijy/agent-event-lab/raw/40501cea226ca47c4d28084f8d41add09286e658/assistant/AgentEventLab-dev52r1.zip) 和 [dev54](https://github.com/ingijy/agent-event-lab/raw/40501cea226ca47c4d28084f8d41add09286e658/assistant/AgentEventLab-dev54.zip)，核对 [SHA-256](https://github.com/ingijy/agent-event-lab/blob/40501cea226ca47c4d28084f8d41add09286e658/assistant/SHA256SUMS)。分别解压到仓库根目录的 old 和 new，使各自直接含 start.py。不要提交解压目录。仅使用可信包，脚本会执行两包的离线核验器。

```sh
python -I -B -X utf8 benchmarks/compare_releases.py old new
```

**预期输出**　最后一行 `Changed rows: 5 / 48`。48 行来自八场 × 两档 × 三策略。变化均在 direct，单并发 fresh、novel，双并发另有 radio。逐条基线按时送达两档均从 5/57 变成 3/57。每档每策略一次，不能归因为版本退步。focus 与 simple 各自 16 行的所选字段均持平。focus 两版达标场均为 quiet、sound。

核验器先从原始记录重算，比较器核对模型配置、去除安装包标识后的核心评分代码、场次、方法集合及六路输入指纹。输出按时数、漏收、迟到、多推、本人任务、权限、用量和达标标记等的变化。未比较逐条文本、连续延迟或完整验证器源码。相同分数仍可能错在不同事项上。退出成功表示比较完成，不表示新版达标。

## 下一版如何判定

1. **固定核心回归**　保留八场原始输入、预期、投放计划、模型、硬件和计费口径。新版与上个公开版配对。评分规则变了就用同一评分器重算两版；无法对齐就另开系列。兼容上述目录与 JSON 的版本可沿用脚本。
2. **专项修复**　每个修复保留一个旧版可复现反例、一个相近但不应触发的对照。两版同题重放，分别列修好、退步、仍错。新题只跑新版只能说明覆盖范围。
3. **独立留出**　重要发布前冻结安装件，另用未调试来源、表达和身份组合比较两版，保留隐藏答案。公开后转为回归。实际计费与有用首答延迟只在候选值得晋级时补测。
4. **判断标准**　新增越权或关键漏报先阻止升级。质量相当才比较成本与延迟。多送对也多打扰时单列取舍。分档报告，不把同题两次算成两倍独立样本。
