# 按任务边界维护，按角色核验

这是 `coordination-observer` 的管理工具。只用于获准的本地维护。分支由 [coordination-audit](https://github.com/ingijy/agent-event-lab/tree/62e0685d676616c460c282790da7fe09ba99b9b2/audit) 派生。产品分支、原有派工、正式评测、暂停、授权、预算和旧票保持原样。不要将观察结果作为恢复指令。公开仓库仅保存通用工具、说明和合成测试。

## 三类改动

|目的|维护者做什么|本机会怎样|
|---|---|---|
|改汇报顺序、并列优先级或已有推理偏好|按[偏好说明](POLICY.md)只改 coordination 的固定 JSON|已接入角色在正常边界取数，程序差异单独待审。仅给新票固定选项|
|改管理逻辑|在本分支独立提交，更新 [release.json](release.json)，逐项审阅、测试并核对完整提交|下载到独立目录，保持不可用，直到本机维护者批准。原票继续用原版|
|改权限、费用、停复工、范围、目标或判据|使用现有授权渠道|程序无此接口|

## 已安装时

以下用 `ROOT` 表示本地可信安装目录，命令在该目录运行。角色换成自己的 `engine` 或 `review`，禁止读取另一方目录。所有 Python 调用都使用隔离模式和标准库。没有常驻、计时器、模型调用或唤醒。无边界时无刷新。

~~~sh
python -I -B -S -X utf8 guardian.py status --root .
python -I -B -S -X utf8 guardian.py check --root . --role engine
python -I -B -S -X utf8 guardian.py preview --root . --role engine
python -I -B -S -X utf8 guardian.py stage --root . --role engine
~~~

- `check` 在正常新任务前核对本侧偏好，默认缓存 15 分钟。只将核验成功的输出交给现有 [audit.py](audit.py) 的 begin。原来已有的票用原 ready。程序待审与枚举偏好有效可以同时成立。调用者核实权威控制，任何失败沿用最后确认的决定，禁止用失败输出开新票。
- `preview` 离线构建本侧索引、统计、待核状态 handover.json 和白名单预览。无可靠身份或发生截断时保留既有数据并检查错误。预览不联网，观察器新版本状态可能为 unknown。
- `stage` 只在已获准的相关阶段变化后调用。它在检查暂停与权限的原有流程之外工作，**调用前由可信入口确认本侧允许同步**。观察结果独立于原阶段枚举。内容不变时沿用已核实的回执。程序发现最多每小时一次，失败保留旧版。同步失败保留待发指纹，下一适合的边界重算，同一指纹至少相隔 15 分钟。发生冲突先比较原始提交，禁止盲重试。不可因同步失败阻塞产品工作。
- `STOP` 或 `STOP-engine`、`STOP-review` 标记关闭相应维护动作。业务已有的暂停仍优先，维护者无权恢复业务。维护标记和检查输出都不是业务授权。无首个批准版时保留旧系统。

## 首次准备与换版

可信本机维护者先逐行审查固定的 [guardian.py](guardian.py) 及执行文件，独立复算其 Git 对象。本地引导不自更新。将经批准的引导文件单独存入受控目录，绝不在下载目录中寻找启动脚本。需要 Python 3.10+、Git 与已有 gh 登录。所有本机配置、验证材料与数据库放在代码仓库外，保留原权限。不同角色分开目录及专用副本，保护同一系统账号下的相互访问仍需本机权限管理。

1. 按 [POLICY.md](POLICY.md) 为每侧准备独立的 `ROLE/rules` Git 副本。只在本机写 `ROLE/local.json`。必需字段为 role 和 scope。scope 只包含 project、database、since 与 roots。依次为授权根目录、当前状态库文件名、带时区的统计起点、仅含本角色及经本机核验的根标识的对象。更换负责人或起点时建独立索引，先对照覆盖时间和重复响应，再由维护者决定切换，禁止直接拼加新旧总量。
2. 可选 ledger 指向本侧既有独立工单库。仅工程侧可设置 bundle 与 layout。layout 指定包名全匹配 pattern，含 version 和 n 两个分组，及 bind、result、log、可选 delivery 的受信相对路径模板，支持 {n}、{slot}。新布局未审阅就留空。绝不扫描评测目录。只在已批准的原私有目标存在时将仓库全名 name 和数字串 id 写入本地 target.json。分支固定，远端身份和可见性校验失败禁止发出。
3. 执行 `python -I -B -S -X utf8 guardian.py discover --root . --refresh`。仅从固定公开仓库、固定分支、精确提交读清单和允许文件，检查格式、协议、本地接口、Python、字节大小和逐文件摘要。它不会运行下载内容。无新程序保持原批准。取回失败或不兼容时保留现场。最多容纳 12 个版本及准备目录，达到上限由维护者按本地规则归档。不得擅删。
4. 在**独立且已审查**的同一提交副本内，先核对基线和差异，再运行下列离线测试。逐一核对 release.json 的 SHA-256 与清单内六个 Git 文件的 LF 原始字节、实际测试对象、本地准备目录及审查记录。若涉及接口、数据迁移、隔离和权限变化，先单独评审。单靠摘要无法建立可信来源。

~~~sh
python -I -B -S -X utf8 playbook/test_sync.py -v
python -I -B -S -X utf8 -m unittest discover -s audit -v
~~~

5. 本地维护者在 ROOT 中生成独立测试记录，含 commit、manifest、passed=true 和可复核明细。审阅通过后另写批准记录，仅含 reviewed=true、checks_passed=true、相同 commit 和 manifest、protocol=AEL51-native-4、测试记录原始字节 SHA-256 字段 test_digest。两份文件不允许由待审来源代写。使用完整提交和摘要。

~~~sh
python -I -B -S -X utf8 guardian.py approve --root . --previous CURRENT --approval APPROVAL --evidence EVIDENCE
python -I -B -S -X utf8 guardian.py status --root .
~~~

首次 CURRENT 写 initial。程序仅在当前版本与预期相同且本机证据匹配时原子切换。原票应在其固定环境完成。每次执行重新验文件。损坏时只有可核实的上次批准版可作为后备，后备不发阶段更新。已确认版本有问题时在边界执行 `python -I -B -S -X utf8 guardian.py rollback --root . --previous CURRENT`，核对 status。没有上版就停用新入口并保留旧工具。无需重写分支历史。

## 读懂证据

- [native.py](native.py) 对本机匹配格式的元数据做短时只读事务，按确认根及父子关系选择文件。只解析允许的事件，排除继承记录。逐响应去重，对账单次、累计与最后快照。仍是尽力记录，不能替代服务端账单。记录里的上下文档位不保证每笔后端执行档位。相关字段见 [Codex 版本示例](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/protocol/src/protocol.rs#L2652-L2696)。本地内部格式随版本变化，变更后需复验。
- 只读新增完整行。保存文件位置、标识与首尾锚点，轮换核对旧响应完整行，身份冲突或丢失时回滚。适用于正常追加日志，不检测所有伪造时间或中段原位改写。怀疑时在独立目录重建比对。单行上限 32 MiB，索引上限 256 MiB，保留原件，达到上限先人工审查。缺少明细的会话单列，已记录用量为可见部分，未知保留空值。
- [measures.py](measures.py) 计算角色、时间窗、工具、分布与复查线索。回执延迟只量到父线程记录，不能推出采纳。任务名称的类别只能粗分。同命令多次出现、相同大输出和连续非零返回都需要对照版本、输入、判据、计划内复测和新依据。仅用既有工单与交付确认采用。
- [progress.py](progress.py) 重新构造固定字段，分别写本侧私有汇总。写前两次核身份和私有性，按原文件对象条件更新，再按完整提交读回。本地 delivery.json 记录发送状态，缓存命中无远端复查。工作时间看 as_of，发出时间看 sent_at。检查成功仅代表已绑定的验装记录和日志，direct_links 是结果本身携带包摘要的个数，delivered 还要求独立同包交付记录。旧版成功不可外推。
- [boundary.py](boundary.py) 的 handover.json 永远要求复核。对照旧票、当前实物和上次真实收件，复核角色、授权、暂停、预算、目标、对象、判据、在途和序号。仅将新核实的控制交给原票的 restore。缺项保持挂起。升级、查询和同步均不会自行开票、关票、派工或改产品。

### 原负责人实际运行

只有原负责人自身在可信安装目录按上文原样单独运行 check，再在正常阶段单独运行 stage，二者都有成功结果且角色和当前已批准提交一致，下一次增量观测才能生成 role_use_pair。role_adopted_collector 只指此程序用法。一条命令、子任务、其他目录、维护者运行、普通回显、跨版本和失败结果均不算。采用其他命令形式、流水线、缺历史时保持未知。回执还不证明某次工作已采用每项偏好，须另对工单和交付。禁止为刷回执而专门唤醒角色。
