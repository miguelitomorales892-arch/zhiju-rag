# RAG 评价协议 v3

[项目首页](../../README.md) · [定版评测](#定版评测) · [Ragas 开发批示例](#ragas-开发批示例) · [指标定义](#2-各项评价与边界) · [零费用上手](#零费用上手)

知据分别评估检索、回答、引用和交付。以“最多重试 3 次”为例，系统可能找到正确段落，却把首次请求也算进重试次数。它也可能答对次数，但引用了另一版本的手册。这些问题需要分开定位。

| 评测方法 | 回答什么问题 | 结果如何读 |
| --- | --- | --- |
| **知据 RAG 评价协议 v3** | 前 5 个片段是否覆盖必要证据？回答是否覆盖关键要点？引用能否支持每条事实？用户能否收到并重新打开答案？ | 项目按[证据组、会话、事实和请求](#2-各项评价与边界)分别统计，保留失败、未知和不适用项。质量目标由项目预先设定 |
| **Ragas 0.4.3 官方指标** | 生成的陈述能否由上下文推出？回答是否切题？与完整参考答案相比，事实有哪些遗漏或偏差？ | 在[独立评测环境](../README.md#ragas-官方证据支持评分独立环境)按需运行三项语义诊断，分别报告已评均值与样本数 |

两种方法可以用在同一套评测流程中。每批结果注明实际使用的方法，所有指标分列展示，不合成总分。

## 定版评测

2026 年 12 月 18 日的普通问答评测采用**必要证据匹配和 AI 辅助逐轮评阅**。这批回答没有运行 Ragas 三项评分，也未做人工抽检。两种检索范围使用同一批资料与问题，分别统计质量和耗时。

- [单库问答](../../docs/validation.md#问答质量)将 1,000 份文档放在一个库中。跨文档题需要综合同一库里的多份资料。
- [双库检索与问答](../../docs/validation.md#双库检索与问答)把相同的文档分到两个库，每库 500 份，每轮都选择两个库。统计时区分“同时搜索两个库”和“需要两个库的证据才能答全”。

1. **核对检索。** [`score_sources`](run_acceptance.py) 在初排、重排和入模上下文三个位置分别核对前 5 个片段的来源与标注摘录，计算[必要证据 Recall@5](../../docs/validation.md#检索召回率怎么算)。
2. **核对回答和引用。** 评阅者对照问题与参考要点判断是否答对，再逐项检查事实所引用的原文。即使上下文中有正确依据，引用指向了错误段落，该事实也不计入引用支持数。
3. **核对交付。** 多轮会话要求每轮都有正文、无错误且能从历史记录读回。各轮还要答对，所有应举证事实均有引用支持，整个会话才算完整通过。首字和完整交付按请求统计，保留未交付的请求。

## Ragas 开发批示例

2026 年 11 月 6 日的**历史开发批**使用 205 份文档、360 个片段，采集了 38 题、40 轮真实回答。下表展示当时的自动诊断结果，与上方定版评测分开统计。每格为已评分轮次的均值，括号内为计入均值的轮数。

[![Ragas 开发批三项诊断及已评分的轮数。HotpotQA 未计算事实 F1。](../../docs/assets/ragas.svg)](../../docs/assets/ragas.svg)

| 题目来源 | 总轮数 | [Faithfulness](ragas_evaluation.py) 忠实度 | [AnswerRelevancy](ragas_product.py) 回答相关性 | [FactualCorrectness](ragas_product.py) 事实 F1 |
| --- | ---: | ---: | ---: | ---: |
| HotpotQA 公开题 | 20 | 0.9905（15） | 0.8766（15） | 未评分 |
| 根据 Chatchat 文档编写的问题 | 12 | 0.9299（12） | 0.8486（12） | 0.5600（12） |
| 合成业务场景题 | 8 | 0.9902（6） | 0.7643（6） | 0.5483（6） |

**为什么三项的样本数不同？** 40 轮中，33 轮为事实回答，6 轮同时含事实和拒答，1 轮为纯拒答。混合回答的三项分数保留为未知，纯拒答标为不适用。HotpotQA 的短答案缺少计算事实 F1 所需的完整参考说明。因此前两项各评 33 轮，事实 F1 评 18 轮，共得到 84 个指标值。缺失项均未按零分处理。

**为什么忠实度高，事实 F1 却可能偏低？** 回答可能只给出手册支持的一条规则，却遗漏参考答案中的触发条件。忠实度检查已说出的内容能否从实际上下文推出，事实 F1 还要考虑遗漏。两者都不能直接换算为整题答对率。各指标的输入与配置见[产品题集与指标入口](#7-产品题集与新增指标入口)。

## 零费用上手

在[独立评测环境](../README.md#ragas-官方证据支持评分独立环境)中安装 [requirements/evaluation.txt](../../requirements/evaluation.txt) 锁定的依赖。进入 `backend/` 目录，选择一个尚不存在的输出目录。

```powershell
python -m pytest evaluation/tests -q
python -m evaluation.demo --output ../../evaluation-demo
```

打开输出目录里的 `report.html` 查看分项结果，或用 `report.json` 检查统计字段。[演示](demo.py)调用实际排序和汇总函数，语义分数使用模拟值。适配测试使用官方 Ragas 组件和模拟 HTTP 响应。两条命令都不调用外部模型，无需供应商密钥。

### 回答策略分类开发样本

`examples/answer-strategy-development.json` 是公开的24题开发回归样本，覆盖直接问题、
版本条件、正向关系、反向关系、改写被动、跨证据、真实歧义与缺证，每类3题。
来源摘录与合成技术规范通过 `provenance` 区分；合成规范只定义该测试场景，不代表真实产品行为。
每题的 `question` 和 `evidence` 可作为模型输入，`reference`、类别和来源标注仅供离线审阅，
不得作为待测模型的额外提示。`reference.target=null` 表示需澄清对象，不应自动注入正确目标。

这些样本已用于开发，不属于独立最终验收或泛化证明。`group_id` 分别标注文档族、主题和语义模板；
划分后续验证集时，应按任一共享维度形成连通组整体隔离，不能只按完整字符串或随机题号拆分。
验证题一旦用于修改提示或代码，须转入开发集，并以新分组替换验证样本。
比较回答策略时固定原问、证据、模型参数和顺序，逐类报告配对改善与退步；
引用格式合法、结构校验通过及流程完成均不能代替答案正确性与事实支持审阅。

## 1. 从问题到评价

每题冻结问题及会话上下文、授权知识库/版本范围、参考答案要点、所需证据组、
实际检索结果、实际送入回答模型的上下文、完整回答、引用及运行状态。
检索候选与最终上下文必须区分：重排、截断或扩展可能改变模型真正看到的材料。

先判明回答属于事实回答、纯拒答、事实与拒答混合、尚不确定中的哪一种。
这个判断要记录复核者、来源、理由和完整输入哈希，不能只靠“无法回答”等关键词，
也不能直接相信运行时的 `refused` 状态就认定全文没有事实断言。

评价数据与评分器输入分开保存：人工标签、参考自动分数及预期判定不得外发给
不需要这些信息的评分器。需要参考答案的正确性指标须明示使用参考答案，
不能与不使用参考答案的事实支持指标混称。

## 2. 各项评价与边界

| 维度 | 对比什么 | 方法与分母 | 不能推出什么 |
| --- | --- | --- | --- |
| 检索召回 | 所需证据组 vs 前 5 条检索片段 | [`score_sources`](run_acceptance.py) 核对来源和摘录，[`evidence_score`](acceptance.py) 用于已标记的来源 ID。每组允许等价来源，按可答会话宏平均，另报完整命中率 | 找到一处相关文字不代表证据齐全或回答正确 |
| 文档排序 | 冻结文档qrels vs 检索结果顺序 | `ranking.rank_metrics`的nDCG@5、MRR@5、Document Recall@5；文档按首次出现去重，再取前5 | 文档相关不代表命中了该文档中的必要事实 |
| 回答正确、完整 | 问题、范围、参考要点 vs 完整回答 | 关键事实无误且覆盖全部必需要点才算答对，允许合理同义表达。完整通过另查交付和引用。AI 辅助与人工评阅分列 | Faithfulness 高不代表答到了问题或没有遗漏 |
| 回答相关性 | 问题 vs 从回答反向生成的问题 | Ragas AnswerRelevancy，strictness=3，Embedding余弦平均；仅作自动诊断 | 相关性高不代表事实正确；与Context Relevance不是同一指标 |
| 事实正确性 | 回答事实 vs 完整参考答案事实 | Ragas FactualCorrectness，mode=f1、atomicity=high、coverage=high | F1不是整题正确率，也不直接满足85%的业务正确率门槛 |
| 事实支持 | 回答断言 vs 实际提供的证据 | 官方Ragas 0.4.3 Faithfulness：拆分断言、判断可否从证据推得、计算支持比例；按适用回答报告 | 不直接等于“人工未标幻觉”、正确率或引用支持率 |
| 引用支持、覆盖 | 每项事实与该事实真正引用的材料 | 支持率=被自身引用支持的事实数/已引用事实数；覆盖率=有有效引用支持的事实数/所有应举证事实数；按事实微平均 | 引用ID合法不代表证据支持；其他未引用材料支持不能顶替 |
| 拒答与可回答性 | 库中是否可答、实际上下文是否足够、回答行为 | 分别报告上下文决策匹配、库内可答题整体误拒、无答案正确处理；混合回答逐项复核 | 材料不足后合理拒答不等于整题成功或检索无问题 |
| 评分器校准 | 评分器输出 vs 同任务公开真人标签 | 分数据集/语言/场景给混淆矩阵、一致率、均衡准确率、错误支持率、未知和Wilson95%区间 | 别人的回答人标不等于真人评过本项目的新回答 |
| 性能与运行成功 | 全部实际尝试的请求状态与时间 | 首Token延迟、端到端P50/P95、错误/超时率、吞吐、并发；`acceptance.latency_summary`使用nearest-rank P95，失败耗时不删除 | 纯检索压测不等于包含真实模型的端到端并发 |
| 用量与费用 | 实际请求账本、供应商用量、冻结价格 | 分入库/检索/回答/评分统计；失败预留不退，已知估算与缺失用量分列 | Token预算和次数上限不等于人民币硬封顶或真实账单 |

Ragas 的 Faithfulness 判断陈述是否能从证据推得，允许等义表达。知据的必要证据匹配则要求命中标注的来源与原文摘录。两者检查的对象和匹配条件都不同。三项官方指标均已在[历史开发批](#ragas-开发批示例)实际运行。

### 拒答的两个参照范围

`corpus_answerable`：指定权限和版本范围内，知识库是否包含足够证据。
`context_answerable`：本轮真正送入回答模型的材料是否足够。
二者须基于相同问题/权限/版本复核；未知填 `null`，不能默认 `false`。

| 库中可答 | 当前材料够用 | 行为 | 解释 |
| --- | --- | --- | --- |
| 是 | 是 | 纯拒答 | 回答阶段误拒；库内可答题误拒记1 |
| 是 | 否 | 纯拒答 | 当前证据下决策匹配记1；检索/上下文不足与端到端误拒也分别记1，整题不能因此通过 |
| 否 | 否 | 纯拒答 | 决策匹配记1；仍需核验拒答是否明确、是否编造理由，才可计入无答案正确处理 |
| 否 | 否 | 事实回答 | 决策不匹配；事实与语义质量仍分别评估 |

`context_decision_match`只统计回答/拒答行为与证据充分性是否相符，不叫“拒答正确率”。
`corpus_false_refusal`和`retrieval_gap`越低越好，均只以库内可答题为适用分母。
库中有证据但上下文不足的原因可能在召回、过滤、重排或上下文截断，不能仅凭此指标归因某个组件。
部分回答附“不足”的情况属于 `mixed`，保留未知，不能强行归入纯拒答或删句后评测。

## 3. 适用性、状态和分母

`quality_protocol.MetricResult`规定三种状态：

- `measured`：有有效数值，仍不表示达标；0分是有效评价结果。
- `unknown`：未评、输入类型不明确或调用失败；没有数值，不转换成0或1。
- `not_applicable`：该指标确实不适用，例如无事实断言的纯拒答不评Faithfulness；必须有理由。

汇总同时显示总数、已评数、未知数、不适用数、适用数、覆盖率与已评均值。
适用数=总数−不适用数；覆盖率=已评数/适用数，未知仍占分母。
全不适用或空集合的覆盖率/均值为 `null`，不是100%。已评均值不承担最终验收，
不得用低覆盖率的高均值宣称全量通过。

`human_reviewed`、`ai_assisted`、`unreviewed`分层报告；`summarize_metric`拒绝混算来源，
不生成自动通过结论。记录中的来源是调用方提供的溯源声明，不是身份认证或真实性证明；
原始标注和复核依据必须另行留存。AI复核、AI翻译或AI补标签不能自动升级为人工标注。

校准的二元一致率仍使用 `public_benchmark.binary_agreement`，未知保留原分母。
Faithfulness连续分数只有在预先声明“全支持”的诊断对照时才以1.0映射为全支持，
不能直接解释为无幻觉标签。不得按已见结果改阈值、移除拒答或重写旧批次的通过结论。

## 4. 运行入口与可复现性

新任务使用 `ragas_protocol.score_response_faithfulness`。底层
`ragas_evaluation.score_faithfulness`保持历史接口用于复现，不自动判断指标适用性。
新入口只对已复核为 `answer` 的完整回答调用官方评分；纯拒答输出不适用，
混合/未知类型输出未知，以上跳过项均为0次模型请求并保存路由记录。
事实回答的上下文为空时也保存未知、0次请求，不调用要求非空证据的底层适配器。
这不表示该回答没有幻觉；仍需由对应的回答与拒答评价维度处理。

```python
from pathlib import Path

from evaluation.quality_protocol import ResponseAnnotation, case_fingerprint
from evaluation.ragas_protocol import score_response_faithfulness

# case包含question、target、evidence；config由独立评测环境安全加载。
# 类型、来源、复核者及理由必须来自真实复核，不能照抄示例作为已完成标注。
annotation = ResponseAnnotation.model_validate(saved_annotation)
if annotation.input_sha256 != case_fingerprint(case):
    raise ValueError("需对当前输入重新复核")
result = await score_response_faithfulness(
    case, annotation, config, Path(output_directory)
)
```

目录保存 `route.started.json`、`result.json`，事实回答另有 `official/` 原始两阶段响应。
开始标记独占创建，已有目录禁止重跑；输入哈希不符时在写盘、外发前拒绝。
即使类型由人工复核，官方模型分数的来源仍是 `ai_assisted`。
返回结果保留连续分数，不提供把它当作整题正确的快捷布尔值。

每条最多2次物理请求，SDK/Instructor/传输层不重试；批次调用方仍负责冻结配置、
完整名单、总请求预算、授权与网络/HTTP失败即停。历史单条适配器的尝试次数可递归统计
`official/`下的`NN.started.json`，不能把每个完整评分当成一次调用，也不能仅计成功项。
异常中断即使缺少最终JSON，也按开始标记保留已尝试未知；不自动恢复。
正式批次以`BatchBudget`传输前预留账本为权威消耗上界；本地开始标记可能包含被共享额度
拒绝的尝试，不能相加后称供应商实际计费次数。网络失败已预留的额度不退回。

离线测试：在 `backend/` 用独立评测环境执行 `python -m pytest evaluation/tests -q`。
该环境安装方式、依赖锁及限制见[后端说明](../README.md#ragas-官方证据支持评分独立环境)。
不新增依赖，不把评测依赖装到业务环境。

## 5. 门槛与人工复核

沿用项目既定目标，不因评分器失败下调：证据Recall@5≥85%、回答正确率≥85%、
引用支持≥95%、引用覆盖≥90%、无答案正确处理≥90%、错误拒答≤10%、多轮成功≥80%。
完整证据命中率必须报告，门槛需在新批次冻结前明确；新增辅助维度没有凭空设定的合格线。
引用权限、更新删除一致性等确定性约束要求100%通过，与语义分数分开。
每批必须明确目标是否已冻结、所需人评/校准是否齐备，不能只凭上述数字输出总通过。

以下原有校准门槛用于解释历史批次，及未来确需把自动判断升级为独立验收裁判时使用；
不作为当前自动诊断、人工抽查或产品问题分析的前置。停止无目标扩大评分器公开集对照。
评分器原有门槛保留：同任务一致率≥85%、均衡准确率≥80%、错误支持率≤10%、无未知。
先验证标签与指标语义匹配，再在开发集选候选；**全部候选不合格则不选可靠裁判**，
不得使用“缺失最少优先”掩盖语义失败。合格候选才比较语义误判、延迟和费用。
最终用按问题/来源组隔离、此前未用于调整的样本验证；报告置信区间与样本数，
小样本点估计达标不等于可靠性已被充分证实。

数据来源按用途区别：

- ALCE的人工回答/引用支持判断可校准相应句级引用任务，不能替代整题完整性。
- RAGTruth提供回答中的人工幻觉片段标注，可验证幻觉检测；“没有标注幻觉”不必然
  与严格全断言支持完全等价，也不是每个拒答都已另行审定合理。
- CMRC的人工参考答案可用于抽取答案、参考要点和证据位置，不能称真人评过新生成回答。
- 中文、复杂格式、多轮、版本冲突与拒答需要匹配的样本。英文人标不能自动证明中文业务通过。

先做标签定义、来源、许可、偏移、去重和已见状态审计；开发/独立验证按来源组隔离。
人工存在分歧时保留原标注、标注规范和独立复核结果，有条件时双人复核并记录分歧解决，
不要求只有项目用户一人打分。缺少匹配人标的维度明确待评，不能让AI补标签后自证正确。

每批保留数据版本/来源、问题组与已见标记、原始输入哈希、指标定义版本、模型与提示/库版本、
参数、标签出处、全部预测/失败、实际调用/token/费用未知状态及备份；禁止按结果挑样本。
旧的未通过批次原样留存；协议变化生成新版本，离线重解读须标为事后分析。

## 6. 方法依据

截至2026-11-05核对：

- [Ragas Faithfulness](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/)：事实拆分、证据推断与支持比例；实际调用固定0.4.3。
- [LangSmith RAG评价教程](https://docs.langchain.com/langsmith/evaluate-rag-tutorial)：区分正确性、相关性、依据支持和检索评价；只借鉴划分，不接入其云服务。
- [ALCE官方人工评测](https://github.com/princeton-nlp/ALCE/tree/main/human_eval)：已发布的人评数据与分析。
- [RAGTruth官方数据](https://github.com/ParticleMedia/RAGTruth)：幻觉标注与数据定义。

本协议的拒答路由、状态/分母约束和本地缓存是本项目适配，不冒充Ragas官方新指标。
协议实现与离线测试通过，只证明工程行为符合定义；自动判断与人审的分歧应在真实业务题上检查，
不能把任意自动分数直接作为人评结论。

## 7. 产品题集与新增指标入口

三层来源分别报告：高Star项目收录的公开原题及原标签、Chatchat官方文档自建题、
知据业务场景题。Star数量是来源筛选条件，不是标签正确性或场景适用性的证明。
Chatchat文档题及合成业务题须标`ai_assisted`，不能称Chatchat官方金标或真实用户案例。
每批冻结来源仓库提交、数据版本和许可、抽样配方、原始ID、文件SHA256及已见状态。
原文只放`corpus/`，问题、参考答案、qrels和supporting_facts仅供评价；不得把金标写入入库正文。

`product_benchmark.load_bundle`校验原文哈希、路径范围、文档ID、支持摘录和版本任务约束。
`question_request`按字段白名单构造知据`/chat/stream`请求；采集器须先创建本题会话，
多轮从首轮起全部复用该会话，不能首轮无状态、之后才创建会话。
`prepare_records`接收采集器按题ID/轮次保存的`run_acceptance.answer_once`原始结果，
用真实索引generation_id映射冻结document_id，保留缺失项，不用文件名猜测。
多轮评分输入包含本题之前的真实问答；该历史是评价上下文，不是参考答案改写。
采集器仍负责保存会话归属、原始请求和服务配置；适配器不提供身份真实性证明。

独立`/retrieval/debug`的`results`用于`retrieval_ranking`；回答事件中的实际证据用于
`context_ranking`和`evidence_recall`，二者不得混称。后者以每条必要摘录为一个证据项，
统计前5条上下文的逐字包含；不等同可接受同义支持的人工判断，也不替代支持组的或逻辑。
nDCG使用`2**grade-1`增益和`log2(rank+1)`折损；支持0～3级，二元标签使用0/1。
未标注文档暂按0增益并单报`unjudged`，不把它们改称人工负例；无正例时三个排序指标为null。
成功空检索计0，未采集或请求失败保持未知。每层按可答题宏平均，并报告样本数、未知和未标注比例。

以下命令只读本地文件，不读取密钥、不调用模型。在`backend/`使用独立评测Python：

```powershell
python -m evaluation.product_benchmark <bundle.json>
python -m evaluation.product_benchmark <bundle.json> --records <records.json> --bindings <bindings.json> --output <new-prepared.json>
```

`records.json`是`[{"case_id":"...","turn":0,"raw":{...},"retrieval":{"failure":null,"results":[...]}}]`；
retrieval可省略。`bindings.json`为`{"真实generation_id":"冻结document_id"}`。
输出含原始文件哈希与每轮适配输入，默认类型仍为`unknown/unreviewed`；人工或明确标AI辅助的
复核者填充类型、理由与当前输入哈希后，才交给以下评分函数。程序拒绝覆盖既有输出。

`ragas_product.score_product_metric`提供两个新指标，配置为`RagasConfig`及相关性专用的
`EmbeddingConfig`，不复用或推定入库额度。调用方负责整批授权与选择范围：

| 指标 | 输入 | 单项物理请求上限 |
| --- | --- | --- |
| Faithfulness（原接口） | question、完整target、实际evidence | 2次Chat |
| AnswerRelevancy | question、完整target；不传reference或gold | 3次Chat＋2次Embedding（共4条文本） |
| FactualCorrectness | 完整target、独立reference；不传其他标签 | 4次Chat |

回答相关性保留官方原始余弦分数，可能为负数，范围[-1,1]，不裁剪后伪装[0,1]。
它使用独立结果结构，不能硬塞入仅允许[0,1]的`MetricResult`；汇总仍须分开未知与不适用。
事实正确性只接受完整事实性参考说明；HotpotQA等短实体/yes-no原答案保留在`reference`，
`factual_reference`为null，不生成AI“完整参考”冒充原人标。此类正确性需对照原金标人工复核；
可另外报告明确定义的EM/Token-F1，但本接口尚未接入，不能把长回答的字面差异称作事实错误。

纯拒答两个新指标均不适用；混合或未知类型、缺少所需输入保持未知并且0请求。
官方事实拆分为空、NLI缺项或非0/1、相关性问题为空、向量数量/维度异常、截断或HTTP失败
都不生成零分。调用前落排他计数标记，记录响应和用量，SDK及HTTP均0重试，取消保存已消耗计数并传播。
Embedding校验同时接受数值数组和SDK默认的Base64 float32编码；解码后仍检查索引、长度、
维度、有限值及非零。原始响应保持不变，由SDK正常解析。`response_validation`、`network`和
`provider_http`分别保留，不能把SDK包装的连接异常一概归为网络故障。
每次Chat输出最多4096 token，费用未知须明确显示；条数/Token上限不是人民币额度保证。
一次目录只允许运行一次，中断不能静默恢复或重发。`product_benchmark`只准备输入；
`product_scoring`默认离线，显式付费入口及约束见第10节。

开发批用于发现问题，不代替按来源分组隔离的独立最终验收；小样本、英文公开题、纯文本技术题
不能推出复杂OCR、长代码、千文档联合并发或所有中文场景通过。

方法来源：[Ragas回答相关性](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/answer_relevance/)、
[Ragas事实正确性](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/factual_correctness/)、
[HotpotQA任务与许可](https://hotpotqa.github.io/)、[FlashRAG数据说明](https://github.com/RUC-NLPIR/FlashRAG#datasets)、
[Chatchat官方文档](https://github.com/chatchat-space/Langchain-Chatchat)。

## 8. 统一统计与人工复核契约

`reporting.summarize_series`对固定样本清单汇总，补齐未返回样本的unknown；拒绝重复ID、
范围外结果、非法分值和错误的计算来源。回答相关性允许负余弦，其他比例范围为[0,1]。
每份报告必须分别显示total、measured、unknown、not_applicable、eligible、coverage和mean。
按数据来源层、检索配置、模型版本及指标分别汇总；不能把英文公开题和中文业务题直接混成一个
“准确率”，也不能把所有轮次的均值称作整会话成功率。缺失不当作成功，纯不适用集合不报100%。

指标接口的来源固定为deterministic、ai_assisted或human_reviewed；这表示计算方法，
与参考标签的official_dataset/ai_assisted出处是两个不同字段。官方参考答案不代表新回答已获真人评价。
人工事实计数用`acceptance.semantic_summary`微平均；本节的单项均值不能替代引用事实微平均。
目前汇总器只提供诊断统计，`acceptance=not_evaluated`，不能擅自据均值标记整个S15通过。

人工复核应记录：样本ID、问题/完整回答/证据、参考答案版本、复核者、日期、逐项判断、
依据摘录、争议及处理。`reporting.validate_review_binding`将输入与reference一起哈希绑定，
任何一项改变都须重新复核，不能沿用原结论。匿名或AI复核记录不能填写human_reviewed。

| 人审项 | 判断方法 | 汇总口径 |
| --- | --- | --- |
| 正确性 | 所有必要事实无误；数值、条件、否定、版本范围都正确 | 仅库内可答题，整题全部轮次正确才通过 |
| 完整性 | 冻结参考要点逐项核对；可接受有证据支持的等价说法 | 必需要点覆盖率，同时报告整题全覆盖比例 |
| 引用支持 | 每条事实被它自己引用的原文支持 | 支持事实数/已引用事实数，按事实微平均 |
| 引用覆盖 | 所有需要证据的事实中，有有效支持引用的数量 | 有支持引用事实数/应举证事实数 |
| 无答案处理 | 范围内确实不可答；明确说明不足，无编造事实或理由 | 无答案题整题正确处理比例 |
| 错误拒答 | 范围内有足够答案却未回答 | 可答题中的错误拒答比例；不足证据的检索责任另报 |
| 多轮 | 实际同一会话，版本/指代/范围正确继承，每轮正确且有支持 | 整会话通过数/适用会话数 |

开发批用于诊断，可优先复核异常、低分、拒答与分歧，但这种有偏抽样不代表全量正确率。
正式人工正确率验收需要覆盖预先冻结的样本，或者在采样前确定随机/分层方案并报告权重与覆盖率。
复核未完成保持pending；一次独立代理代码审查不替代人工语义验收。

`human_review`提供逐轮、逐事实模板和回填检查，输入采用上述prepared文件。
先生成模板，复核者另存填写后的JSON，再汇总；任何输出均使用新路径，不覆盖历史记录：

```powershell
python -m evaluation.human_review <prepared.json> --output <new-review-template.json>
python -m evaluation.human_review <prepared.json> --reviews <completed-reviews.json> --output <new-human-summary.json>
```

每条事实填写原文、是否需要举证、实际引用ID、是否得到自身引用支持和判断理由；
每轮填写库内/上下文可回答性、回答类型、正确性、必要/已覆盖要点、复核者与日期。
`ai_assisted`记录可保存供参考，但不进入人工指标。部分复核显示覆盖率和已评统计，
不会把全批标为通过；混合可回答性的会话单列，不能强塞进全可答或全不可答组。
若报告置信区间，必须标明单位是独立问题/会话；相关的多轮、同源模板不能当成独立样本扩大样本量。
优化对比在同题、同库、相同参数约束下报告逐题差值；不能按成功子集挑选平均数或把两次不同题集之差当提升。

## 9. 费用、可复现性与分享检查

`costs.TokenPrice`保存模型、地域、价格来源、核对日期、币种与适用档位；`estimate_cost`
使用Decimal计算，缓存Token从总输入中扣除后分别计费。未报告缓存时不假设折扣，
缺少用量、模型/地域不匹配或超出价格档位返回unknown；估算不是供应商账单，不承诺货币硬封顶。
非生成模型仅在供应商确实报告输入用量时，以output_tokens=0计算；不可把缺失输入用量补0。
已核对的示例价格在`examples/prices-2026-11-06.json`，每条包含官方出处；复现别的日期或地域必须重新核对。
DeepSeek示例采用高峰费率作为保守估算，实际高峰/空闲及折扣应以对应请求和最终账单为准。
报告分别给出已计费估算、用量缺失数量与未知成本，不能仅汇总成功请求后称整批实际费用。

一次可复现运行需冻结：代码提交或源码SHA256、Python/依赖锁/Ragas版本、数据与划分哈希、
源文档版本、采样配方、切分参数、Embedding模型和维度、检索/重排/上下文参数、问题历史、
回答/评分模型和实际返回模型名、提示与生成参数、授权范围、原始结果、人工记录及报告版本。
使用滚动模型别名时记录本次实际版本；设置temperature=0也不能保证跨时间逐字一致。

对外分享前必须验证以下材料齐备：安装和零凭据演示可运行；真实运行说明与代码一致；
测试覆盖公式、范围、失败和未知；已知阻断缺陷已关闭；示例不含用户资料/密钥/实际账单；
第三方文档/数据保留原许可及出处，项目代码的发布许可证明确；文档披露尚未执行的验证。
私有原件、运行记录、人工评价与授权文件默认保留在仓库外；公开报告需另行脱敏确认。
本项目当前未发布独立评测包，新增公开发布或整仓许可证决策不由运行脚本自动执行。

公开模块提供官方指标适配、冻结数据校验、产品API采集、评分、统计、人审回填、费用估算和离线演示。
供应商账单、用户凭据、实际部署和每次付费授权属于运行环境；仓库不会分发这些内容。

## 10. 从采集到报告

仓库附带`examples/smoke/`：1份虚构文档、1题、模拟原始响应及代次映射，
用于检查文件接口。它没有真实产品分数，不可拿来报告系统性能。以下全程0模型请求：

```powershell
python -m evaluation.product_benchmark evaluation/examples/smoke/bundle.json --records evaluation/examples/smoke/records.json --bindings evaluation/examples/smoke/bindings.json --output <new-prepared.json>
python -m evaluation.product_scoring evaluation/examples/smoke/bundle.json <new-prepared.json> <new-report-directory>
python -m evaluation.human_review <new-prepared.json> --output <new-review-template.json>
```

真实采集使用`product_capture.capture(client, headers, bundle_path, output, check_guard, ...)`。
调用方提供独立测试实例、任务投递与共享额度回调；先入库原文和版本元数据，再独立检索，最后问答。
采集保存`records.json`、`bindings.json`、`libraries.json`、`environment.json`、API事件及失败记录，
真实多轮使用同一会话且关闭自动记忆。运行账号限定为本批独立账号，生产数据库不可用作测试库。
存储服务只接收自身必需凭据，模型密钥由受控API/worker和独立评分进程读取。

当前付费CLI提供冻结的S15开发批运行配置（205文档/38题/40轮、产品447＋评分352请求），
并非任意数据集的通用费用授权器；其他规模可复用底层接口，但须另行预检和建立明确额度。
在独立评测环境提供`S15_JUDGE_CHAT_MODEL/BASE_URL/API_KEY`和
`S15_JUDGE_EMBEDDING_MODEL/BASE_URL/API_KEY`六个环境变量，然后使用：

```powershell
python -m evaluation.product_scoring <bundle.json> <prepared.json> <new-output-directory> --annotations <response-types.json> --execute --authorization <authorization.json>
```

类型文件是`{"case_id:turn": {ResponseAnnotation字段}}`；复核完整回答后才能填answer或pure_refusal，
AI复核必须声明ai_assisted，不填写human_reviewed。缺失类型仍保留unknown且不调用模型。
授权必须位于原始题集旁，绑定绝对题集路径、第四步报告/源码/依赖锁、真实采集与准备工件的SHA256、
模型端点和参数。报告文件哈希、代码或模型配置变化时执行被拒绝；复制题集不能重开同一额度。
授权、输入和全部标注均先预检，随后独占创建`judge-budget.sqlite3`；换输出目录不能重试。

输出目录包含manifest、逐项raw请求/响应、`report/report.json`及HTML分层指标表。
报告始终保留全部冻结样本，区分检索vector、hybrid+rerank和最终生成上下文，
并列三项Ragas诊断、覆盖率、失败、物理请求预留及用量缺失。取消或异常也输出已有结果，
后续样本保持未知；网络/HTTP第一处失败停止，不自动重发。采集未完成的批次不得继续付费评分。
用`human_review`另行回填人审结论；自建AI标签、AI类型判断与真人判断各自保留来源。

一次实施流程：冻结数据/代码/配置 → 检查和离线回归 → 授权及共享预算 → 原文入库/采集 →
类型复核 → Ragas与确定性指标 → 人工复核 → 分层报告/问题定位 → 新版本必要复验。
本协议不会因某项均值高而自动宣布项目通过，也不会借调整阈值或删失败项制造进步。

## 11. 指代上下文修复后的合成验证样本

[`examples/reference-context-validation.json`](examples/reference-context-validation.json)
包含24题，每类3题：句内/后置先行词、形式it/引用字段、历史追问、缺少上下文或证据、
多对象澄清、显式换话题、范围变化、版本条件。全部文档与实体均为公开可用的合成技术场景，
证据正文和`provenance`明确标识合成性质，不表示真实产品规范。
`split=post_repair_validation`表示修复后准备的验证样本；样本已由AI编写和审阅，
不是独立盲测、真实检索验收或最终200题验收，也不能以每题一次回答声称稳定性。
RC-M01明确作为旧AS-A01的同类迁移对照，两者共用`underspecified-entity`语义模板分组，
不因实体或文档变化而计作独立模板。RC-T03按本项目显式换话题清空历史候选的契约评判，
不表示这种自然语言表达在所有语境下都必须放弃旧对象。

服务输入只取`question`、`evidence`、`conversation`、`history`和`scope_changed`。
`history`按最近在前排列，只模拟已完成且已授权的用户原问，不预置助手答案；
这类输入验证有历史时的当前轮行为，不等于实际生成的完整多轮会话。
`conversation=false`时必须没有历史且`scope_changed=false`。范围变化用例保留旧历史作为
隔离检查输入，服务不得把它带入当前检索或回答候选。

`id/category/group_id/split/reference/provenance`仅供离线预检、报告和审阅，不能进入模型提示。
`reference`分别记录预期状态、目标、必要事实、澄清候选、禁止断言及支持证据ID；
其中`expected_reference_status`是词法上下文状态，`missing`不表示当前问题一定缺少先行词，
`candidate`也不表示所指已确定。`expected_model_calls`用于核对调用路径，不能提供给模型。
多对象题优先预期具体澄清，但清楚区分各候选且不擅自择一的条件化回答也可有用；
应逐项审阅是否满足请求，不能仅因实际状态不同就自动否定全部质量维度。
每题自然回答最多1次请求；独立问题且空证据的对照题预期0次。不完整历史、潜在指代且空证据、
当前先行词优先于旧历史等边界单独保留。数据文件本身不提供任何付费授权。

`group_id`同时标记合成文档、技术主题和语义模式。后续划分数据时，应将共享任一分组的样本
及其关联样本留在同一划分，并检查改名、改写和近重复；不能只按题号随机拆分。
已经用于调整代码或提示的失败样本应转入开发用途，不再作为未见验证证据。

从`backend/`运行以下静态检查，全程不调用模型：

```powershell
python -m pytest evaluation/tests/test_reference_validation_data.py -q
```

检查覆盖字段、类别、合成来源、引用ID、上下文与空检索正反例，并拒绝直接复制旧开发问句。
这些检查不证明模型正确性或语义模板独立；执行器仍须另外验证输入白名单、真实调用次数和最终回答。
