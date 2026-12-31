# 自己跑一次 dev40 同流对照

在解压的 dev40 试用包内按首页安装到一级虚拟环境，激活该环境。保留配套的同流目录结构，从包含 `joint.py`、`B`、`B2` 的目录运行。只用标准库和已安装的 dev40。入口先核对安装件和随包工具。请保留 `-I -B`，不要加 `-S`。

## 先试一条

```powershell
python -I -B -X utf8 B2/live.py --output sample
```

默认跑 `quiet`、`focus`、一席。受控函数每次等待 260 毫秒，无服务连接、无真实预热，Token 和节省均为未知。每次选择**尚不存在**的输出目录，父目录需已存在。已有文件保留。完整受控对照可用下行。

```powershell
python -I -B -X utf8 B2/live.py --case all --method all --slots 2 --output offline-two
```

场次顺序为 `quiet`、`sound`、`new`。名称仅供选择场景。单席依次跑产品少打扰 `focus`、试验性筛选 `selective`、逐条 `direct`、简单规则 `simple` 和合批 `batch`。双席顺序相反。也可单选一路。每路重建会话。

## 换事件、目标或模型

复制首次运行生成的 `sample/quiet.input.json` 和 `sample/quiet.target.json`，按试用包的 `measurements/portable/README.md` 改写。每份 UTF-8 JSON 最大 256 KiB。判据需与场景名、行号和时间窗对应。若绑定了 `input` 摘要，改动场景后先省略 `--target`，从原始记录的 `input` 取新摘要。不给目标时只核请求、计量和收件，不判任务成败。

```powershell
python -I -B -X utf8 B2/live.py --input my.json --target my.target.json --method all --output custom
```

只使用已获准提供给模型的合成资料。原始记录含输入、提示、模型答复和收件文字。实模需自行准备**可信的本机服务**，支持 `127.0.0.1` 的流式聊天接口、结构化输出和逐次用量。下行模型名与端口仅为示例。请换成服务中已有的模型与实际端口。

```powershell
python -I -B -X utf8 B2/live.py --case all --method all --model your-local-model --port 12345 --slots 1 --output local-one
```

同时显式提供 `--model`、`--port` 和 `--slots` 才能实调。入口不安装、不下载、不启停服务。每次只测一档，席位只约束客户端并发。复现者需另行确认服务实际容量、模型版本、上下文和负载。要测双席，请先确认另一场独立的双席服务条件，再显式指定 `--slots 2` 和新输出目录。每次实模执行只预热一次，内容为“只回复一个好字。”。预热另列，业务请求最多输出 256 Token，开启结构化事件判断，关闭替换时主动取消。

## 核对结果

- `plan.json` 记录条件。每路先写 `场次-方法.json`，再写 `场次-方法.score.json`。原始记录的 `receiver` 是接收器实际写入，`requests[].chunks_us` 是实调时非空白片段回调的相对微秒时刻。审计中的 `stream_est` 仅按整毫秒首段延时估算，不能当作 GPU 利用率。
- `warm.json` 与 `charges.jsonl` 仅实模生成。后者按调用编号记录发起和完成或失败，含预热。不要把它与原始请求重复相加。`summary.json` 的 `savings` 只在实模同场、同档五路齐全且用量可核时，按 1 减业务用量与逐条用量之比计算。目标是否交对另看 `status` 和 `metrics`。
- 退出码 0 表示已核且给定目标均通过，或未给目标。1 表示运行完成但有策略未达标。2 表示参数、环境、运行或核账错误。开始运行后的异常保留已有原始文件及 `failure.json`，不补成完整结果。缺用量不推算节省。
