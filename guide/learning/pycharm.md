# 在 PyCharm 里第一次跑通知据

从这里开始，你会亲手做一次日常开发。先像接到一条小需求那样，找到「健康检查成功时返回什么」的测试，在编辑器里运行它，顺着断点找到真正返回结果的代码，再改一份练习输入，检查自己的预测。全程不需要数据库、模型账号或正在运行的 API。

**第一次打开学习包。** 以下以中文版 PyCharm 2026.2.2 为例。请先按第 1 步配置学习目录和模块依赖。若左侧能展开 `learning → practice`，直接从第 2.4 节运行检查。第一次接触编程，可以先顺着图认一遍按钮。换电脑、解压学习包或检查异常时，再从第 1 步做。菜单附英文名，Windows 快捷键如有自定义，以菜单右侧显示为准。

![从项目结构中分辨两个模块，配置单向依赖，运行检查并追踪三个断点](figures/pycharm.svg)

## 第 1 步　选对窗口，认清磁盘上两个目录

1. 启动 PyCharm。若自动打开了上次的其他项目，点左上角**当前项目名旁的下拉箭头**。在“最近的项目”里找 `app, zhiju-rag`，看第二行路径应为 `D:\zj-lab\zhiju-study\app`。已打开知据就留在当前窗口。没有最近记录时点“打开…”（Open），也可点左上角三横线 → 文件 → 打开。
2. 若弹出“打开项目”，选**新窗口**。这样上个工程可以继续保留，两个项目各自使用自己的设置。不要选“附加”把知据并到上一个工程。左上角此时可能只写 `app`。左侧看不到文件树时，按 Alt+1 或点最左边靠上的文件夹图标“项目”。
3. **使用 ZIP 的人**先完整解压学习包。在解压的 `zhiju-study` 下应该同时有 `app` 和 `guide`。选择这个 `app` 文件夹打开，不要选单个 `.py`。下面提到的本机路径要换成自己解压的同一套目录。公开源码包只有项目代码，单独的 HTML 可以读代码，两者都没有完整的练习目录。第一次打开工程时先核对来源。电脑上还没有 Python 环境的，先看本页末尾的准备方法。

下图是磁盘目录。读到 `backend/tests` 时，斜线表示再往下一层，先展开 backend 再展开 tests。

```text
工作区或解压后的 zhiju-study
├─ app                         打开的项目，Git 仓库在这里
│  ├─ backend
│  │  ├─ src
│  │  │  └─ zhiju              真实 Python 包
│  │  └─ tests                 项目原有测试
│  └─ docs/examples            公开的星桥手册
└─ guide
   └─ learning                 增加到同一个窗口的学习目录
      ├─ practice              按章运行的小实验
      └─ lab.py                第 14 章的综合回放
```

左边的 Project 窗口相当于文件树，中间是编辑器，底部 Run 看运行结果，Debug 在暂停时看变量。上方运行按钮旁边的名字指向一套保存过的启动方式。它有时仍显示上次的「知据 API」。**第一次练习选中当前文件按 Ctrl+Shift+F10，或在文件里右击选“运行”，并核对名字。** 刚打开新文件就点顶部按钮，可能重新启动了上一个服务。

## 第 2 步　核对 Python 和两个目录

### 2.1 解释器选择已有的 zhiju-rag

解释器是实际执行 Python 的程序。不同解释器装的包可以完全不同。同一个文件今天可以运行，在另一个项目报「找不到 fastapi」，先查底部状态栏或设置里的解释器路径。

1. 按 Ctrl+Alt+S 打开“设置”（Settings）。点左上角 `Python` 左边的小箭头，点“解释器”（Interpreter）。有些版本要先展开“项目”。不必先猜英文关键词。
2. 如果中间有 `app` 和 `zhiju-rag` 两行，**分别点一次**，看每一行右侧顶部“Python 解释器”的路径。两处都应选择自己创建的 `zhiju-rag` 环境中的 Python 解释器。下拉框可能只显示环境目录和 `3.14.9`。底下已经能列出安装好的包时不必重装。换电脑时以自己的路径为准。
3. 若已有环境未出现在列表里，点“添加解释器” → “添加本地解释器”（Add Local Interpreter），选择已有环境（Select existing）和 Conda，指定 zhiju-rag。未识别时浏览到 Conda 可执行文件。只有创建新环境的选项时，先核对选择的类型。选好后点“应用”，等待索引结束。
4. 注意两处同名的 `zhiju-rag`。中间列是 **IDE 模块**，指一组由 PyCharm 一起管理的文件。右边路径中的是 **Conda 环境**，决定谁来执行程序和能用哪些已安装的包。两者同名也需要分别检查。参见 [JetBrains 解释器设置](https://www.jetbrains.com/help/pycharm/configuring-python-interpreter.html)。

**编辑器说“未为 zhiju-rag 配置 Python 解释器”，为什么还能跑？** 本机在新解压的工程中同时看到了这条黄条和运行成功的 API。分开检查下面两处，就能判断缺哪一步。

| 想确认什么 | 到哪里看 | 怎么处理 |
| --- | --- | --- |
| 编辑器打开 `health.py` 时用哪个环境分析代码 | 在“设置 → Python → 解释器”选中后端模块 `zhiju-rag`，核对右侧路径 | 若显示“无解释器”，选上面已有的 Conda 环境并应用。只给 `app` 选过一次时，还要检查后端那一行 |
| 这次点绿色三角或小虫子时由谁运行 | 顶部配置名 → 编辑配置 → 选当前配置，查看解释器一栏。再看 Run 第一行的 `python.exe` 路径 | 配置可以单独指定解释器。本机的迁移和 API 都已指向 `zhiju-rag`，所以即使黄条还在也能启动。两处尽量选同一环境 |

再运行一次 [check_setup.py](practice/check_setup.py)。把它打印的“解释器”和“实际找到的 zhiju”配对看。前者确认 Python 环境，后者确认导入的是这份解压目录里的代码。若两者指向预期位置，就无需因为一条黄条重装依赖。若左边只有 `main.py`，没有 `backend` 和 `compose.yaml`，先回到“打开”选择解压出来的 `app`，检查是否误点了“新建”。

### 2.2 看源码根，先认出真正的后端

保持设置窗口打开。左栏展开“项目: app”，点“项目结构”（Project Structure）。在本机，“标记为”和“添加内容根”直接显示在这个页面。无需另找名叫 Sources 的分页。顶部“使用基于 pyproject.toml 的项目模型”保持原状。

| 看到的中间列 | 选择哪一项 | 正常画面与动作 |
| --- | --- | --- |
| 有 `app`、`zhiju-rag` 两项 | 先点 `zhiju-rag` | 根路径末尾是 `app\backend`。下方 `src` 是蓝色文件夹，右边“源文件夹”下有 `src`，检查到这里就停。下一节要切回 `app` |
| 只有 `app` 或没有中间列 | 保持当前项目 | 根路径末尾是 `app`。展开 `backend` 找到 `src`，检查是否已经标蓝 |

若未标蓝，选中 **src**，再点“标记为”旁的“源代码”。也可确定退出后，从项目树右击 src → Mark Directory as → Sources Root。已经标好时不要再次切换。等待索引完成，先不用为每条下划线安装软件包。

为什么选到这一级？执行 `from zhiju.settings import Settings` 时，Python 会在可搜索目录下面找 `zhiju`。`src` 的下一级恰好是它。选 backend 会多一层，选 zhiju 则会再向下找一层。不要选 `backend/build/lib`，那里可能有一份打包时生成的同名文件。

### 2.3 添加学习目录，并让练习能找到后端

**第一件事，让文件显示出来。** 如果项目树已经有 learning，跳到下面的“第二件事”。若要添加，按这个顺序操作。

1. “设置 → 项目: app → 项目结构”，中间列**选 app**。确认右侧已有根路径末尾为 `\app`，而非 `\app\backend`。只有一个项目时，仍在当前页操作。
2. 点靠右的“＋ 添加内容根”（Add Content Root）。弹出的“选择内容根目录”有可能从 PyCharm 的安装目录开始，靠“往上一层”会走错。按 Alt+D，确认最上方地址栏整段变蓝。粘贴 `D:\zj-lab\zhiju-study\guide` 后按 Enter。ZIP 读者用自己的 `zhiju-study\guide` 完整路径。右上角的小框只在当前目录里搜索。
3. 在文件列表里**单击** `learning`，让这一行变蓝。点右下角“选择文件夹”。核对右栏同时有 `…\app` 和 `…\guide\learning`，中间能看到 figures 和 practice。若只看到一堆 `.py`，可能选深了一层。不要选整个工作区、`.local` 或单独的 practice。
4. **遇到空白面板怎么办？** 本机曾经在 `zhiju-rag` 下添加 learning，右侧变成空白，点“应用”“确定”也无法完成。点“取消”离开这次未保存的设置，再打开项目结构，重新选 `app`，按上述步骤操作。先检查已有列表，避免重复添加。无需删除模块或重建 `.idea`。

**第二件事，让练习能导入后端。** 在有两个模块的项目里，这是单独的一步。

1. 在“项目结构”下面点**项目依赖项**（Project Dependencies）。中间列往往会重新选择第一项，再核对一次。
2. **左选 `app`，右勾 `zhiju-rag`**。把它读作“运行 app 里的练习时，也要用到 zhiju-rag 的代码”。方向只需这一条。只有一个模块、练习和源码都由它管理时，跳过依赖设置。
3. 点“确定”。在左侧“项目”树里点开最外面 `app` 左侧的小箭头。现在同一层会出现两个节点。若打开后只看见最外层的名字，先将它展开。

```text
app                         PyCharm 窗口里的分组
├─ app                      路径结尾是 \app
│  └─ backend               往下找 src 和 tests
└─ learning                 路径结尾是 \guide\learning
   ├─ practice              往下找 check_setup.py、p00_python.py 等
   └─ lab.py                与 practice 同级
```

**为什么看得到文件还会报错？** 内容根决定项目树显示和索引哪些文件。源码根指出包从哪一层开始。项目依赖项决定一个模块是否用得到另一个模块提供的源码。工作目录是程序解析相对路径的起点，练习另用 `Path(__file__)` 从脚本位置查找手册。把 learning 加为内容根不会把资料复制进业务仓库，也无需改系统环境变量。参见 [JetBrains 项目结构说明](https://www.jetbrains.com/help/pycharm/configuring-project-structure.html)。

### 2.4 运行第一次检查，读懂结果

1. 在 PyCharm 的“项目”树里找到 `learning → practice → check_setup.py`。可按 Ctrl+Shift+N，输入 `check_setup.py`，选旁边有 `practice` 的结果，按 Enter。阅读器里点 [check_setup.py](practice/check_setup.py) 只会展示源码。
2. 单击项目树中的文件，按 **Ctrl+Shift+F10**。也可双击打开，再在编辑区右击选“运行 'check_setup'”。若顶部仍写着“知据 API”，先别点旁边的绿色三角。运行后，顶部名称应切换成 `check_setup`。
3. 底部可能原来开着“终端”。本次看的是**运行**窗口中的 `check_setup` 标签，里面的路径和输出由 PyCharm 自动显示。等出现退出代码，若只见最后几行，在输出区向上滚动。

在底部 Run 窗口从上往下核对四个地方。

| 看哪里 | 预期结果 | 不符时的第一步 |
| --- | --- | --- |
| 解释器和 Python 版本 | 是刚才选中的解释器，项目基线 3.14.9 | 从 Run → Edit Configurations 选中本次的配置，核对解释器，别只看项目默认值 |
| 503 所在行 | `[9]` | 先看脚本是不是仍在 learning/practice 下。确认完整解压了 app/docs/examples |
| 实际找到的 zhiju | 指向这份 app 下的 `backend\src\zhiju\__init__.py` | 若指向另一份工程，检查源根和运行配置中的 PYTHONPATH，别给错误的工程打断点 |
| 最后一行 | 基础检查完成，进程正常退出 | 若报缺 pytest、httpx 等，先核对解释器，再按本页末尾的新环境说明处理 |

**从最后一条报错往回查。** 本机第一次运行已经打印 `503 所在行 [9]`，下面却出现 `ModuleNotFoundError`，退出代码是 1。这说明读文件成功，后面的导入检查失败。保持原来的环境、工作目录和蓝色 src，只补第 2.3 节“项目依赖项”里那一勾，再运行同一个脚本，就能看到 `实际找到的 zhiju` 和退出代码 0。不要看到 9 就当整段成功。

若仍有问题，先读最后一条异常，再点上方带文件名和行号的链接回到出错语句。按顺序排查。

- `FileNotFoundError` 表示定位样例失败。检查脚本位置是否仍是 `guide/learning/practice`，再检查同级 app 下的公开手册。确认没有将 ZIP 的练习与本机的另一个项目拼起来。
- `ModuleNotFoundError` 指向 `zhiju` 时，先查两模块的依赖方向、蓝色 src，再打开“运行 → 编辑配置”（Run → Edit Configurations），选中 **check_setup**，查看“将源根添加到 PYTHONPATH”（Add source roots to PYTHONPATH）。在本机，窗口下方显示这枚标签就表示已启用，点旁边的小 × 会把它移除。若没有这枚标签，先看右上角“修改选项”（Modify options）。最后才考虑在这份练习配置的环境变量表格加一行 `PYTHONPATH`，值为本份 `app\backend\src` 的绝对路径。单次配置不会自动修复下一份脚本。
- `RuntimeError` 提到另一份代码，比较“练习所在工作区”和“实际找到的 zhiju”两条路径的开头。若不同，先纠正内容根或当前运行配置里遗留的路径。给另一份源码打断点会一直等不到。
- 如果错误点名 `pytest`、`fastapi`、`httpx`，回到 2.1，重点核对 **app** 的解释器。它们是环境里安装的第三方包。只有确认选对环境仍缺包时才看文末。

## 第 3 步　第一次跑项目里的测试

一个测试也是一段 Python。它准备输入，执行要检查的行为，再用 `assert` 判断实际结果是否符合预期。pytest 会找到并执行这些函数。这里用测试进程内部的客户端和应用互相通信，不需要提前开服务。

1. 按 Ctrl+Alt+S，展开 **Python → 工具 → 集成工具**（Integrated Tools）。若出现两个模块，选 `zhiju-rag`。找到“测试”下的“默认测试运行程序”。本机显示“自动检测 (pytest)”，可以直接用。若选成了其他工具且本环境已装 pytest，再选 pytest 并确定。参见 [PyCharm 的 pytest 设置](https://www.jetbrains.com/help/pycharm/pytest.html)。
2. Ctrl+Shift+N 输入 `test_health.py`，确认是 `backend/tests` 下的 [test_health.py](../../app/backend/tests/test_health.py)，按 Enter。若顶部只有 `import ...`，这是把几行导入折叠起来了，不影响行号。按 Ctrl+F 查 `def test_health_returns_ok`，找到后按 Esc 退出查找。
3. 点**第 12 行**函数名左边的绿色三角。点第一项“运行”。在本机菜单里名称缩成了 `tests.test_health.te…`，没有直接写 pytest，顶部随后显示“……的 Python 测试”。第 22 行的三角属于另一项测试。不要选择整个 tests 文件夹。
4. 在“运行”里找 `Launching pytest`、`tests/test_health.py::test_health_returns_ok`、`collected 1 item`、`1 passed`。两段冒号前面是文件，后面是这次只跑的函数。左侧如果只写着“测试结果”，点它上方工具条里的 **✓** 显示通过项，再逐层展开 `tests → test_health → test_health_returns_ok`。本机最初就只显示了根节点。
5. 只有“退出代码为 0”却看不到上述收集和通过信息，可能把文件当普通脚本启动了。点回第 12 行的小三角。出现 `failed` 时，先找最后失败的 `assert` 对比实际值和期望值。`skipped` 表示这项被跳过。编辑器右上角的黄色检查计数也不能当成失败的测试数。

**先读 14～19 行。** `Settings(_env_file=None)` 让这次构造设置时跳过本机配置文件。`create_app` 创建应用。`with TestClient(...) as client` 在这段缩进中准备并管理测试客户端。`client.get("/health")` 发出一次询问，把返回的响应交给 `response`。离开缩进时客户端收尾，返回的对象仍可读取。接下来三条断言分别要求请求成功、缓存不要保存这份回应、正文只有约定的健康状态。

## 第 4 步　让程序停下来，看到请求和回答

### 4.1 先设完三个断点，再启动调试

断点是让程序**在执行某行前暂停**的标记。普通“运行”会略过它。“调试”才会停。行号以这份归档为准，改过文件时优先按语句找。

1. 在刚打开的测试里，点击第 **15** 行与第 **17** 行行号旁的空白边栏，分别确认出现红点。也可把光标放到对应行，按 Ctrl+F8 切换。注意第 12 行绿色三角是启动按钮。
2. Ctrl+Shift+N 输入 `health.py:18`。选旁边标 `zhiju.api.routes` 的 [health.py](../../app/backend/src/zhiju/api/routes/health.py)，按 Enter。底部路径应经过 `backend → src → zhiju → api → routes`。本机还列出了 `p01_health.py`、`test_health.py` 和 `build.lib.zhiju.api.routes`，这些都跳过。若快捷搜索没有定位行号，打开文件后按 Ctrl+G，输入 `18` 再回车。
3. 确认光标所在行为 `check_health` 中的 `return {"status": "ok"}`，按 Ctrl+F8 出现第三个红点。文件下半段是数据库健康检查，本次不会到那里。
4. 点回上方 `test_health.py` 标签，再点第 12 行绿色三角，选第二项**调试**。若顶部已是刚才通过的单条测试，也可用 Shift+F9 启动所选配置。首次看到 `debugpy`、`collecting ...` 是在启动调试器和收集测试。等到编辑器出现整行高亮再操作。

### 4.2 走完三次暂停

在底部“调试”窗口选择 **线程和变量**。左边列出正在执行的函数，右边是当前函数能看到的值。要看程序打印了什么再切到“控制台”。若“仅调试我的代码”提示挡住面板，可点“知道了”，不用更换调试器。

| 暂停顺序 | 哪一行亮了 | 在本机看到什么 | 做什么 |
| --- | --- | --- | --- |
| 第一次 | `test_health.py:15`，`response = client.get("/health")` | `MainThread` 下的 `test_health_returns_ok`。右侧已有 `client`，还没有 `response`，因为请求这行还没执行 | 按一次 F9，等下一行高亮 |
| 第二次 | `health.py:18`，`return {"status": "ok"}` | 本机切到 `AnyIO worker thread` 的 `check_health`，右侧显示“变量不可用”。这个函数没有参数和局部赋值，会直接返回一个字典。这里找不到测试里的 client 很正常 | 读出这行将返回什么，再按一次 F9 |
| 第三次 | `test_health.py:17`，`assert response.status_code == 200` | 回到 `MainThread`，出现 `response = <Response [200 OK]>`。此时请求已结束，三条断言还没执行 | 先停住，做下面的求值，再继续 |

本机当前行是蓝色高亮，主题不同颜色会变。按 F9 后变量表可能先清空一会儿，等新的文件名、函数名和高亮行出现再按键。连按三次会越过想看的位置。

### 4.3 在第 17 行亲自检查三个值

按 **Alt+F8** 打开“求值”（Evaluate Expression）。点上方“表达式”框，若已有内容，先在这个框里 Ctrl+A。把下面这一行完整填进去，点“求值”。不用复制到源文件。

```python
(response.status_code, response.json(), response.headers["cache-control"])
```

圆括号和逗号把三个值按顺序装进一个元组。点“结果”旁的小箭头展开。编号从 0 起，所以看见 0、1、2 一共三项。也可以每次只填其中一项。

| 编号 | 输入 | 预期与含义 |
| --- | --- | --- |
| 0 | `response.status_code` | 整数 `200`，请求成功 |
| 1 | `response.json()` | 字典 `{'status': 'ok'}`，把收到的 JSON 正文读成 Python 对象 |
| 2 | `response.headers["cache-control"]` | 字符串 `'no-store'`，服务器要求不要存储这份响应 |

若看到 `NameError`，核对是否还在前两站，或左侧点到了其他函数。求值会真的执行输入的表达式。这里只读已经收到的结果，不在求值框里再次发请求、读流或写库。点“关闭”，再按 F9 完成测试。控制台应出现 `1 passed`。调试时等待你观察的时间也算在内，不能用这次用时衡量接口性能。点击刚才两个文件里的三个红点取消它们，免得下次调别的练习突然停在这里。

### 4.4 自己改一个数，预测、检查、恢复

1. 回到 `learning → practice`，双击 [check_setup.py](practice/check_setup.py)。先看第 8 行 `status_code = "503"`。第 9 行把这个值放进 `HTTP 503`，第 22 行按行读取[星桥手册](../../app/docs/examples/星桥网关运维手册.md)，第 23 行留下包含这串字符的“行号、原句”组合。第 24 行只打印这些组合里的行号。
2. 先写下预测。双击第 8 行双引号**里面**的 `503`，只输入 `401`，保留英文引号。第 7 行以 `#` 开头，是给人看的注释。无需改原始资料或下面的打印语句。
3. 单击第 24 行 `print(status_code, ...` 左边的空白边栏放红点。按 Ctrl+Shift+F10 运行当前文件。它会直接结束，输出 `401 所在行 [12]`。这一次特意用普通运行，先确认输入生效。
4. 确认顶部为 `check_setup`，再按 Shift+F9 调试。停在第 24 行时看“线程和变量”。`keyword` 已是 `'HTTP 401'`。展开 `matches`，第一个元素里有数字 `12` 和“收到 HTTP 401 时，不要自动重试……”这句原文。这里列表中的位置 `0` 指第一条匹配，里面的 `12` 才是手册行号。想单独查看原文可按 Alt+F8 求值 `matches[0][1]`。
5. 按 F9 正常结束，取消第 24 行红点。手动把第 8 行改回 `"503"`，再按 Ctrl+Shift+F10，核对输出回到 `503 所在行 [9]` 且退出代码为 0。调试结束后焦点可能在控制台，只按一次 Ctrl+Z 不能保证还原了脚本。
6. 想知道为什么能定位源码，继续读第 28～42 行。`find_spec("zhiju")` 先问解释器会去哪里找包。找不到时给出设置提示，找到了还要比较实际路径与本份工程期望的路径。最后再检查三个第三方包能否找到。这些检查只用来定位环境问题，真正的行为由上一节的测试来验证。

## 第 5 步　靠编辑器追代码，用测试检查改动

| 你正在做什么 | PyCharm 里怎么操作 | 用本项目练一次 |
| --- | --- | --- |
| 找一个文件 | 双按 Shift 搜文件名，结果同名时核对目录 | `chat.py` 可能是路由、模型请求结构或模型适配器 |
| 从调用找到定义 | 光标放在名字上按 Ctrl+B，或按住 Ctrl 点击 | `create_app` 从测试跳到 [main.py](../../app/backend/src/zhiju/main.py) |
| 找谁在调用 | 在定义处右击 Find Usages，或 Alt+F7 | 哪些测试也创建了这套应用 |
| 暂停与观察 | Debug → Variables 看对象，Watches 保存想反复观察的表达式 | 只看本次公开示例的值，别展开包含登录凭据的对象 |
| 执行当前行 | Step Over，F8 | 让某次函数调用执行完，再比较赋值前后 |
| 进入被调函数 | Step Into，F7，必要时在目标函数另打断点再 F9 | 进入自己写的切分、排序、校验函数 |
| 从当前函数出来 | Step Out，Shift+F8 | 回到刚才从哪里调用的地方 |
| 跳到下一个断点 | Resume Program，F9 | 跳过第三方库细节，直达另一处关心的状态 |

按键被电脑系统占用时可点 Debug 工具栏里的同名按钮。暂停时用 Frames 切换调用栈中的函数，Variables 会跟着切换作用域。变量没出现，先检查光标所在线是否已经执行，当前是否选中了正确的函数和线程。不要在求值窗口重发请求、再读一次流或调用会修改数据库的方法。参见 JetBrains 的[源码导航](https://www.jetbrains.com/help/pycharm/navigating-through-the-source-code.html)、[单步调试](https://www.jetbrains.com/help/pycharm/stepping-through-the-program.html)和[观察暂停程序](https://www.jetbrains.com/help/pycharm/examining-suspended-program.html)。

### 后面各章会重复用到的四个动作

**在几个文件之间来回。** Ctrl+Shift+N 搜文件名，输入 `health.py:18` 可以连同行号一起找。Ctrl+F 只在当前打开的文件里搜文字，找到后按 Esc 返回代码。看见同名文件，先核对编辑器底部从 app 开始的目录。若仓库里有 `build/lib` 的同名副本，用 `src` 下的那份。

**循环中只停在某一次。** 先在要观察的行旁点出红点，再右击红点，找“条件”（Condition）。写一个能得到真或假的判断，例如第 14 章在 `answer += visible` 这一行填 `"4 次" in visible`。只有当本次可见文字中包含“4 次”才会停。变量必须在这个位置已经有值。等号 `=` 给变量赋值，两个等号 `==` 才用来判断相等。改输入之前先取消这个条件断点，否则下一次可能从头跑到尾。

**持续看一个值。** 暂停后，左边“线程和变量”里选自己正在看的函数。在右侧上方输入表达式，例如第 4 步第三次暂停时的 `response.status_code`。Enter 查看这一次的值。想让下次暂停也显示它，可按该输入框提示用 Ctrl+Shift+Enter 添加监视（Watch）。离开定义 response 的函数时这项可能暂时无法求值。练习结束只移除自己这次添加的监视项。若表达式很长，优先用 Alt+F8 的独立窗口。

**保留原题，另做一份练习。** 先跑通随书文件，再在左侧“项目”树点选练习的文件名，Ctrl+C，点它原来的父文件夹，Ctrl+V，在复制窗口换成新名字，例如 `p05_try.py`。若看见覆盖提示先取消，换一个未使用的名字。打开副本确认标签名和目录，再改一处输入运行。副本留在同一层级才能沿着原路径找到公开手册。需要恢复时先切回原文件并按 Ctrl+Shift+F10，顶部名称应切回原练习。书里的源码行号以原文件为准。

## 三类运行配置不要混用

| 目的 | 入口和字段 | 要启动真实服务吗 |
| --- | --- | --- |
| 一个小实验 | 右击 practice 里的 .py，Run 或 Debug。类型为 Python，目标为 Script path | 不需要 |
| 检查一条业务行为 | 在 backend/tests 点函数左侧三角选“运行”或“调试”，在输出中确认 pytest | 本页的例子不需要 |
| 本机开发 API | 保留已有「知据 API」。类型 Python，目标 Module name 为 `zhiju`，参数 `--env-file "../../.env"`，工作目录 `app/backend/src`，解释器 zhiju-rag | 这是实际服务。另开练习工程时按[第 13 章 B9](13.md)建立单独配置，端口 18000，形参多加 `--no-reload` 方便下断点 |

参数是传给程序的选项。工作目录是启动程序的起点，`../../.env` 从 src 回到 backend，再回到 app，最终选中本机配置。不要把这份配置或 API 的参数带到测试和学习脚本里。需要新增练习配置时用 Run → Edit Configurations → 加号 → Python，避免修改原有「知据 API」。改错配置时可以从目标文件右键重新选择。具体字段可查 [Python 运行与调试配置](https://www.jetbrains.com/help/pycharm/run-debug-configuration-python.html)。

**常见现象**　运行窗口第一行有一串解释器路径和程序参数，这是 PyCharm 展示的实际启动信息，已经替你发出了。底部显示 `Process finished with exit code 0` 代表这次程序正常退出。若窗口一直显示服务启动日志，先确认是不是选成了 API。仅停止自己刚误开的那次运行，别终止原有实例。

## 换到全新电脑时才需要准备环境

已有项目解释器且前面检查正常，直接进入 [预备课](00.md)。在空机器上，先按 [Conda 的 Windows 安装页](https://docs.conda.io/projects/conda/en/stable/user-guide/install/windows.html) 安装适合 Windows x64 的 Miniconda，核对下载文件，按向导完成安装。使用已有 PyCharm 或按 [JetBrains 安装说明](https://www.jetbrains.com/help/pycharm/installation-guide.html) 准备 IDE。不要为了练课把现有项目切到另一个全新的解释器。

用 PyCharm 打开解压出的 app。在 Project 树里确认同一层有 [environment.yml](../../app/environment.yml)、[requirements](../../app/requirements/) 和 backend。前者声明环境名和 Python，后者的 dev.txt 记录 Windows 开发依赖与文件哈希。为了与仓库的锁文件完全一致，只有首次建环境需要在底部 Terminal 逐行执行这组安装命令。若该窗口还不能识别 conda，可在 Conda 自带的 Prompt 切换到这个 app 目录进行一次安装。安装要联网，已有同名环境时跳过创建。

```text
conda env list
conda env create -f environment.yml
conda run -n zhiju-rag python -m pip install --require-hashes --only-binary=:all: -r requirements/dev.txt
conda run -n zhiju-rag python -m pip check
```

第一行只列环境。第二行创建声明中的环境。第三行只在目标解释器里按清单安装，要求预编译包与哈希核验。第四行检查依赖关系，期望显示 `No broken requirements found.`。如果已有环境，先做第 2、3 步核对解释器和测试，确认缺包且环境确属本项目才补装。下载中断从失败的步骤继续，遇到哈希不符先查清单与包源。Windows 开发清单不包含 Linux worker 的所有依赖，Celery 相关选做测试另有说明。安装完成后回到第 2 步选择这个解释器，不必在每次写代码前重做安装。

**自测**　为什么能打开 .py 仍会报导入错误？编辑器认识这个文件，实际运行的解释器和可搜索的源码目录可能另有配置。为什么一个测试能通过却不能宣称服务已部署？测试在进程内验证了这个路径，还没有检查部署、外部服务和真实数据。能从测试停进路由，再回测试说清这两点，就可以进入 [预备课](00.md)。

[回学习路线](README.md) · [查源码](source.md) · [综合回放](14.md)
