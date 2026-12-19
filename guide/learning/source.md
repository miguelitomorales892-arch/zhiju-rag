# 后端源码索引　从行为找到文件和函数

[学习目录](README.md) · [第 14 章串讲](14.md) · [面试手册](../interview.md)

这里按 ed5c84c 的实际目录列出知据后端的 96 个 Python 文件和问答提示词。左列是文件，右列是从源码提取的主要公开入口及所在行。点击名字可打开本机文件，在离线读本中还能查看带行号的代码。空的 `__init__.py` 也列在内，避免误以为它藏有业务逻辑。下划线开头的辅助函数可以在同一文件搜索。

**怎样读一个陌生函数**　先看签名和返回值，圈出外部依赖。再找第一个 return 或 raise，弄清什么情况下提前结束。最后看数据库、模型或磁盘调用之前和之后各检查了什么。回到调用者，判断失败是交给上层处理、回退还是终止。

## 编辑器里如何跟踪调用

把文件名从下面索引带到 PyCharm。双按 Shift 搜索，核对路径后打开。Ctrl+F 找定义，Ctrl+B 从调用进入实现，Alt+F7 看谁使用这个定义。若结果来自多个模块，先看 backend/src/zhiju，再看 backend/tests 中的测试如何构造输入。只想摸清一条路径时，从测试函数左边的小三角选 Debug，比直接运行被导入的文件更容易看到参数值。

比如 [test_health.py](../../app/backend/tests/test_health.py) 里的 `create_app` 可以直接 Ctrl+B 追到应用工厂。`client.get("/health")` 中的 "/health" 只是字符串，这时在项目内搜索 `@router.get("/health")` 更有效。在对应路由的 return 行打断点，回到测试左侧选 Debug，验证这条路径是否真的经过它。

## 跟着一个词找到三处程序

第一次查源码，试着回答「为什么第 14 章的 4 次重试还能拥有合法的 E1」。在离线图文版顶部输入带 `@` 的内容，点结果会打开对应文件并高亮匹配行。按 Esc 回书页。分章读者直接点下面的文件，按 Ctrl+F 搜去掉 `@` 的文字。小括号是区分函数调用和普通文字的线索。

1. 搜 `@def validate_citations`，进入 [citations.py](../../app/backend/src/zhiju/chat/citations.py#L86)。`def` 找的是函数定义。先读括号左、右两个输入，左边是回答文本，右边是本轮引用表。向下找到 allowed，里面存的是每条证据的短编号。
2. 搜 `@validate_citations(`，在结果里选 [lab.py](lab.py#L104)。这一处在调用函数。把调用方的 `prepared.citations` 对应到定义里的 `citations`，观察返回值交给了变量 `checked`。定义和调用常常分散在不同文件里。
3. 搜 `@def prepare_context`，打开 [context.py](../../app/backend/src/zhiju/chat/context.py#L296)，倒查这些引用从哪里来。另搜 `@validate_citations(` 并留意业务文件和测试文件。路径含 `tests` 的条目是用例，展示哪种输入应得到哪种结果，不能当成每次用户提问都会执行的步骤。

试着不看答案补一句「编号核对函数需要什么额外判断才能发现次数错误」。先从 E1 取回适用对象、条件和次数，再和正文里的对应事实比较。只扩充合法编号列表无法获得这个能力。现在回到 [第 14 章两次断点练习](14.md) 观察这两个不同的值。

检索范围是这本读本内嵌的文件。找不到结果时，缩短到函数名，或从下面的文件目录找，再用编辑器对完整 app 搜索。业务包里有几处同名的 chat.py，阅读时同时看它属于 api/routes、api/schemas 还是 model_gateway。

## 先选一条路

| 你要查什么 | 第一个断点 | 接着看 |
| --- | --- | --- |
| 接口为什么没启动 | __main__.main | settings → main.create_app → core.readiness |
| 上传以后为什么搜不到 | knowledge_base.documents.process_upload | tasks.worker.dispatch_documents → indexing.process_index → retrieval.search_detailed |
| 追问为什么沿用了旧对象 | chat.turns.stream_task | followups.resolve_question → private_store → context.prepare_context |
| 有证据为什么没显示正文 | chat.service.stream_answer | model_gateway.chat → AnswerParser.feed → runtime → turns |
| 为什么历史原文无法回查 | knowledge_base.retrieval.read_source | 查账号、库、文档、代次以及删除状态 |
| 评测的数字从哪来 | [评测入口](../../app/backend/evaluation/README.md) | [证据得分](../../app/backend/evaluation/run_acceptance.py) → [计时](../../app/backend/evaluation/acceptance.py) → [第 12 章](12.md) |

## 启动与配置　zhiju

从 __main__ 的命令行参数追到 create_app，辨认哪一步开始真正启动服务。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/__init__.py) | 标记 Python 包，不执行实际业务。 | — |
| [`__main__.py`](../../app/backend/src/zhiju/__main__.py) | 从启动参数取得配置文件路径，校验后交给 Uvicorn。 | main · 11 |
| [`main.py`](../../app/backend/src/zhiju/main.py) | 创建应用，注册中间件与路由，进入和退出时管理公共资源。 | create_app · 33 |
| [`settings.py`](../../app/backend/src/zhiju/settings.py) | 把进程环境和配置文件转换为有类型、有边界的运行设置。 | Settings · 8 |

## 接口公共机制　api

先看 dependencies 提供的身份，再看每种错误怎样成为可以公开的响应。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/api/__init__.py) | 标记 Python 包，不执行实际业务。 | — |
| [`dependencies.py`](../../app/backend/src/zhiju/api/dependencies.py) | HTTP 请求共享的连接、身份与管理员权限入口。 | get_database_engine · 22、get_settings · 30、require_browser_request · 38、get_token · 47、get_current_user · 66、get_admin · 82、get_runtime_settings · 92 |
| [`errors.py`](../../app/backend/src/zhiju/api/errors.py) | 统一错误响应，数据库异常和校验输入不暴露给调用者。 | domain_error_handler · 25、database_error_handler · 55、validation_error_handler · 65、register_error_handlers · 80 |
| [`no_store.py`](../../app/backend/src/zhiju/api/no_store.py) | API正文和身份相关响应不进入浏览器或中间代理缓存。 | NoStore · 7 |
| [`upload_limit.py`](../../app/backend/src/zhiju/api/upload_limit.py) | 在 multipart 解析前限制总请求体，包含没有 Content-Length 的流。 | BodyTooLarge · 7、UploadBodyLimit · 11 |

## 路由　api/routes

找装饰器里的方法和路径，看看是普通响应、事件流还是后台任务申请。请求体与登录账号分别从哪里来？

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/api/routes/__init__.py) | 标记 Python 包，不执行实际业务。 | — |
| [`auth.py`](../../app/backend/src/zhiju/api/routes/auth.py) | 成员注册、浏览器与 API 登录、当前身份和密码维护。 | register · 25、login · 52、browser_login · 61、current_user · 80、change_password · 94、logout · 111 |
| [`chat.py`](../../app/backend/src/zhiju/api/routes/chat.py) | 鉴权后的 POST SSE。事件错误不伪装成 HTTP 成功完成。 | chat_stream · 23 |
| [`conversations.py`](../../app/backend/src/zhiju/api/routes/conversations.py) | 会话及记忆管理。管理员使用与其他账号相同的本人数据接口。 | list_conversations · 26、create_conversation · 39、read_conversation · 48、rename_conversation · 68、delete_conversation · 77、read_memories · 84、set_auto_memory · 92、save_memory · 100、edit_memory · 105、delete_memory · 114 |
| [`documents.py`](../../app/backend/src/zhiju/api/routes/documents.py) | 授权后解析 multipart，逐文件提交与返回结果。 | submit_uploads · 49、list_uploads · 108、get_upload · 125、review_upload · 131、cancel_upload · 148、retry_upload · 156、preview_upload · 164、download_original · 181、review_quality · 209、reparse_upload · 219 |
| [`health.py`](../../app/backend/src/zhiju/api/routes/health.py) | 分别检查进程能否响应及数据库能否执行只读查询。 | check_health · 16、check_database_health · 22 |
| [`indexing.py`](../../app/backend/src/zhiju/api/routes/indexing.py) | 管理员显式索引，启用账号独立检索和读取当前来源。 | request_index · 59、list_generations · 80、get_generation · 90、retry_generation · 99、cancel_generation · 108、list_documents · 117、rollback_generation · 127、search · 146、debug_search · 169、read_source · 211、read_source_tables · 229、delete_document · 255 |
| [`knowledge_bases.py`](../../app/backend/src/zhiju/api/routes/knowledge_bases.py) | 公共知识库读取与管理员维护入口。 | list_knowledge_bases · 21、get_knowledge_base · 35、get_knowledge_base_stats · 45、create_knowledge_base · 55、update_knowledge_base · 72、delete_knowledge_base · 86 |
| [`operations.py`](../../app/backend/src/zhiju/api/routes/operations.py) | 管理员配置与运行入口。读写权限和正文隐私与普通业务保持一致。 | readiness · 45、ConfigChange · 52、RestoreConfig · 58、ProbeConfig · 62、FeedbackBody · 68、FeedbackStatus · 75、FeedbackView · 79、AuditView · 89、list_audit · 100、configuration_view · 124、read_models · 165、change_models · 173、restore_models · 182、test_models · 206、list_traces · 259、read_trace · 290、give_feedback · 304、feedback_queue · 316、review_feedback · 342、read_summary · 369、clear_expired · 375 |
| [`scoped.py`](../../app/backend/src/zhiju/api/routes/scoped.py) | 列出普通用户可以明确选入比较或摘要的文档代次。 | comparison_sources · 15 |
| [`url_imports.py`](../../app/backend/src/zhiju/api/routes/url_imports.py) | 受控单页网页预览、确认与刷新入口。 | preview_url · 21、confirm_url · 48、refresh_url · 57 |
| [`users.py`](../../app/backend/src/zhiju/api/routes/users.py) | 管理员创建账号、管理角色与状态、重置密码。 | list_users · 21、create_user · 35、reset_password · 51、update_user · 64 |

## 请求与响应契约　api/schemas

把每个外来字段与数据库列做对照，注意哪些字段只能由服务端产生。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/api/schemas/__init__.py) | HTTP 输入输出模型，不承担数据库持久化。 | — |
| [`accounts.py`](../../app/backend/src/zhiju/api/schemas/accounts.py) | 账号接口只输出必要信息，密码仅作为秘密输入。 | LoginRequest · 14、UserCreate · 20、ResetPasswordRequest · 24、ChangePasswordRequest · 29、UserUpdate · 33、UserView · 48、LoginResponse · 57 |
| [`chat.py`](../../app/backend/src/zhiju/api/schemas/chat.py) | 单轮问答只接受问题与库范围，拒绝客户端注入模型配置或证据。 | ChatRequestBody · 19 |
| [`conversations.py`](../../app/backend/src/zhiju/api/schemas/conversations.py) | 私有数据 API 只接受本人可编辑字段，账号和来源字段由服务端赋值。 | ConversationCreate · 34、ConversationRename · 38、ConversationView · 42、TurnView · 50、ConversationDetail · 62、MemoryWrite · 66、MemorySetting · 70、MemoryView · 74、MemoryList · 82 |
| [`documents.py`](../../app/backend/src/zhiju/api/schemas/documents.py) | 申请状态与逐文件结果，不在普通状态接口返回原文。 | UploadView · 12、UploadResult · 49、ReviewRequest · 55、UploadReviewRequest · 60、ReparseRequest · 66、UrlPreviewRequest · 71、UrlPreviewResult · 77 |
| [`indexing.py`](../../app/backend/src/zhiju/api/schemas/indexing.py) | 索引任务与公开检索的数据契约。 | IndexRequest · 12、RollbackRequest · 25、GenerationView · 30、DocumentView · 51、SearchRequest · 60、SearchHit · 75、SearchResponse · 95、DebugHit · 103、DebugResponse · 114 |
| [`knowledge_bases.py`](../../app/backend/src/zhiju/api/schemas/knowledge_bases.py) | 知识库请求约束与对外响应。 | KnowledgeBaseCreate · 13、KnowledgeBaseUpdate · 29、KnowledgeBaseStats · 50、KnowledgeBaseView · 59 |

## 身份　auth

区分只执行一次的首位管理员初始化与每次登录都会发生的校验。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/auth/__init__.py) | 账号身份与认证相关业务。 | — |
| [`bootstrap.py`](../../app/backend/src/zhiju/auth/bootstrap.py) | 首个管理员的受控初始化。不承担登录或通用账号管理。 | admin_exists · 15、validate_credentials · 21、create_first_admin · 31 |
| [`service.py`](../../app/backend/src/zhiju/auth/service.py) | 服务端登录会话、普通成员注册和账号维护。 | token_digest · 30、check_login_limit · 70、register · 82、login · 102、resolve_session · 128、logout · 147、change_password · 161、require_admin · 190、list_users · 200、create_user · 213、reset_password · 253、update_user · 270 |

## 问答　chat

先读 types 认对象，再从 turns 选择任务，进 service，最后按终态追到 private_store。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/chat/__init__.py) | 知识库问答与引用业务。 | — |
| [`budget.py`](../../app/backend/src/zhiju/chat/budget.py) | 所有模型入口共用日预留账本。沿用DeepUsage存储，不迁移或清零旧消耗。 | DeepBudget · 15 |
| [`calculations.py`](../../app/backend/src/zhiju/chat/calculations.py) | 回答可把数值留给本地计算。仅解释有限的数学表达式，不执行模型代码。 | render_calculations · 63 |
| [`citations.py`](../../app/backend/src/zhiju/chat/citations.py) | 从已授权片段生成本轮引用。模型不能自行构造来源地址。 | normalize_model_labels · 15、CitationValidation · 21、make_citations · 26、source_labels · 64、validate_citations · 86 |
| [`clarification.py`](../../app/backend/src/zhiju/chat/clarification.py) | 有界澄清状态与确定性选择。不会将模型候选当作系统指令。 | Clarification · 28、IncompleteClarification · 44、SourceDependency · 56、QuestionContext · 64、resolve_selection · 87 |
| [`context.py`](../../app/backend/src/zhiju/chat/context.py) | 纯上下文组织，同源去重、来源多样性、原文截断和完整提示词预算。 | order_context_candidates · 28、ContextBudgetError · 99、PreparedContext · 104、shared_mentions · 121、prepare_context · 296 |
| [`deep.py`](../../app/backend/src/zhiju/chat/deep.py) | 有界的只读检索循环。局部分解后允许一次证据驱动的模型决策。 | iter_deep_search · 145 |
| [`deep_planner.py`](../../app/backend/src/zhiju/chat/deep_planner.py) | 基于已授权证据，只允许模型在结束与一次补查之间选择。 | PlanDecision · 29、model_reservation · 37、plan_next · 72 |
| [`followups.py`](../../app/backend/src/zhiju/chat/followups.py) | 有界追问候选，词法信号只提供上下文，不判定语义歧义或最终所指。 | is_topic_switch · 90、is_correction · 96、is_new_question · 102、shares_source_topic · 110、ResolvedQuestion · 262、resolve_question · 270 |
| [`memory_policy.py`](../../app/backend/src/zhiju/chat/memory_policy.py) | 个人记忆的保守写入与相关性规则。输入只接受当前账号自己发出的文本。 | clean_memory · 37、explicit_content · 49、split_memory_request · 56、declines_memory_write · 67、auto_content · 80、memory_recall · 131、relevant_memories · 152 |
| [`observation.py`](../../app/backend/src/zhiju/chat/observation.py) | 保留可排障的事件元数据，不保留临时问答正文。 | persist_trace · 23、observe_answer · 55 |
| [`private_store.py`](../../app/backend/src/zhiju/chat/private_store.py) | 本人会话、轮次租约与个人记忆。所有权过滤适用于普通账号和管理员。 | PreparedTurn · 44、create_conversation · 88、list_conversations · 97、rename_conversation · 113、delete_conversation · 125、read_conversation · 253、read_memories · 311、set_auto_memory · 317、save_memory · 323、edit_memory · 343、delete_memory · 364、begin_turn · 449、validate_turn · 616、finish_turn · 627 |
| [`runtime.py`](../../app/backend/src/zhiju/chat/runtime.py) | 单进程生成配额与有界事件队列，任务完成后才释放实际资源名额。 | ChatJob · 26、ChatRuntime · 89 |
| [`scoped.py`](../../app/backend/src/zhiju/chat/scoped.py) | 限定代次的完整证据读取与可核验的摘录式比较，独立于 Top-K 检索。 | ComparisonSource · 30、list_comparison_sources · 85、Passage · 197、stream_scoped · 685 |
| [`service.py`](../../app/backend/src/zhiju/chat/service.py) | 单轮问答编排，授权检索、证据约束、流式协议和动态失效检查。 | AnswerProtocolError · 57、AnswerParser · 80、complete_thread · 244、validate_access · 265、stream_answer · 304 |
| [`table_evidence.py`](../../app/backend/src/zhiju/chat/table_evidence.py) | 按原始网格寻找问题提到的行，并在引用范围内对应多层列头。 | TableMatch · 49、match_tables · 87、prioritize_tables · 204、table_rows · 304 |
| [`target_guard.py`](../../app/backend/src/zhiju/chat/target_guard.py) | 单关系属性问答候选，问句计划独立于证据，绑定后由程序生成答案。 | TargetPlan · 37、QuestionStructure · 83、Bridge · 174、AttributeEvidence · 183、EvidenceAnswer · 191、GuardedAnswer · 200、validate_result · 275、answer_with_target · 350 |
| [`turns.py`](../../app/backend/src/zhiju/chat/turns.py) | 会话轮次的领取、检索改写、任务分派和终态保存。 | asks_for_full_summary · 31、stream_task · 116 |
| [`types.py`](../../app/backend/src/zhiju/chat/types.py) | 问答事件与来源契约，不依赖 HTTP。 | Termination · 15、ChatRequest · 27、Citation · 48、ChatEvent · 66 |

## 提示词　chat/prompts

和 context._messages 放在一起看，区分固定的任务说明和某次问题的实际证据。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/chat/prompts/__init__.py) | 随应用分发的问答提示词。 | — |
| [`grounded.txt`](../../app/backend/src/zhiju/chat/prompts/grounded.txt) | 规定模型如何使用已给证据、表达不确定性和提交状态与引用。 | 见文件内容 |

## 本机管理命令　cli

先读 main 的参数解析和失败出口。不要在已有开发库练手。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/cli/__init__.py) | 本地维护命令入口。 | — |
| [`backup.py`](../../app/backend/src/zhiju/cli/backup.py) | 本机 Compose 在线备份与空向量库恢复，不调用外部模型。 | restore_vectors · 118、backup · 163、main · 201 |
| [`init_admin.py`](../../app/backend/src/zhiju/cli/init_admin.py) | 交互式初始化第一个管理员，不接受命令行或环境变量中的账号密码。 | read_password · 19、main · 37 |

## 跨模块能力　core

把一个 request_id 从入口追到终态，辨认哪些内容不能写进日志。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/core/__init__.py) | 跨领域的最小公共契约。 | — |
| [`errors.py`](../../app/backend/src/zhiju/core/errors.py) | 业务错误不依赖 FastAPI，由 HTTP 边界统一转换。 | UnauthenticatedError · 4、ForbiddenError · 8、NotFoundError · 12、ConflictError · 16、RateLimitError · 20、InvalidDocumentError · 28 |
| [`logging.py`](../../app/backend/src/zhiju/core/logging.py) | 仅配置本应用的脱敏问答诊断，不开启第三方 HTTP 调试日志。 | configure_chat_logging · 6 |
| [`readiness.py`](../../app/backend/src/zhiju/core/readiness.py) | 有界无计费依赖探测。进程存活不等于业务依赖可用。 | check_redis · 13、check_vector · 44、check_dependencies · 59 |
| [`request_trace.py`](../../app/backend/src/zhiju/core/request_trace.py) | 服务端生成请求ID，HTTP日志不包含URL参数、身份令牌或正文。 | RequestTrace · 13 |

## 持久化　db

用 models 找表和约束，用 session 找连接，用 audit 找写操作如何进入审计。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/db/__init__.py) | 数据库连接与 ORM 模型。各模块按职责显式导入。 | — |
| [`audit.py`](../../app/backend/src/zhiju/db/audit.py) | 管理变更的最小记录。只在已授权的写事务中调用。 | record_admin_action · 10 |
| [`models.py`](../../app/backend/src/zhiju/db/models.py) | 数据库 ORM，账号与公共知识库。导入模块不会连接数据库或创建表。 | Base · 26、User · 30、KnowledgeBase · 64、AuthSession · 110、LoginLimit · 129、DocumentUpload · 143、Document · 229、IndexGeneration · 258、DocumentChunk · 318、Conversation · 343、ConversationTurn · 362、PersonalMemory · 399、DeepUsage · 419、ModelConfigRevision · 432、AdminAudit · 447、ExecutionTrace · 464、AnswerFeedback · 485 |
| [`session.py`](../../app/backend/src/zhiju/db/session.py) | 数据库引擎、连接资源与只读连通性检查。 | create_database_engine · 8、check_database_connection · 30 |

## 文档与检索组件　file_rag

沿存储、解析、切分、词项、向量、排序的顺序读。输入文本和检索预处理文本要区分开。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/file_rag/__init__.py) | 文件解析与检索组件，不负责账号授权。 | — |
| [`docx_lists.py`](../../app/backend/src/zhiju/file_rag/docx_lists.py) | 恢复 Word 编号定义。不支持的格式明确失败，避免悄悄丢失步骤序号。 | value · 13、list_prefix · 18 |
| [`format_parsers.py`](../../app/backend/src/zhiju/file_rag/format_parsers.py) | 原生文档转规范文本。位置标记属于提取结果，不冒充原文件行号。 | validate_format · 20、code_block · 50、parse_pdf · 57、parse_docx · 64、NativeHTMLParser · 109、parse_html · 251 |
| [`fusion.py`](../../app/backend/src/zhiju/file_rag/fusion.py) | 按名次融合，不把不同检索器的原始分数直接相加。 | RankedHit · 11、fuse_ranks · 20 |
| [`lexical.py`](../../app/backend/src/zhiju/file_rag/lexical.py) | 确定性技术文本词项。原文与定位不受检索预处理影响。 | lexical_text · 10 |
| [`ocr.py`](../../app/backend/src/zhiju/file_rag/ocr.py) | 逐页本地 OCR。所有识别结果必须人工复核后才能建立索引。 | OcrOptions · 18、OcrPage · 26、ParsedDocument · 33、recognize_page · 44、has_large_image · 119、parse_pdf_with_ocr · 147 |
| [`parsing.py`](../../app/backend/src/zhiju/file_rag/parsing.py) | 有时间/内存边界的原件解析。复杂解析隔离在可终止子进程中。 | parse_upload · 17、parse_document · 24、main · 71 |
| [`pdf_tables.py`](../../app/backend/src/zhiju/file_rag/pdf_tables.py) | 从 PDF 的实线网格恢复单元格。坐标以 MediaBox 左上为原点，偏移指向索引原文。 | PdfCell · 15、PdfTable · 24、native_page · 276 |
| [`splitting.py`](../../app/backend/src/zhiju/file_rag/splitting.py) | 保留原文位置的文本切分，Markdown 标题与代码围栏优先独立分段。 | TextChunk · 14、split_text · 25 |
| [`storage.py`](../../app/backend/src/zhiju/file_rag/storage.py) | UUID 原件存储，永不将用户文件名拼接到磁盘路径。 | source_path · 12、save_upload · 21、read_text · 72 |
| [`token_budget.py`](../../app/backend/src/zhiju/file_rag/token_budget.py) | 本地token估算。缺少模型分词数据时明确使用保守字节预算。 | TokenCounter · 22 |
| [`url_fetch.py`](../../app/backend/src/zhiju/file_rag/url_fetch.py) | 受控HTTPS单页抓取，域名白名单、逐跳公网检查、固定IP的TLS连接。 | FetchOptions · 24、FetchedPage · 31、normalize_url · 41、resolve_public · 78、PinnedHTTPSConnection · 111、fetch_page · 131、fetch_isolated · 227、main · 259 |
| [`vector_store.py`](../../app/backend/src/zhiju/file_rag/vector_store.py) | 仅封装向量读写，不读取业务权限或信任 payload 正文。 | VectorStoreError · 16、VectorHit · 21、generation_filter · 28、VectorStore · 40、create_vector_client · 225 |
| [`web_page.py`](../../app/backend/src/zhiju/file_rag/web_page.py) | 静态网页提取与登录页检测。不执行脚本或获取页面子资源。 | WebPage · 13、PageInspector · 19、extract_web_page · 118 |

## 知识库业务　knowledge_base

从 documents 的上传申请读到 indexing 的代次，切换后看 retrieval 如何只读当前版本。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/knowledge_base/__init__.py) | 公共知识库业务与生命周期。 | — |
| [`documents.py`](../../app/backend/src/zhiju/knowledge_base/documents.py) | 上传申请、审核与可取消的文本解析。不把 parsed 当作已可检索。 | submit_upload · 50、get_upload · 126、list_uploads · 137、review_upload · 168、change_upload · 224、pending_dispatches · 269、process_upload · 303、review_quality · 435、reparse_upload · 470 |
| [`index_cleanup.py`](../../app/backend/src/zhiju/knowledge_base/index_cleanup.py) | 先隐藏文档，后可恢复清理。保存墓碑以重复消除迟到写入。 | hide_documents · 29、delete_document · 47、cleanup_indexes · 61 |
| [`index_lifecycle.py`](../../app/backend/src/zhiju/knowledge_base/index_lifecycle.py) | 已发布代次的回退，先校验派生索引，再加锁复核并切换发布指针。 | rollback_generation · 77 |
| [`indexing.py`](../../app/backend/src/zhiju/knowledge_base/indexing.py) | 索引任务的持久排队、租约与原子发布。外部调用不占用数据库事务。 | space_signature · 38、request_index · 54、list_generations · 175、get_generation · 192、retry_generation · 204、queue_approved_uploads · 231、pending_indexes · 270、cancel_generation · 299、process_index · 360 |
| [`operations.py`](../../app/backend/src/zhiju/knowledge_base/operations.py) | 运行摘要与反馈事务。管理者只能看到无正文的统计和显式提交的意见。 | cutoff · 21、visible_trace · 26、submit_feedback · 45、cleanup_history · 63、summary · 79 |
| [`retrieval.py`](../../app/backend/src/zhiju/knowledge_base/retrieval.py) | 公开检索与来源，外部查询前后均以数据库状态为准。 | list_documents · 126、search · 134、search_detailed · 158、validate_sources · 538、read_source · 562、read_source_snapshot · 630、read_source_tables · 644、read_source_record · 669 |
| [`retrieval_types.py`](../../app/backend/src/zhiju/knowledge_base/retrieval_types.py) | 检索选项在独立查询和问答中共享，未知值在入口明确拒绝。 | SearchOptions · 14、SearchHit · 42、SearchResult · 72、DeepBudgetExceeded · 84 |
| [`service.py`](../../app/backend/src/zhiju/knowledge_base/service.py) | 公共知识库管理。删除时先停止可见性，再清理申请原件。 | list_knowledge_bases · 19、get_knowledge_base · 38、get_knowledge_base_stats · 53、create_knowledge_base · 98、update_knowledge_base · 129、delete_knowledge_base · 178 |
| [`url_imports.py`](../../app/backend/src/zhiju/knowledge_base/url_imports.py) | 管理员网页预览和不可变快照，抓取失败不会修改已发布版本。 | preview_url · 21、confirm_url · 102、refresh_url · 135 |

## 外部服务　model_gateway

比较请求格式、输入上限、异常转换与响应检查，找出失败时谁决定是否降级。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/model_gateway/__init__.py) | 外部模型的有界调用与响应校验。 | — |
| [`chat.py`](../../app/backend/src/zhiju/model_gateway/chat.py) | DeepSeek 的 LangChain 适配，只返回答案正文，管理请求超时与响应流。 | ChatModelError · 24、ChatCircuit · 32、ChatModelDelta · 105、ChatModelClient · 110 |
| [`configuration.py`](../../app/backend/src/zhiju/model_gateway/configuration.py) | 版本化运行参数。服务地址和密钥始终只来自部署环境。 | ModelOptions · 20、apply_options · 55、config_version · 61、get_effective_settings · 84、save_configuration · 97 |
| [`embeddings.py`](../../app/backend/src/zhiju/model_gateway/embeddings.py) | OpenAI 兼容的同步嵌入接口。错误不包含密钥、原文或响应体。 | EmbeddingError · 20、EmbeddingClient · 28 |
| [`errors.py`](../../app/backend/src/zhiju/model_gateway/errors.py) | 供应商错误归一化，不引用响应体或带凭据的异常字符串。 | response_code · 4、safe_message · 17 |
| [`rerank.py`](../../app/backend/src/zhiju/model_gateway/rerank.py) | 千问DashScope文本重排。仅接受完整索引排列，不信任返回的正文。 | RerankError · 16、RerankResult · 25、RerankClient · 30 |
| [`retrieval_http.py`](../../app/backend/src/zhiju/model_gateway/retrieval_http.py) | 检索和生成借用应用内各自的直连连接池，鉴权和 Cookie 留在请求客户端。 | BorrowedTransport · 9、BorrowedAsyncTransport · 19、create_client · 37 |

## 任务入口　tasks

对照第 10 章分清持久化状态、派发消息与真正执行任务。

| 文件 | 这部分代码的职责 | 主要入口 · 行号 |
| --- | --- | --- |
| [`__init__.py`](../../app/backend/src/zhiju/tasks/__init__.py) | Linux 后台任务适配层，业务处理仍由领域服务完成。 | — |
| [`worker.py`](../../app/backend/src/zhiju/tasks/worker.py) | Linux Celery worker 与周期调度入口，环境仅由容器注入。 | process_document · 23、dispatch_documents · 45、cleanup_index_task · 59、process_index_task · 85、create_celery · 97、main · 144 |
