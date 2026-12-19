# 知据 · 从一个追问到一个能查证的 Agent

[七天学习计划](guide/week.md)　·　[打开学习手册](guide/learning/README.md)　·　[下载完整学习包](https://github.com/miguelitomorales892-arch/zhiju-rag/archive/refs/heads/study.zip)　·　[开始模拟面试](guide/interview-resume.md)　·　[只看题卡](guide/面试官题卡.txt)

**按天练习**　[七天计划](guide/week.md)把 156 道题分成 35 道重点必做和 121 道选做。每天 3 小时，先做实验，再答 5 道必做题。想记录进度，完整解压 ZIP 后打开 `guide/一周学习计划.html`，可以直接跳到题目和配套读本。打卡记录保存在当前浏览器。

先读 [星桥网关运维手册](app/docs/examples/星桥网关运维手册.md)，试着回答两句话。“401 能自动重试吗？”“那 503 呢？”第二句话只有几个字，系统怎么知道该查哪份手册、沿用什么条件、引用哪一行？这套课从这个例子出发，一直讲到模型自己选择工具、请求确认和处理失败。

**离线阅读**　下载 ZIP，完整解压，在浏览器打开 `guide/知据自学.html`。可搜索正文和源码、切换上下文、逐步做决策练习，也可遮住答案随机抽题。保留 `guide` 和 `app` 两个同级目录，便于打开引用文件和运行配套练习。直接在 GitHub 上阅读请用下方的章节链接。

## 按目标选起点

| 想解决的问题 | 阅读和练习 | 完成后试一下 |
| --- | --- | --- |
| 第一次接触 RAG，检索和生成分别解决什么？ | [推导 RAG](guide/learning/rag.md) → [上下文实验](guide/learning/context.md) → [Python 预备课](guide/learning/00.md) | 拿掉上一轮消息，预测哪一步先出错 |
| 同一个问题为什么查错版本？ | [索引](guide/learning/04.md) → [混合检索与重排](guide/learning/05.md) → [跨库取证](guide/learning/09.md) | 逐段区分没召回、排名靠后、没送给模型 |
| 多轮问答该记住什么？ | [LangChain 与流式问答](guide/learning/06.md) → [会话与记忆](guide/learning/07.md) → [只读检索 Agent](guide/learning/08.md) | 假设上一轮回答错了，重新写检索词和证据 |
| 从空文件开始，怎样让模型选择工具？ | [决策循环与工具](guide/learning/15.md) → [记忆](guide/learning/16.md) → [LangChain](guide/learning/17.md) → [LangGraph](guide/learning/18.md) | 画出补查、拒绝、超时和确认后的状态变化 |
| 怎样独立做完一个 Agent？ | [星桥工单排障助手](guide/learning/agent-case.md) → [评测与优化](guide/learning/19.md) → [练习代码](guide/learning/practice/) | 用同一批工单比较三种策略的通过数与调用量 |
| 如何复盘线上故障和实验结果？ | [异步发布](guide/learning/10.md) → [并发与恢复](guide/learning/11.md) → [评测与复算](guide/learning/12.md) → [部署](guide/learning/13.md) → [排错](guide/learning/14.md) | 解释为什么检索变好，答案仍可能出错 |

想直接动手，先按 [PyCharm 准备指南](guide/learning/pycharm.md) 配置环境，再运行 [第一个工具循环](guide/learning/practice/p15_core.py)。星桥工单是独立教学案例，知据服务本身的实现可以从 [源码索引](guide/learning/source.md) 查阅。

## 面试练习

[通用题与优化答辩](guide/interview.md) · [LangChain、RAG 与 Agent](guide/interview-ai.md) · [上下文与记忆场景](guide/interview-context.md) · [Python 后端](guide/interview-backend.md) · [模拟技术面与机试](guide/interview-resume.md)

**双人练习**　面试官先拿候选人自己的项目简介和 [30 道无答案题卡](guide/面试官题卡.txt)。候选人用 60 秒讲项目，面试官从刚听到的一句话开始追问。结束后对照模拟面试里的评分点，再做一次北岸机试。五份题库共 156 题，题卡选自其中的模拟面试。

### 一个人也能练的七轮追问

假设你在介绍项目时说了“我用 RRF 融合向量和 BM25 的结果”。每轮先说出自己的判断，再写下能推翻这个判断的证据。答完再展开下一轮。

1. 两路检索分别擅长找到什么？给一个只靠向量可能漏掉的例子。

<details>
<summary>第 2 轮 · 现场算一遍</summary>

片段 A 在向量中排第 1，在关键词中排第 10。片段 B 只出现在关键词第 1。平滑常数取 60，谁排在前面？没出现的那一路怎么算？

</details>

<details>
<summary>第 3 轮 · 参数怎么定</summary>

把常数从 60 改成 1，重算上一题，比较第 1 和第 10 名的贡献比例。项目里固定使用的值和在验证集上选出的最佳值有什么区别？

</details>

<details>
<summary>第 4 轮 · 换一种融合办法</summary>

为什么不直接将两个原始分数各乘 0.5 再相加？如果能拿到可靠标注，你会如何比较分数校准后加权和按名次融合？

</details>

<details>
<summary>第 5 轮 · 两路都错了</summary>

两路都把同一份旧手册排在前面，RRF 会发生什么？如果正确版本压根没进候选集，重排还能补救吗？先查哪几个字段？

</details>

<details>
<summary>第 6 轮 · 拿出实验依据</summary>

把题集、库版本、候选预算和重排器固定，分别跑单路、RRF、加权融合。你会看哪些检索和答案指标？如何找出平均分掩盖的退步题？

</details>

<details>
<summary>第 7 轮 · 改变业务条件</summary>

错误码精确匹配题增多，延迟预算减半。请选出第一项要改的地方，说明预期收益、风险和回退条件。

</details>

答完对照 [AI 专题第 20 题](guide/interview-ai.md)、[融合实现](app/backend/src/zhiju/file_rag/fusion.py) 和 [评测章节](guide/learning/12.md)。把你亲手跑过的结果、手册记录和准备验证的设想分开讲。

## 版本与范围

`app/` 对应 [知据源码 ed5c84c](https://github.com/miguelitomorales892-arch/zhiju-rag/tree/ed5c84ce3d85815e5017b4576a62a1feab823ddc)，便于按手册的行号调试。[项目主页](https://github.com/miguelitomorales892-arch/zhiju-rag) 维护业务代码。学习包保留[公开验收记录](app/docs/validation.md)和用于手算的评测表格，不含个人简历、开发配置、私有语料或原始运行报告。
