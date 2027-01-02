# 实验与复现

**当前发布快照**　[dev54 原始记录](https://github.com/ingijy/agent-event-lab/tree/40501cea226ca47c4d28084f8d41add09286e658/assistant/dev54/comparison/results) · [配对复算与预期输出](../benchmarks/README.md)

在 Linux、Python 3.12 的独立空目录解压两包，核验清单中的整包 SHA-256，运行三源试用并从已有输出复算。未重新调用模型。比较器故障注入中，单场多发数加一会显示对应变化，单路输入指纹改变会中止比较。

## 历史复现 · dev39

[Agent Event Lab](../README.md)　 /　 实验与复现

# 选择你想验证的结论

在仓库根目录使用 Python 3.10 以上版本。以下命令不需要外部服务。可用 Windows 的 `py` 替换 `python`。

## 01　现在的源码能更正哪几条指示？

```sh
python -B -X utf8 -c "from evidence.reassign import run, audit; print(audit(run()))"
```

实际运行首页的[剧团交接](../evidence/字幕预设.md)。核对返回值中的 `passed`、`total` 和 `failures`。39 项是一次连续操作里的检查点。原始记录见 [dev38](../evidence/raw/dev38-C.json) 与 [dev39](../evidence/raw/dev39-C.json)。

## 02　原先公布的数字能从收件记录算回来吗？

```sh
python -I -B -S -X utf8 evidence/score.py
```

脚本校验输入摘要，从已有收件与模型输出重新计分，和[原汇总](../evidence/summary.json)逐项核对。它不会重新调用模型。复算成功意味着连失败也能复现。

| dev39 的实验 | 结果 | 还不能说明什么 |
| --- | --- | --- |
| [恢复提醒](../evidence/字幕预设.md) | 3 条失效指示得到更正，另 1 条保留 | 仅一次交接，不能外推到新行业 |
| [古籍校勘](../evidence/校勘预设.md) | 获准补答 9/10，回答后改口 0/3，权限限制及提示 4/5 | 对口语和动态保密规则仍不可靠 |
| [放映室满载](../evidence/放映预设.md) | 两个模型分别限制 1 或 2 个席位。四场读数和急件都及时，后台答案仅 1/6 达标，整场 0/4 | 未同时测逐条直推，不能推算节省比例 |

## 03　到底省了多少模型用量？

[dev36 修订一的六路对照](https://github.com/ingijy/agent-event-lab/tree/380a07ce78b42f26b270cda157fd1c314051b183/assistant/dev36r1/measurements)使用同一本机 8B 模型，逐条判断外部信号并计入普通问答，和少打扰策略比较。并发 1 和 2 分档核算，下表数值在两档相同，不合并计数。用量不含预热。

| 合成输入 | 逐条调用 Token | 少打扰 Token | 降幅 |
| --- | ---: | ---: | ---: |
| 五场回归合计 | 10,328 | 435 | 95.79% |
| 其中的简短场 | 269 | 87 | 67.66% |
| 其中的刷屏场 | 4,619 | 87 | 98.12% |
| 另两场换流 | 5,310 | 180 | 96.61% |

各场只跑一次。五场计入各一次预热后降幅为 94.16%。这里只对照相同输入下的逐条调用，未测完整 Linger 产品。要复核历史版本，请按[原整包说明](https://github.com/ingijy/agent-event-lab/tree/380a07ce78b42f26b270cda157fd1c314051b183/assistant/dev36r1)运行 `start.py --measure`，不要混用 dev39 源码。

## 04　完整检查公开工作树

```sh
python verify.py
```

运行演示、历史记录复算、[九例判断](../study/check.py)、[工单复核单测](../review/README.md)、源码回归和模拟调度。少数接口用本机回环服务。测试会重现已知失败，不能作为产品验收结论。

**档案缺口**　[原 dev39 开发包](https://github.com/ingijy/agent-event-lab/tree/380a07ce78b42f26b270cda157fd1c314051b183/assistant/dev39)的部分旧测试依赖未随包提供的历史采集文件。整理时有 41 项因这些文件缺失跳过。用 `python -B -m unittest discover -s tests -v` 查看具体文件名。原断言保留，补齐对应文件后自动启用。需要另外核验旧实验汇总时运行 `python verify.py --archive`，当前公开数据不足以通过该项。dev39 的 [inputs.json](../evidence/inputs.json) 所列文件则必须齐全，复算不会跳过。

## 版本索引

- [最早的回放引擎](https://github.com/ingijy/agent-event-lab/tree/3927f47b37f9482bab432d2225e7034af450f342) · [返修台与工单](https://github.com/ingijy/agent-event-lab/tree/72990700a428913ac52cb4f30364dabbe1b4cf58) · [混合工单复查](https://github.com/ingijy/agent-event-lab/tree/784a92189f30d6e5f33a25f1078473bf842daed4/mixed)
- [dev36 试用版与 dev38、dev39 开发包](https://github.com/ingijy/agent-event-lab/tree/380a07ce78b42f26b270cda157fd1c314051b183/assistant) · [开发包校验值](https://github.com/ingijy/agent-event-lab/blob/380a07ce78b42f26b270cda157fd1c314051b183/assistant/SHA256SUMS)

主分支选用 dev39 的源码和对应证据，省去重复源码与安装件。早期 study 和 review 保持原路径。历史材料保留各自的输入、版本与运行约定。
