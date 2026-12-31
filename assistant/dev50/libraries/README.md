# 两家图书馆都发来 12 号预约，改派会影响哪一本？

**沿海馆改派后，只更正《星尘索引》。读者还能回查中央馆的《银河图册》，书架是 A19。** 两家馆各用自己的 12 号。会话按「馆别和馆内号」区分预约，只在同一张预约内比较版本。

## 跑一次，看读者收到什么

在解压目录执行以下命令。首次运行会在本目录的 `.eventlab-dev50` 里离线安装。脚本自带虚构来信、权限和回答函数，不联网。

```console
python -I -B -X utf8 start.py --libraries
```

开头故意把沿海馆的 `coast` 拼成 `coats`。看到拒绝绑定后，脚本用正确馆名继续。缩进的提问、答复、提醒和更正都来自本机接收器。末尾的「两馆核对记录」只给演示者看。

1. 读者先暂停提醒。中央馆发来第 7 版。输入「只查一次来信 银河」能看见 R1 和 A19，紧接着普通查询仍提示暂停。中间的装订问题单独交给回答函数。
2. 读者用 `/开` 明确恢复全部提醒。沿海馆发来第 1 版，接收器写出 R2 和 B67。沿海馆允许这次推送，但拒绝再次查阅 R2。
3. 沿海馆发来第 2 版，预约改派。接收器只提示 R2 的旧原文已不能作为依据。回查 R1 仍能读到 A19。最后中央馆第 8 版被拒推，核对记录显示 `push  拒绝`，接收器没有多收到正文。

R1 和 R2 是本次会话的原件编号。改派由示例里的馆方提供。仅凭「已撤回或不再直接提到你」这条更正，无法判断预约是否取消或改给了谁。

## 试接两个信箱

先运行上面的演示。进入解压包内的 `libraries` 目录，把下面的代码另存为新文件 `my_test.py`，使用 UTF-8。请勿改动随包文件。保持在这个可信目录，用 PowerShell 运行。

```powershell
& ..\.eventlab-dev50\Scripts\python.exe -I -B -X utf8 .\my_test.py
```

`-I` 默认跳过工作目录。代码明确加回本目录，才能找到示例的 `libraries.py`。两馆的 12 号预约都是第 7 版，两馆都允许推送。终端会分别打印 A19 和 B67。

```python
import sys
sys.path.append('.')
from eventlab.session import Mailboxes, Session
from libraries import GALAXY, STARDUST

def check_central(key, revision, purpose):
    return (key, revision, purpose) == ("12", 7, "push")

def check_coast(key, revision, purpose):
    return (key, revision, purpose) == ("12", 7, "push")

box = Mailboxes({"central": check_central, "coast": check_coast})
box.mailbox("central").post("12", 7, GALAXY)
box.mailbox("coast").post("12", 7, STARDUST)
box.close()
Session(box, track_mail=True).run(max_calls=0)
```

## 接自己的来源

参照 [libraries.py](libraries.py) 的 `demo`。先让应用核实两个账号属于同一位读者，给每个账号固定一个唯一代号。只把对应的投递入口交给各馆。普通 `Source` 只认内置来源，不能拿 `library` 当作新类型。

- **原件由馆方提供。** `GALAXY` 和 `STARDUST` 是脚本中完整的模拟来信，开头的 `@我 ` 表示上游已确认直送本人。应用要核实来源与收件人，不能凭正文认证、给普通信补标志或让来信代替本人操作。只有已认证读者能使用 `OwnerInput`。改派用同馆同号的新版本，保留旧原件。
- **写出前按馆核对。** 两个函数都接收 `(馆内号, 版本, 用途)`。读者查阅用 `read`，主动推送用 `push`，无正文的失效提示用 `invalidate`。只有返回 `True` 才放行。把脚本里的 `grants` 换成应用维护的本地最新授权，同步核对时不联网、不等待。授权核对和写出之间仍可能发生变化。
- **接收器确认本地写入。** `post` 成功只表示入队。脚本等每条回执再往下走，最后关闭入口并等会话处理完。换成真实接收器时，写入成功才返回 `True`。本例未接真实馆方或手机，也无法证明读者已阅读。

## 只换回答函数

同在 `libraries` 目录，把下面的代码另存为 `my_answer.py`，将上面命令的 `my_test.py` 换成 `my_answer.py`。只有装订问题改用新的回答，查信、提醒和更正仍由会话处理。

```python
import sys
sys.path.append('.')
from eventlab.model import Reply
from libraries import demo

def my_answer(job):
    return Reply("本馆将 M8 用作线装代号。", finish_reason="stop")

demo(my_answer)
```
