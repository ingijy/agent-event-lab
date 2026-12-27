# 只更新下一项工作的偏好

云端维护者在公开仓库 `ingijy/agent-event-lab` 的 [coordination 分支](https://github.com/ingijy/agent-event-lab/tree/coordination/playbook) 修改 `playbook/preferences.json`。本机已接入新版读取器的角色，在下一次自然工作边界核验。现有任务保持原版。没有调用就没有检查，缓存也不能证明远端没有变化。

## 日常修改

1. 先核对分支最新提交和文件原文，只改所需角色的选项，保留 `protocol=AEL51-native-4` 及另一角色。每次发布前对照最新分支，若已有新决定，重新核对后在其上提交，禁止强推。
2. 将以下三项限定在本机已允许的取值内。两侧共用一个严格校验的文档，任一角色字段不合法都会拒收本次文档。修复时追加提交，不重写历史。
3. 确认远端文件与预期一致。再按角色查实际使用的新票和相应交付证据。若无人开新票，采用状态仍未知。

| 字段 | 取值及作用 |
|---|---|
| `report` | `brief` 先给结论，`evidence_first` 先给证据，`detailed` 展开条件与限制 |
| `priority` | 同等就绪时可优先 `user_impact` 用户影响、`counterexample` 反例或 `integration` 集成 |
| `reasoning` | `by_risk` 按风险分配、`inherit` 沿用设置、`strong_for_decisions` 在已有权限和额度内优先加强关键判断。实际模型、档位及开销仍需运行证据 |

例如上一条提交修改了 `sync.py`，下一条只把工程的 `report` 改为 `evidence_first`。新版可以同时给出 `program_status=review_required` 和 `status=ready_next_task`。工程下一票可用新汇报顺序，评测的偏好不动。两边运行的程序均不变。旧版 `sync.py` 可能仍停在待审，不能仅凭云端这次提交声称两个原会话都已升级。

## 本机维护入口

使用已在本机独立审查和固定版本的 `policy.py`。要求 Python 3.10 以上及近期 Git。每一侧使用本侧获准联网的独立协作副本，禁止指向产品、旧规则副本、共享工作树或正式评测环境。不要新增网络权限、后台任务或会话。安装和换版由可信的本机管理入口统一核验。

本版只接受 `coordination` 分支的本地 HEAD 为 [b55d70c128e66f61514bc9c215911448cb97e8eb](https://github.com/ingijy/agent-event-lab/commit/b55d70c128e66f61514bc9c215911448cb97e8eb)。首次另建空白专用副本，可在经批准的位置使用以下命令。它们只把审查过的基线检出到新目录。若远端分支已前进，仍固定本地基线。先确认命令中的目录尚不存在，初始化失败时保留现场。

~~~sh
git init -b bootstrap ael-policy-engine
git -C ael-policy-engine -c credential.helper= -c core.hooksPath=/dev/null fetch --no-tags --no-recurse-submodules https://github.com/ingijy/agent-event-lab.git refs/heads/coordination
git -C ael-policy-engine -c core.hooksPath=/dev/null switch -c coordination b55d70c128e66f61514bc9c215911448cb97e8eb
python -I -B -S -X utf8 policy.py engine --repo ael-policy-engine --refresh
~~~

评测侧使用独立目录及 `review` 角色。正常读取省略 `--refresh`，每个角色缓存 15 分钟，失败同样缓存。只在已有的开工、回收或交付边界调用。程序只读固定的公开来源，不上传任何内容。保留已核验的任务登记，暂停、恢复、在途、目标、授权、预算和正式判据由可信本地控制独立管理。已知暂停始终优先。

## 读懂结果和恢复

- `base` 是本地审查基线。`observed` 是检查时看到的提交，故障时可能缺失。`ready` 仅标识本侧有效偏好所属提交，通常是最近改变本侧选项的版本。文档、格式或另一角色的单独变化不会抬高本侧 `ready`。版本号无法独自证明行为变化。
- 退出 0 的 `unchanged`、`cached`、`ready_next_task` 均可把输出交给现有 [audit.py](audit.py) 的 `begin` 固定在**新票**。不得修改在途票。对已有票用原来的 `ready` 和重新核实的本地控制调用 `restore`。有暂停、授权不明或版本冲突时保持挂起。只在已有真实交付中验证采用，缺少采用记录保留未知。
- `program_status` 独立标注执行代码和规则是否待审。`review_required` 表示本侧规则、共同约定、程序或未知路径与基线有差异。取完整提交号在独立位置只读比较，切勿运行下载的脚本。展示用 README 及对方单侧说明不触发本侧代码待审。`unchanged` 只说明相对于基线没有检测到这些差异，`unknown` 不代表没有待办。
- 退出 1 的 `keep_previous` 表示本次获取、历史关系、检查、偏好或并发提交未通过。按上次确认信息继续无冲突工作，不将失败输出登记成新票。退出 2 表示本地副本、角色或基线需核实。仓库无法恢复暂停、修改权限、发起派单或触发模型。
- 本侧 Git 引用 `refs/ael-policy-v1/engine/` 或 `refs/ael-policy-v1/review/` 下，`fetched` 可含未经确认的数据，`seen` 指最近完成历史和偏好校验的提交，`ready` 指向本侧有效偏好。经过验证后按旧值共同更新 `seen` 和 `ready`，冲突保留先提交的结果。偏好回退在原分支追加恢复旧值的提交。停用时撤下新版调用，保留本地副本和在途票，沿用最后核实的约定。若需要改程序或协议，走独立审查、离线复验、固定新版本和集中审批流程。

## 离线复验

在本地已审查的同一目录放置本版 `policy.py`、`test_policy.py` 和 [62e0685 的 audit.py](https://github.com/ingijy/agent-event-lab/blob/62e0685d676616c460c282790da7fe09ba99b9b2/audit/audit.py)。测试只在指定实验目录下创建合成 Git 仓库及回放数据库，保留复验现场，无需真实线上改动。

~~~sh
python -I -B -S -X utf8 test_policy.py --fixtures policy-fixtures -v
~~~

观察各测试中实际读取的角色选项、在途与新票的输出顺序、暂停阻断、拒收结果以及并发后的最终版本。合成回放只能证明读取器和本地审计模块可以配合，实际使用仍要分别查两侧现场证据。
