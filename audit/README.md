# 任务交接核验

本分支另有[经本机批准的增量观察与阶段同步](OBSERVER.md)和[日常偏好更新说明](POLICY.md)。它们复用下方同一份工单模块。日常偏好来源仍为 coordination 分支。观察程序的发布、安装、实际读取、采用和收益分别核实。

这是供原有派工和交付程序调用的可选 Python 模块。四项检查共用一份本侧私有 SQLite 记录。无需模型、轮询、常驻进程或上传。代码只在被调用时运行。普通阶段快照没有任务版号或调用明细，不能据此确认采用、恢复、模型或重复劳动。

## 先试一笔有依据的工作

使用 Python 3.10+ 和标准库，在此分支的仓库根目录运行。公开的[历史工单文件](https://github.com/ingijy/agent-event-lab/blob/5b2d390990ca94ff67245de9a4e81cbcc08d49b6/evidence/orders/runs.jsonl)请保留原始字节，避免转换换行符。

```sh
python -I -B -S -X utf8 -m unittest discover -s audit -v
python -I -B -S -X utf8 audit/verify_orders.py PATH_TO_RUNS
```

第二条以真实历史调用重新计算费用和逐场表现，使用公开偏好的固定副本。回执、重新打开进程及故意构造的失败样本均在临时目录中运行，标记为 replay。脚本检查来源、错误版本、暂停、同一交付重复入账、无新依据的重复计算，结束后自动清除临时数据库。不调用被测模型，不消耗正式评测机会。原结果只含产品用量。

查看两份已经允许读取的阶段记录时，可在项目负责人侧运行以下命令。目录里仅需同一提交的 engine.json 与 review.json。可省略 --before。空变化表示两份记录内容一致。缺文件、格式错误、四项缺证分别保留 missing、invalid、null。

```sh
python -I -B -S -X utf8 audit/audit.py snapshots NEW_DIR --before OLD_DIR
```

## 一次接入

只在下一次正常交接由本侧在已有权限内处理。核对固定版本，独立审查并测试。仅将 [audit.py](audit.py) 放在本侧已批准的独立程序目录中。测试、历史导入器和同分支的旧规则副本都无需部署。原有 sync.py 和规则副本保持原样。不得执行远端下载的未审查程序，不从外部消息获取路径或控制标志。正式评测端维持原隔离。

在本侧受信代码中导入已固定的模块。db 是仅本角色可访问的本地数据库路径，放在仓库、共享区与打包范围之外。角色 engine 或 review 固定在调用端。事件字段直接从已有记录映射，缺少可信来源的检查保留未知，不要求负责人另写报告。只在已有事件边界调用，异常不影响原工作。无需每条命令调用或把正常返回值送进模型。

```python
# 模块从本地已审核目录导入。变量由原有程序提供。
import audit

# 原派工记录已持久化，复用原 sync.py 成功返回的 JSON。
hint = audit.observe(db, role, "begin", {
    "ticket": ticket, "sync": sync_result, "state": checkpoint})
# 仅在原有检查点确实变化时递增序号，第一笔从 0 开始。
hint = audit.observe(db, role, "save", {
    "ticket": ticket, "state": checkpoint, "seq": sequence})
# 接手时重新读取本地权威工单及控制状态，禁止凭旧摘要填充。
view = audit.observe(db, role, "restore", {
    "ticket": current_ticket, "control": fresh_control})
# 交付落盘后调用一次。没有结构化交付则 actual_report 传 None。
hint = audit.observe(db, role, "finish", {
    "ticket": ticket, "seq": sequence, "result": outcome,
    "evidence_sha256": result_digest, "usage": actual_calls,
    "dispatch": observed_choice}, report=actual_report)
```

正常写入返回 None。仅在原记录留存提示，遇到 unverified 保持未知，不重试、不影响派工。如果尚无本侧程序接口，跳过接入并保留原流程。未确认的恢复信息永远不能授予执行权限。撤销时移除调用即可，不重置工作、原有预算或旧票。

## 哪些证据有效

1. **规则回执**。begin 将 sync 的 ready 和 options 固定到任务与尝试。保存版本本身不计采用。finish 使用实际结构化交付中的 ticket（原票全部字段加 ready、mode）和按实际顺序提取的 sections（每项 kind、value）。只比较原本就有的结构，未提供记空。brief、evidence_first、detailed 的可识别顺序见代码 LAYOUTS。报告的逻辑内容和优先级另查。只在有同等可选项时传 dispatch，例如 {"tied":["integration","counterexample"],"selected":"integration"}。不要用期望值代填实况。上述验证依赖本地输入真实，不能证明因果或成果质量。
2. **中断后恢复**。先用 pending 查未结票。再用权威登记取回当前 ticket 和 control，后者含 pinned（该票规则版）、seq、pending、paused、authorized、budget_available、inflight。只有版本、待办、序号一致且未暂停、有权限、有预算、仍在途时才给出 reconstructed。闭票返回 closed，其他情况为 hold 或 unverified。根据返回的本地索引读回原件并核对，不重复派发。若缺现有接手入口，工具本身不能感知上下文压缩。
3. **资源审计**。只收实际调用明细，包含 id（本范围唯一）、scope（development 或 product）、arm（实验组或工作类别）、model、effort、input、output。未知传 null，无数据用空数组。只交每次增量，含失败、取消和重试已用量，禁止填累计快照或把缓存子项再加一次。汇总仅覆盖已记录调用，usage_coverage 给出有记录的闭票数。decision 任务出现 low 或 minimal 时只提示复核，不推断模型质量和费用。
4. **重复工作**。同目标、候选、判据、输入、工作、方案及依据的普通任务并行时提示检查。相同结果与证据第二次成功提示复用，第三次相同失败或受阻提示查重试。对照、计划复测、独立复核豁免。使用稳定结果摘要，时间戳等易变字段留在原始证明，变动的摘要可能漏检。仅本库内可见，不跨评测隔离区。提示只用于调查，不自动终止工作。

## 输入约定与回读

ticket 取本地固定短标识，字段示例见 [测试](test_audit.py)。role、task、attempt 标识一次尝试。goal、candidate、criteria、input、work、variant、basis 分别表示目标版本、候选版本、判据版本、输入版本、工作种类、实验配置和继续依据。risk 可用 routine、decision、unknown。purpose 可用 work、replicate、control、independent。state 仅保存 next、pending（数组）、decision、evidence 四类本地引用。序号与状态变更对应。标识仅用字母、数字、下划线、点、加号、连字符，最长 128 字符。不得输入对话、正文、密钥或敏感路径。

result 可用 success、failure、blocked、cancelled。result_digest 为稳定结果的 SHA-256 小写十六进制。命令行 finish 用 --evidence 指向真实本地文件自动计算摘要，--report 可选。begin、save、restore、render、finish 通过标准输入接收单个 JSON，参见 [完整进程示例](verify_orders.py)。render 仅用于已有结构化交付程序，不得将事后按预期重新生成的演示报告冒充现场交付。默认 replay 与 live 分库。所有回执留在本地，禁止将数据库与输出提交到项目。

```sh
python -I -B -S -X utf8 audit/audit.py pending LOCAL_DB --role engine --mode live
python -I -B -S -X utf8 audit/audit.py summary LOCAL_DB --role engine --mode live
```

真正上线的验收以本侧下一张真实工单为准。核对原任务号和实际交付、重开后的待办、用量覆盖和失败反例。只报告能证明的部分。模拟测试与另一角色的通过记录均不能代验。
