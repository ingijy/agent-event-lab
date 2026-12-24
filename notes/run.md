# 运行与数据约定

脚本在 Python 3.12、Linux 上复验。离线运行无需账户、外部模型或网络。协议测试仅在本机回环地址启动临时服务。未对 Windows 实机或真实手机外设做验收。

## 输入

样例组合由 [feeds.py](../eventlab/feeds.py) 构造。

- 办公消息来自 [office.jsonl](../eventlab/samples/office.jsonl)。合成群聊与用户设置会按到达时间合入。
- [日历截图](../eventlab/samples/board.png) 由本地 [HTML 样例](../eventlab/samples/board.html) 显示后截取。默认核对图片摘要再读已识别文字。使用 `--ocr` 会实际运行 Tesseract，需确保可执行文件及英文数据可用。识别只支持样例布局。预处理在回放计时之前。
- [外接温度探头](../eventlab/samples/probe.csv) 是模拟的数值时间序列，没有读真实设备。设计阈值为连续 3 次不低于 32，回落到 29 或以下解除。模拟未使用麦克风，也没有识别人声。正式接入前需确认硬件和模态口径。

自定义输入用 `python -m eventlab run --input local.jsonl`。每行一件事，按到达时间递增，允许相同时间。输入为可信的离线记录，禁止直接把未经验证的外部载荷当作带权限的记录。

```json
{"at":0,"source":"screen","key":"gate","seq":8,"value":"南门"}
{"at":30,"source":"chat","key":"q","seq":1,"value":"现在去哪个门？"}
{"at":130,"source":"organizer","key":"gate","seq":1,"value":"北门","issued":110}
```

- `at` 为相对到达毫秒，`issued` 为发布时间，默认等于到达时间。每个来源内用 `key` 区分事项，`seq` 为该来源该事项内递增的版本。不同来源不直接比较序号。跨源排序假定发布时钟可信。
- `screen` 和 `organizer` 的 key 为 gate，内容为东门、南门、西门、北门或取消。群聊 group 对 gate 的转述只能提示核实。probe 对应 case，值是用字符串表示的有限数值。
- inbox 或 group 支持以「@我 」开头的直接提及。群聊的每条独立消息应分配不同 key，修订才使用同一 key。chat 是提问，control 是确认后的用户设置，不能由普通消息文字自行升级。程序不校验外部身份。
- 自定义输入和手动插话会自动关闭原场景评分，避免把改过的输入拿旧答案评分。不要提交含真实消息的输入和输出。

## 互动

```sh
python -m eventlab run --scene day --inject "100:接下来1秒，只提醒设备异常" --inject "800:现在去哪个门？"
python -m eventlab run --scene change --method stable --out sample.json
python -m eventlab compare --scene flood --burst 5000 --duplicate 0
```

规则语法限于「只提醒地点变更」「只提醒设备异常」「只提醒直接提到我的消息」「暂停所有提醒」「恢复全部提醒」，支持前缀「接下来N秒」。另有「关注群里关于演示的请求」，其中演示可以替换成其他关键词，以及「取消群聊关注」。新范围对未发通知立即生效。临时范围到期后恢复原设置，不重发已撤下的信息。未知的 control 不改规则，未匹配的命令行插话按提问处理。此版本没有通用的自然语言规则解析器。

## 可选本地模型

仅在本机已有兼容的流式服务且确认模型和使用成本后启用。把示例中的 MODEL_ID 和端口换成实际值。先跑单个小情境，确认模型接受 JSON 选择协议和用量回传后再比较。

```sh
python -m eventlab run --scene two --model MODEL_ID --port 11434 --max-calls 4 --out local-check.json
python -m eventlab compare --model MODEL_ID --port 11434 --slots 1 --out local-1.json
```

只连接本机 127.0.0.1 上的 `/v1/chat/completions`，无自动下载、云端回退或重试。仅支持无需凭据的服务。默认每种方法上限 500 次。比较模式依次测逐条加优先级、固定窗口、按变化和混合调度，固定输入，记录输入摘要。真实测试要轮换顺序、暖机并记录实际模型、量化、硬件和服务设置。客户端限制同时在途的请求数量，服务端实际槽数还需单独确认。服务端本身是否调用云端，请核对其配置。

模型收到观测和规则提取的候选卡片，以 JSON 返回要保留的序号。自由文本不能直接变成提醒。群聊汇总和对话允许文本输出。模拟时选中全部候选，回复来自结构化状态，汇总仅显示样本。各组都使用相同的候选生成器，因此逐条组只能作为本项目的请求调度基线，无法代表原始多模态全量交给模型的能力。

`chat_p95` 是从提问到推理接口首段的 P95，`response_p95` 是到完整回复交付的 P95。用量合计只采信服务返回的输入和输出 Token。任何调用缺用量时总量与节省率均为空，非法模型输出单独记录，不计算该组节省率。请求失败后中止，不回填模拟成绩。离线输出只有请求数、正文 UTF-8 字节和模拟时间。没有测量模型的实际成本。
