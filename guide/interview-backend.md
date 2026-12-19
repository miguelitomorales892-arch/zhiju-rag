# 后端框架面试专题　从一次请求追到一次可靠交付

[返回面试手册](interview.md) · [LangChain 与 RAG 专题](interview-ai.md) · [上下文与记忆场景卷](interview-context.md)

本专题共 46 组。前 30 组从接口讲到后台工作，31～38 从公开面经延伸到故障排查，39～46 是系统设计与优化推演。初学者可以先做开篇的进程内请求实验，再到第 21 题生成 SQL，最后用文末的三组测试串起接口、问答与后台任务。

**练口述时先把项目名遮住。** 假设面试官没见过你的代码，先用 30 秒讲清要保证什么、最容易在哪里失效、怎样处理。再拿一个真实实现或算例证明。比如面试官问“提交超时能不能重试”，第一句可以答“我先确认接收方有没有办法认出同一次操作。请求方超时，只能说明它没等到确认，后台可能已经办完了”。再说明如何查证，最后才讲框架参数。若对方追问自己做过什么，只说实际参与且能解释的部分。

| 想练什么 | 题号 | 入门复习 |
|---|---|---|
| FastAPI、Uvicorn、路由、生命周期、依赖和中间件 | 01～06 | [第 1 章](learning/01.md) · [第 2 章](learning/02.md) |
| Pydantic、响应模型、异常和认证授权 | 07～11 | [请求和数据库](learning/02.md) |
| Python 异步、线程、SSE、取消与测试 | 12～18 | [流式问答](learning/06.md) · [故障处理](learning/11.md) |
| SQLAlchemy、PostgreSQL、事务与索引 | 19～25 | [向量与索引](learning/04.md) · [版本管理](learning/10.md) |
| Celery、Redis、任务恢复和运行排查 | 26～30 | [上传与解析](learning/03.md) · [任务和发布](learning/10.md) |
| 代理、部署与进程扩容 | 31～32 | [工程化与部署](learning/13.md) |
| 慢查询、联合索引、分页与事务隔离 | 33～35 | [请求和数据库](learning/02.md) |
| Redis 持久化、队列积压、缓存设计 | 36～38 | [故障处理](learning/11.md) |
| 接口幂等、跨进程限流、重试风暴、异步并发 | 39～42 | [任务与发布](learning/10.md) · [容量保护](learning/11.md) |
| 内存排查、会话竞争、向量迁移、优化验收 | 43～46 | [上下文](learning/context.md) · [向量](learning/04.md) · [评测](learning/12.md) |

**面经怎样用。** 公开面经是个人回忆，只用来选择提问角度，不代表某家公司固定题库或出现频率。下文按知据源码重新组织答案。题中的假设、纸上算例和候选改造都不能写成已经上线的功能或亲历事故。遇到其他数据库的面经，保留问题，用本项目实际采用的 PostgreSQL 重新推导。

## 先走一条完整请求，再开始练习

**只看一个建库例子。** 有人希望创建名叫 Gateway 的公共知识库。请求方法 `POST` 表示提交创建操作，地址 `/knowledge-bases` 决定要交给哪条路由，请求头携带身份，正文用 JSON 交代名称等内容。JSON 可以想成跨语言传输的字段和值，每个字符串要用双引号。把下表中的每行连成一句口语，就能讲出后端的分工。

| 问题 | 具体对象与动作 | 看哪题 |
|---|---|---|
| 谁接住字节，怎么找到处理函数 | Uvicorn 接收 HTTP 请求。FastAPI 根据方法和路径匹配 [create_knowledge_base 路由](../app/backend/src/zhiju/api/routes/knowledge_bases.py) | 01～03 |
| 谁能做，输入合不合法 | `AdminUser` 检查身份与角色，`KnowledgeBaseCreate` 检查名字等字段。函数体只处理两者均通过的请求 | 04～11 |
| 谁把结果存下来 | [同名服务函数](../app/backend/src/zhiju/knowledge_base/service.py)在写事务里复查权限，写库记录和管理审计，一起提交 | 19～24 |
| 谁把数据转回响应 | 路由用 `KnowledgeBaseView.model_validate` 按公开字段读取对象，框架返回 JSON，成功状态为 201 | 08～10 |
| 以后上传和问答也在这个调用里吗 | 创建库不上传、不建索引、不生成回答。资料发布和问答各有自己的请求与失败边界 | 12～18、26～30 |

**第一次读函数签名。** `body: KnowledgeBaseCreate` 的冒号左边是变量，右边是期望的类型。`-> KnowledgeBaseView` 说明正常返回什么。`@router.post(...)` 是装饰器，在注册阶段让框架记下这个函数如何被调用。真正收到请求时框架再准备实参并调用它。`service.create_knowledge_base(...)` 则是函数体内的普通 Python 调用，框架不会替它检查管理员权限。服务层在写入前再查一次，正是为了保护直接调用和并发变更。

### 先运行四次建库请求，找出每一次停在了哪里

在 [PyCharm 准备](learning/pycharm.md) 指定的项目里，展开 `learning → practice`，打开 [p_backend_lab.py](learning/practice/p_backend_lab.py)。文件最后依次调用 `create_requests()`、`patch_fields()`、`compile_sql()`，对应本节的请求实验、第 8 题的修改参数和第 21 题的 SQL。先右键编辑区选 **Run 'p_backend_lab'**，在下方 Run 窗口找到 `HTTP [401, 403, 422, 409] 服务调用次数 1`。日志中的请求编号、耗时每次都会变化，先只看这四个状态码。若报找不到模块，运行 [check_setup.py](learning/practice/check_setup.py) 核对项目解释器和源码根。

**先找出哪里用了替身。** 在 `create_requests` 里，脚本用 `Settings(_env_file=None, ...)` 显式给出虚构配置，模型日预算为零。`create_app(settings)` 生成真实 FastAPI 应用。测试用的 `actor` 是仅存在于本次进程里的用户，`engine` 是 SQLite 内存引擎。下面是文件里的关键部分。

```python
path = "/knowledge-bases"
with (
    patch("zhiju.main.create_database_engine", return_value=engine),
    patch(
        "zhiju.knowledge_base.service.create_knowledge_base",
        side_effect=ConflictError("duplicate"),
    ) as create,
    TestClient(app) as client,
):
    anonymous = client.post(path, json={"name": "Gateway"})
    app.dependency_overrides[get_current_user] = lambda: actor
    member = client.post(path, json={"name": "Gateway"})
    actor.is_admin = True
    blank = client.post(path, json={"name": "  "})
    duplicate = client.post(path, json={"name": "Gateway"})
```

`patch` 只在 `with` 范围内暂时替换指定对象。第一个替身在应用启动时交出内存引擎，第二个替身拦住真实建库服务并模拟重名冲突。`TestClient` 在当前进程调用路由，不监听端口。要验证“什么情况下能走到服务”可以这样隔离，真实的同名并发检查还需要独立数据库试验。

**第二遍调试。** 在 `anonymous =` 行点左侧行号旁的空白，出现红点后，右键文件选 **Debug 'p_backend_lab'**。暂停时高亮行还没执行。用 **Step Over** 逐行走，不需要进入网络库。要看一条返回内容，点 **Evaluate Expression**，输入下表的表达式。一次只改一个条件。

| 刚执行哪一句 | 检查哪个值 | 预期和原因 |
|---|---|---|
| `anonymous = client.post(...)` | `anonymous.status_code` | **401**，尚无凭据。此时没有替换身份校验 |
| 设置 `dependency_overrides` 后执行 `member = ...` | `actor.is_admin`、`member.status_code` | False、**403**。框架取到了虚构普通用户，真实的 `get_admin` 仍拒绝 |
| 修改虚构角色再执行 `blank = ...` | `blank.status_code`、`blank.json()["detail"][0]["loc"]` | **422**，位置指向正文的 name，值只有空格。此时 `create.call_count` 仍为 0 |
| `duplicate = client.post(...)` | `duplicate.status_code`、`create.call_count` | **409**、1。合法请求终于抵达建库服务的替身，被模拟成重名冲突 |

核对完最后一行，先移除 `anonymous =` 的断点，按 F9 到结束。

**第三遍进项目源码。** 在 [get_admin](../app/backend/src/zhiju/api/dependencies.py) 的 `if not user.is_admin` 处和[建库路由](../app/backend/src/zhiju/api/routes/knowledge_bases.py)中 `service.create_knowledge_base(...)` 处各放一个断点，回到练习文件再 Debug。用 **Resume Program** 看哪些请求停在角色检查、哪些真正进入路由函数。服务被替换后，原服务函数内不会停。这里不需要修改业务代码、启动 Uvicorn 或填写开发账号。结束后点掉两处断点，再做文末有计时要求的测试。

**顺带复习 PATCH。** 在 `patch_fields` 的 `print` 行放断点，重新 Debug 练习。两次暂停先后检查 `change.model_fields_set`、`supplied` 和 `non_null`，这三项直接解释第 8 题。

```python
for data in [{"description": "demo"}, {"project_tag": None}]:
    change = KnowledgeBaseUpdate.model_validate(data)
    supplied = change.model_dump(exclude_unset=True)
    non_null = change.model_dump(exclude_none=True)
```

第一次两种导出都只含 `{"description": "demo"}`，第二次 `supplied` 含 `{"project_tag": None}`，`non_null` 却是空字典。看完移除断点，F9 到结束，避免第 21 题提前停在这里。这里的两个字典是 Python 数据，送上网络时 `None` 才编码为 JSON 的 `null`。

## 一　FastAPI 如何接待请求

[简智新创后端一面复盘](https://www.nowcoder.com/feed/main/detail/c2024add8b69475599839ceb0a8e7824)把 FastAPI、中间件、依赖注入和请求流程放在同次面试里。建议把第 1、4、6 题连起来讲，最后用第 31 题区分入口代理和应用内部发生的事。

### 01　FastAPI、Starlette、Uvicorn、ASGI 分别负责什么？

**回答**　把客户端发出的请求送到一个 Python 函数，需要网络服务器、通信约定和应用框架。Uvicorn 负责监听连接、处理 HTTP 协议，把请求交给应用。ASGI 约定应用怎样接收请求事件、送出响应事件，并处理启动和关闭。Starlette 提供请求、响应、中间件、流式返回等基础设施。FastAPI 在这些基础上利用类型标注、依赖和 Pydantic 模型组织接口。

**追问一　能说出一次调用涉及的对象吗？**　看 [__main__.py](../app/backend/src/zhiju/__main__.py)。Uvicorn 调用 [create_app](../app/backend/src/zhiju/main.py) 创建应用。HTTP 请求到来时，应用拿到包含路径、方法等信息的 `scope`，通过 `receive` 获取请求体等输入，向 `send` 发送响应头和正文事件。请求进入中间件与路由，最后调用匹配的函数。

**追问二　为什么选择这套组合？**　知据需要结构化请求、明确的输入上限、共享身份依赖及异步输出流。FastAPI 便于把这些要求放在可读的函数签名里。代价是仍需理解底层事件和同步阻塞。换成其他框架也能实现这些能力，选型理由应落到应用实际使用的能力和维护成本。

### 02　路由是怎么注册的？路径参数、查询参数和请求体怎样区分？

**回答**　[知识库路由](../app/backend/src/zhiju/api/routes/knowledge_bases.py)先建 `APIRouter`，设置 `/knowledge-bases` 前缀，再用装饰器登记方法、路径和函数。应用工厂执行 `include_router` 后，这些入口才被应用使用。`GET /knowledge-bases/{knowledge_base_id}` 中的 ID 来自路径，列表 `?offset=0&limit=20` 中的两个值来自查询字符串，`POST /knowledge-bases` 的创建模型从 JSON 正文取得。

**追问一　同一路径为什么能有两种业务？**　方法也参与匹配。列表读取使用 GET，建库使用 POST。路径存在但方法不支持时通常会看到 405。路径根本没有注册时先检查 404。还要留意业务代码也可以因资源不可见返回 404。

**追问二　框架能自动识别所有约束吗？**　类型和 `Query(ge=1, le=100)` 能检查基本输入。项目中的上传入口直接读取 `request.form`，还通过 `openapi_extra` 补充表单描述。接口文档只描述调用契约，实际权限和文件检查仍由后端执行。看[上传路由](../app/backend/src/zhiju/api/routes/documents.py)。

**连续追问　同样传错字符串，为什么会看到 404 或 422？**　先假设已携带有效身份。`GET /knowledge-bases/not-a-uuid` 能匹配带占位符的路径，但值不能转成 UUID，参数校验失败为 422。格式合法的 UUID 若查不到可见库，服务抛业务异常返回 404。列表中的 `offset` 为跳过多少项，默认 0，`limit` 为最多取多少项，默认 50，范围 1 到 100。传 `limit=0` 在查询数据库之前就应被参数规则拒绝，这里的数据库指列表业务查询，身份校验仍可能查库。

### 03　为什么用应用工厂和 lifespan？全局创建一个连接有问题吗？

**回答**　应用工厂是一段返回应用对象的函数。知据允许传入测试配置，正常进程则读指定配置路径。`lifespan` 把引擎、问答运行对象和模型传输连接池的创建及关闭放在同一个地方。`yield` 之前准备，应用运行期间复用，`finally` 中等待任务退出，再关闭资源。

**追问一　为什么不能把一个数据库连接一直给所有请求用？**　多个请求有不同事务、异常和提交边界，共用同一条业务连接很容易互相影响。引擎可以管理一组可借用的连接，每次用完归还。热重载或多个进程也应分别建立自身资源。

**追问二　怎样证明真的关闭了？**　[健康测试](../app/backend/tests/test_health.py)替换数据库引擎，并观察 `dispose` 的调用。使用 `with TestClient(...)` 离开上下文后断言释放一次。只检查响应码 200 无法证明生命周期的最后一步执行过。对应[应用工厂代码](../app/backend/src/zhiju/main.py)。

### 04　Depends 依赖注入解决了什么？中间件可以完全替代它吗？

**回答**　依赖注入让函数声明“我需要什么”，让调用方或框架负责准备、复用和释放它。中间件包住请求与响应，适合跨入口都要做的处理。两者都能做认证，区别在于能否从路由参数看出依赖关系，能否按路由组合或替换它们。例如需要有效用户时写 `user: CurrentUser`。这个类型在[依赖文件](../app/backend/src/zhiju/api/dependencies.py)中关联到 `get_current_user`。框架先取得数据库引擎、解析令牌，再把验证后的用户对象作为参数交给接口。`AdminUser` 进一步要求管理员身份。

**追问一　哪些逻辑更适合中间件？**　关联请求编号、禁止响应进入缓存等横跨多数入口的操作适合中间件。认证、管理员身份和运行参数则与具体路由契约有关。健康检查可以公开，管理接口必须在授权后运行。

**追问二　测试如何替换真实依赖？**　在独立测试应用上用 `app.dependency_overrides[get_current_user]` 指向返回虚构用户的函数，可以隔离路由行为。必须另留不替换身份的用例测试实际鉴权。对照[检索路由测试](../app/backend/tests/test_index_boundary.py)与[认证边界测试](../app/backend/tests/test_access_boundary.py)。

**再深一层　读懂依赖之间为什么有先后。** 打开 [dependencies.py](../app/backend/src/zhiju/api/dependencies.py)，从最外层往里读。管理员类型写作 `Annotated[User, Depends(get_admin)]`，第一部分说明最后拿到一个用户，第二部分告诉框架调用哪个函数得到它。`get_admin` 又依赖 `CurrentUser`，后者需要 `Database` 和 `Token`。真正求值时，先从应用状态取引擎、从请求解析令牌，再解析服务端会话，最后检查管理员角色。同一请求里多条依赖需要同一个普通子依赖时，FastAPI 默认可复用本次结果，跨请求仍要校验身份。数据库写事务再次运行的 `require_admin` 是显式业务检查，不能用依赖缓存省掉。

**追问三　一次请求里为什么会声明两次令牌？**　[问答路由](../app/backend/src/zhiju/api/routes/chat.py)同时需要 `CurrentUser` 与 `Token`。前者经 `get_current_user` 也会走 `get_token`。同一个请求、同一依赖和相同缓存条件下，框架默认复用解析结果。`Depends(..., use_cache=False)` 可以要求该处重新执行依赖。重新解析请求头仍只会拿到原令牌，不能据此判定登录仍然有效。见 [FastAPI 子依赖与请求缓存](https://fastapi.tiangolo.com/tutorial/dependencies/sub-dependencies/)。

### 05　带 yield 的依赖和普通 return 有什么区别？为什么用 ContextVar？

**回答**　普通依赖返回一个值。带 `yield` 的依赖可以围绕使用期建立和退出上下文，清理代码要能在异常路径执行。知据的 `get_runtime_settings` 先在线程中读取有效配置，再在上下文里绑定检索传输、回答传输和当前熔断器，把配置交给路由使用。

**追问一　为什么不用一个全局变量保存当前请求的配置？**　协程等待期间，另一个请求也可能运行并改写全局变量。`ContextVar` 让不同异步任务使用各自上下文中的绑定。它隔离的是“当前绑定了哪个对象”，若两个任务刻意绑定同一个连接池，池仍然共享。

**追问二　谁负责关闭借来的连接池？**　[BorrowedTransport](../app/backend/src/zhiju/model_gateway/retrieval_http.py)只转发请求，避免单次客户端关闭时顺手销毁整个应用的连接池。鉴权头留在独立客户端中，底层共享传输由应用生命周期关闭。带代理、显式测试传输或单独工作进程时还要检查具体所有权。源码见[运行配置依赖](../app/backend/src/zhiju/api/dependencies.py)。

**追问三　路由已经 return，流还在发，依赖何时退出？**　看 [FastAPI 对带 yield 的依赖作用域的说明](https://fastapi.tiangolo.com/tutorial/dependencies/dependencies-with-yield/)。默认 `request` 作用域正常发送完响应后才退出，显式 `scope="function"` 会在路由返回和发送响应之间退出。假设把一条数据库连接从依赖借到流结束，慢客户端会延长占用。知据的 `get_runtime_settings` 交出的是设置，绑定的是可共享传输的引用，不能据此说整轮生成一直占用一条查配置的数据库连接。

### 06　中间件怎样限制没有 Content-Length 的上传，又不破坏流式输出？

**回答**　声明长度可能缺失，最终还要看实际收到的字节。[UploadBodyLimit](../app/backend/src/zhiju/api/upload_limit.py)识别上传请求后，用 `bounded_receive` 包装原始接收函数。每收到一次 `http.request` 事件，把这一批正文长度计入当前请求的计数。超出上限就终止解析并返回 413，不先把整个请求读到内存。

**追问一　已有批次限制，为什么单文件还要再检查？**　一个极大的单文件也可能小于整个批次的上限。保存原件时还要分别检查每份文件的大小、字节内容、文件名和结构。压缩格式另有限制解压量的需要。

**追问二　日志中间件是否该缓存整个回答后统一记录？**　这样会推迟首字、增加内存消耗，还可能收集不必要的资料。[RequestTrace](../app/backend/src/zhiju/core/request_trace.py)在发送响应头时加入请求编号，结束时记路由模板、状态及耗时。[NoStore](../app/backend/src/zhiju/api/no_store.py)只改响应头，正文分段继续传递。

**顺着一次 413 找顺序。** [create_app](../app/backend/src/zhiju/main.py)依次添加 `UploadBodyLimit`、`NoStore`、`RequestTrace`。按 [FastAPI 中间件包装顺序](https://fastapi.tiangolo.com/tutorial/middleware/)，这三层中最后加的最先接收请求。超限响应由内层生成时，外面的 `NoStore` 和 `RequestTrace` 仍能处理响应头。若请求在入口代理就被拦住，应用这三层都没有运行。

**现场算一笔。** 按[默认设置](../app/backend/src/zhiju/settings.py)，每份上限 20 MiB、每批至多 20 份，应用为整个表单再预留 1 MiB 头部等开销，得到 401 MiB。1 MiB 为 1,048,576 字节。只有一个 30 MiB 文件时，批次总量可能合规，单文件仍超限。反过来，读完每份文件才算整批大小会错过尽早停止接收的机会。这解释了为什么两层限制都要保留。

## 二　Pydantic 和接口边界

### 07　Python 类型标注、Pydantic、数据库约束各管哪一层？

**回答**　类型标注主要帮助阅读和静态检查。Python 普通函数不会仅凭 `question: str` 自动拒绝整数。Pydantic 在构造模型时对传入数据进行解析和约束检查。数据库在多种写入路径和并发事务间维持唯一性、引用和状态取值等约束。三者拦截的问题各有范围。

**追问一　怎么检查“非空字符串”里的空格？**　`min_length=1` 只能保证长度。知据在 [ChatRequestBody](../app/backend/src/zhiju/api/schemas/chat.py) 里用 `field_validator` 检查 `value.strip()`，只有空白就报错。`StrictBool` 要求深入检索开关是布尔值，避免把其他值当成真实选择。

**追问二　多个字段彼此有关时怎么办？**　`model_validator(mode="after")` 在各字段解析后看组合。例如比较任务至少选两个代次，普通问答不接受比较用代次，深入检索只适用于问答。一个合法 UUID 依然可能属于不可查的文档，后续业务查询必须继续验证。

**给我四个输入，我怎样判断哪一层拦截？** 假设其余字段、登录身份均有效，按 [ChatRequestBody](../app/backend/src/zhiju/api/schemas/chat.py) 逐项判断。

| 输入变化 | 结论 | 为什么 |
|---|---|---|
| `"deep_search": "false"` | 422 | 带引号的是字符串，严格布尔值只接受真正的 `true` 或 `false` |
| `"question": "  "` | 422 | 长度足够，去掉空白后无内容，字段校验器拒绝 |
| `task=compare`，两个代次编号完全相同 | 422 | 单个值都可解析，组合校验要求不同版本 |
| 选用两个格式合法、不同但不可访问的代次 | 模型校验可通过，服务还要检查可见性 | 类型系统只掌握格式。若此时已建立事件流，查看流内错误 |

### 08　model_validate 和 model_dump 分别做什么？PATCH 为什么要 exclude_unset？

**回答**　前者从输入对象得到符合模型约束的实例，后者把模型导出为字典等可处理的数据。[知识库模型](../app/backend/src/zhiju/api/schemas/knowledge_bases.py)里的 `KnowledgeBaseView` 允许从 ORM 属性读取公开字段。修改请求使用 `KnowledgeBaseUpdate`，路由用 `model_dump(exclude_unset=True)` 只取调用者确实提供的字段。

**追问一　举个漏写这个参数的后果。**　已有库带标签 `gateway`，管理员只修改描述。如果把未填写的可选字段默认值也交给写逻辑，标签可能被意外清空。省略标签表示保留，显式传 `null` 才表示清除。名称和状态等字段则不允许显式清空。

**追问二　用 exclude_none 能代替吗？**　不能满足这套更新语义，因为显式清空时的 `None` 也会被遗漏。可查看 [update_knowledge_base](../app/backend/src/zhiju/api/routes/knowledge_bases.py) 如何传递字段，以及服务层如何限制允许更新的属性。

### 09　为什么输入和输出要分别建模？直接返回 ORM 对象有什么隐患？

**回答**　[管理员创建用户](../app/backend/src/zhiju/api/routes/users.py)时需要初始密码，账号表存密码哈希，获取当前身份只应返回用户 ID、用户名、角色、启用状态和时间。[账号模型](../app/backend/src/zhiju/api/schemas/accounts.py)分别定义登录输入、用户输出和登录响应。只按输出契约取字段，内部新增加的列不会自动成为对外接口。

**追问一　SecretStr 已经遮住密码，为什么还要处理异常？**　秘密类型只影响特定场合的显示，底层异常、原始输入或请求日志仍可能暴露数据。知据的[校验错误处理器](../app/backend/src/zhiju/api/errors.py)仅挑选位置、类型与说明，移除原输入和上下文。编写自定义错误消息时也应避免把原值拼进去。

**追问二　extra="forbid" 能否单独保护管理员权限？**　它能拒绝模型未声明的字段，例如给问答接口额外传入自选证据。它无法判断调用者是否有权限使用一个确实存在的字段，角色和资源权限仍由依赖及业务查询决定。

### 10　FastAPI 如何统一处理错误？什么时候返回 401、403、404、409、422、429 或 503？

**回答**　[错误映射](../app/backend/src/zhiju/api/errors.py)让业务层抛出有含义的异常，HTTP 层再转为统一响应。缺有效身份用 401，身份有效但无管理权用 403，资源不存在或按规则需要隐藏用 404。创建同名库的状态冲突用 409，输入不符合契约用 422，限流或可识别的预算拒绝用 429，数据库或检索服务故障常用 503。

**追问一　为什么有时 429 没有 Retry-After？**　知道明确的等待窗口，才能可靠提示重试时间。登录限制有具体秒数。单次预算超限通常需要缩小请求，等几十秒不会自动变小。日额度还涉及 UTC 日界。看[限流响应测试](../app/backend/tests/test_access_boundary.py)。

**追问二　模型在流式输出第十秒报错，能改成 503 吗？**　HTTP 响应头可能已经发送，服务器无法重发一个新的状态行。流内要用终止错误事件告知业务结果，追踪数据也要区分成功交付与半途失败。见第 15 题。

**把 HTTP 和业务失败连起来讲。** 以 [chat_stream](../app/backend/src/zhiju/api/routes/chat.py) 为例，身份和输入校验通过后，调用 `stream_task(...)` 得到一个尚未开始逐条输出的异步生成器。调用 `runtime.start` 时若同账号仍在收尾，会在返回流对象前拒绝，HTTP 429。若登记成功，后台任务开始消费生成器，之后发现会话或来源不可访问，[运行时](../app/backend/src/zhiju/chat/runtime.py)可以把对应异常转为 `error` 事件，附上 `source_unavailable` 和清理依据的提示。同理，普通 HTTP 入口的额度异常可映射到 429，流内遇到额度异常则查 `model_budget_exceeded`。定位问题先问“有没有开始发送响应头，失败发生在哪个执行阶段”。

### 11　Bearer、JWT 与服务端会话是什么关系？撤权怎么处理？

**回答**　Bearer 说明调用方怎样凭持有的令牌请求服务，JWT 描述一种令牌格式。知据给脚本登录签发随机字符串，在数据库里保存 SHA-256 摘要、用户及到期时刻，每次验证时联查当前账号状态。密码使用专门的哈希验证流程，不能把处理随机令牌的方法照搬给低熵密码。见[登录与撤销](../app/backend/src/zhiju/auth/service.py)。

**追问一　为什么接受每次多一次查询的代价？**　这个项目需要管理角色、停用账号和主动退出。查服务端记录可以让之后的请求读取最新状态。签名令牌可以减少某些查询，但若需要尽快撤权，通常还要考虑短有效期、撤销状态或版本核对。

**追问二　请求已经开始怎么办？**　[stream_answer](../app/backend/src/zhiju/chat/service.py)在运行中复查会话及来源，通过监视任务周期检查，也在关键动作前复核。检测到失效后停止继续传送，提示清理已显示的依据。必须承认检测和传输存在时间差，已经发出的字节无法从对方手里收回。

**常被混用的三个“会话”。** 登录会话 `AuthSession` 把随机凭据对应到账号和过期时间，用户主动退出会撤销当前这条记录。问答会话 `Conversation` 保存一组连续轮次，决定哪些前文可用于本次追问。ORM 的 `Session` 是一次数据库工作的对象管理器，用完会关闭。关闭数据库 Session 不会自动注销账号，一次问答也可能分多次打开数据库 Session。核对[数据模型](../app/backend/src/zhiju/db/models.py)和[身份解析](../app/backend/src/zhiju/auth/service.py)里的 `resolve_session`。

## 三　Python 异步、流式交付与测试

### 12　什么时候用 def，什么时候用 async def？把所有接口改成异步就更快吗？

**回答**　等待网络、读写数据库属于可能耗时的输入输出工作。异步函数在 `await` 等待可挂起的操作时，可让同一事件循环处理其他任务。纯同步的阻塞调用放在异步函数中直接执行，仍会阻塞该线程。知据用普通 `def` 处理同步的[独立检索](../app/backend/src/zhiju/api/routes/indexing.py)，用 `async def` 协调[问答事件流](../app/backend/src/zhiju/api/routes/chat.py)。

**追问一　异步路由里必须调用同步 ORM 呢？**　让线程池执行同步工作，协程等待结果。示例是 `get_runtime_settings` 用 `run_in_threadpool` 查询有效配置，以及问答把同步检索交给 `complete_thread`。应限制并发，避免线程都在等待上游。

**追问二　普通函数一定会自动进线程池吗？**　FastAPI 调用同步路由和同步依赖时会安排线程执行。自己在 `async def` 中写 `rows = blocking_query()`，解释器直接在当前线程执行它。查 [FastAPI 同步辅助函数规则](https://fastapi.tiangolo.com/async/)和 [Starlette 线程池](https://starlette.dev/threadpool/)。`run_in_threadpool` 走 AnyIO 的线程容量限制，[complete_thread](../app/backend/src/zhiju/chat/service.py)内部用 [asyncio.to_thread](https://docs.python.org/3.14/library/asyncio-task.html#asyncio.to_thread)。不可把两者和问答名额都算成同一个池，更不能把线程容量当作数据库并发承诺。

**追问三　线程能让大批 Python 计算线性加速吗？**　本项目锁定标准带 GIL 的 CPython。多个线程可重叠等待，但大段纯 Python 运算通常受解释器锁制约。耗时解析在独立工作进程中处理，复杂格式还做了子进程隔离。具体库是否在底层释放锁、瓶颈在哪，仍需测量。

**场景变化　一个接口变慢，为什么连健康检查都跟着慢？**　在同一个进程里，一次同步阻塞 500 毫秒，事件循环上的其他协程也可能多等近半秒。先把同一接口的同步等待换成可控的异步等待，保持耗时和请求速率不变，再比较并发健康请求的延迟和事件循环定时器的实际唤醒偏差。若两种都慢，再查 CPU、连接池和进程排队。可在隔离环境用 [asyncio 调试模式](https://docs.python.org/3.14/library/asyncio-dev.html#debug-mode)定位执行过久的回调。

### 13　协程、Task、生成器和异步生成器有什么区别？

**回答**　调用普通 `async def` 函数得到协程对象，要等待或调度它才真正执行。`asyncio.create_task` 把协程安排到事件循环运行，并返回可等待、可取消的任务。包含 `yield` 的普通生成器可逐个提供值，异步生成器还允许在两次产出间等待异步操作，调用方用 `async for` 消费。

**追问一　项目里哪个对象属于哪一类？**　[ChatRuntime.start](../app/backend/src/zhiju/chat/runtime.py)调度 `_produce` 成为后台生产任务。`ChatJob.events` 从有界队列等待事件并依次 `yield`。路由的 `encode` 是异步生成器，把事件转换成文本交给 `StreamingResponse`。

**追问二　为什么关注 aclose 和 aclosing？**　当调用方仅读一半就断开，仍需关闭生成器持有的上游流并执行 `finally`。`async with aclosing(source)` 在退出异步上下文时主动关闭来源。项目在运行入口要求可关闭的异步生成器，避免资源释放仅依赖垃圾回收。

**面试官让我画出两条异步任务，怎样下笔？**

1. 生产侧从 `stream_task` 取事件，经过观测包装交给 `_produce`。如果来源还在等待模型输出，这个协程会挂起，事件循环可以去做别的事。
2. 消费侧由 `StreamingResponse` 驱动 `encode`，它通过 `job.events` 等待队列中的下一条消息。队列空时等待，有事件时取出来并编码成待发送文本。
3. 若下游变慢，队列逐步填满，生产侧在下一次 `put` 等待。若生产侧结束，队列里的 `None` 仅表示内部迭代结束，前面的 `done` 或 `error` 才是调用方能收到的业务结束事件。
4. [真实断连用例](../app/backend/tests/test_chat_http.py)刻意让生产侧发出首段后等待永远不会自动置位的 `asyncio.Event`。请求方主动关闭后，测试看生成器的 `finally` 是否置位另一个信号，并检查运行名额是否归零。这比猜“等三秒总能结束”更有说服力。

### 14　轮询、SSE 和 WebSocket 怎么选？POST 能接收事件流吗？

**回答**　先问更新有多频繁、允许多晚看到、客户端是否要在同一连接上持续发消息。报表十分钟才生成，隔一会儿查一次进度就够。一次提交后服务端持续推文字，SSE 的事件格式比较合适。需要实时双向收发，例如协同编辑，再考虑 WebSocket。浏览器原生 [EventSource](https://html.spec.whatwg.org/multipage/server-sent-events.html#the-eventsource-interface) 不提供设置 POST 请求体的接口。可以用 fetch 发 POST，再自行读取并解析响应流，断线后按业务规则恢复。

**落到一次请求。** 知据用 POST 传结构化问题、库 ID、筛选和会话等正文，响应类型为 `text/event-stream`。服务端发送事件类型、JSON 数据，再用空行结束这一条。下面是说明分帧的简化片段。

```text
event: delta
data: {"text":"收到 HTTP 401 时，"}

event: delta
data: {"text":"不要自动重试。"}

```

**追问一　一次读取一定恰好得到一个事件吗？**　网络可能把一条拆成多块，或把多条合在一起。接收方需要保留未完片段，按事件边界解析。服务端也要处理来自模型的分块，见[AnswerParser.feed](../app/backend/src/zhiju/chat/service.py)怎样缓冲跨包的状态头和标记。

**追问二　断线后原样重发 POST 能从断点继续吗？**　看服务有没有保存生成任务和事件序号。若只存了最终答案，能查询最终状态并取回成品，未必能重放每一段。若必须续传，可以将创建任务与订阅事件分开，按任务 ID、已确认的序号和保留期重放，接收端按序号去重。若服务端已过保留期，应说明能恢复到哪里。知据的[POST 事件流](../app/backend/src/zhiju/api/routes/chat.py)与第 15 题的会话保存不能单独证明支持逐事件续传。

### 15　流式接口几乎全是 HTTP 200，用户却说经常失败，成功率该怎么算？

**回答**　200 表明 HTTP 层已经接受并开始返回。`delta` 表示有部分正文，`done` 是业务终止事件，`error` 表示流内失败。遇到网络中断还可能根本没有终止事件。会话交付要进一步核对最终状态、正文和持久化后能否读回。即便完整交付，也还要检查答案和引用是否正确。

**先约定分母。** 假设 100 次有效请求有 98 次收到 200，其中 4 次中途报错，3 次没有结束事件，其他 91 次完整交付。HTTP 成功率为 98%，用户完整拿到结果的比例为 91%。还要分开统计主动取消、服务超时和未知断连。若客户端没有上报结束事件，只能陈述服务端的观察，不能把“服务端已写出”直接算成“客户端已展示”。

**追问一　什么时候把答案写数据库？**　[stream_task](../app/backend/src/zhiju/chat/turns.py)对持久会话在 `done` 前核验轮次和来源，关闭生成来源，调用 `finish_turn` 保存，再向外产出该事件。未能存储正常结果时按失败或取消收尾，避免把半截文本当作已完成历史。临时问答没有对应的持久会话写入。

**追问二　已经收到 done 就一定答出了问题吗？**　还得检查其 `status`。例如深入检索耗尽预算后，应用可用 `search_incomplete` 说明已找到的资料和未决问题。此时流已按协议结束，但任务目标仍可能未满足。对照[流事件测试](../app/backend/tests/test_chat_stream.py)。

### 16　慢客户端会不会撑爆内存？什么叫背压？

**回答**　生产者生成内容的速度高于消费者读取的速度时，待发送数据会排队。背压是让上游在积压达到上限时等待，限制继续生产的速度。知据在 [ChatJob](../app/backend/src/zhiju/chat/runtime.py) 使用容量为 16 的异步事件队列。生产者执行 `await queue.put(event)`，队列满后需要等空位。

**追问一　有界队列能保证整条链路不会超时吗？**　不能。队列只限制事件个数，每条事件字节数可能不同，其他网络层还有缓冲。若消费者一直不读，生产者也可能一直在等待。因此项目由任务侧持有截止时间，超时时能主动停止任务并通知接收方。

**追问二　普通问答和深入检索的计时点相同吗？**　普通问答在进入 `generating` 阶段后设置生成时限。深入检索在路由启动时传入 60 秒总时限。不能把普通生成超时直接解释成包含所有检索过程的请求总时长。见[队列满时的超时用例](../app/backend/tests/test_chat_stream.py)。

**追问三　队列已经满了，错误事件怎么塞得进去？**　读 `ChatJob.expire`。超时回调先记录原因并请求取消，然后清掉本次任务尚未交出的队列内容，再放入一条 `error` 和内部的结束标记 `None`。若已有撤权取消，优先表达来源不可用。已送到网络的内容无法靠清队列收回，客户端断网时也不能保证收得到最后的失败通知。用例 [test_full_queue_timeout_closes_source_and_sends_one_error](../app/backend/tests/test_chat_stream.py) 检查有界队列满的情形。

### 17　断连后执行 task.cancel()，为什么不能马上归还并发名额？

**回答**　取消异步任务通常在协程下次可中断的等待点生效。底层已经在线程里执行的同步网络调用可能仍然在跑。若此时马上释放名额，账号能连续启动并取消请求，后台线程和外部调用却不断叠加。

**追问一　知据怎么做？**　[complete_thread](../app/backend/src/zhiju/chat/service.py)把同步操作放进线程，以 `asyncio.shield` 隔离外层取消对内部任务的直接传播。接到取消时设置线程可见的 `Event`，等待实际工作结束，处理收尾后重新抛出取消信号。`ChatRuntime` 的生产任务在 `finally` 移除对应账号。

**追问二　如果卡在外部服务永不返回呢？**　线程标记只能协作取消，还需要外部客户端超时、总体容量限制和故障隔离。用[重复取消测试](../app/backend/tests/test_chat_stream.py)的思路让同步工作等待一个受控事件，取消后立即提交第二个请求，先验证被拒绝，再允许旧线程退出并观察名额释放。

### 18　怎样测试断连、竞态和上游异常，才不会偶尔通过？

**回答**　先固定事件顺序，再检查可观察行为。用 `Event` 标记线程已经开始，用另一个 `Event` 控制它何时结束，减少对机器速度的依赖。用 `MockTransport` 返回提前构造好的乱序、超时或非法结果。用独立配置实例化应用，不拿开发数据做故障注入。

**追问一　有 TestClient 为什么还要真实 HTTP？**　进程内客户端适合测试依赖、响应和输入校验，但它可能缓冲响应。[真实断连测试](../app/backend/tests/test_chat_http.py)在回环地址选择临时端口，启动 Uvicorn，用可控异步生成器送出首段并停住。HTTP 客户端读到部分正文后关闭连接，再断言生成器进入清理逻辑。普通与深入两种模式都覆盖。

**追问二　这些测试通过能保证什么？**　能证明指定输入和受控时序下的行为。真实数据库锁、反向代理缓冲、模型限流和生产部署的网络状况仍需独立验证。面试时要说清楚哪些组件真的运行了，哪些被替换了。

## 四　SQLAlchemy 与 PostgreSQL

### 从一张表读懂项目用到的数据库术语

关系数据库用表保存数据，例如 `knowledge_bases` 的一行代表一个知识库，列中放名称、状态、创建人等。SQL 是描述查询或修改的语言。SQLAlchemy 可以把 Python 对象和表关联起来，这一层叫 ORM。它根据 `select(...)` 等表达式生成 SQL，再由驱动发送给 PostgreSQL。数据库侧按规则执行并决定是否接受改动。Qdrant 保存检索用的点，PostgreSQL 记录哪些代次有资格对外提供内容。

| 术语 | 用本项目解释 | 违反时会发生什么 |
|---|---|---|
| 主键 | 一行的唯一身份。知识库用 `id`，每日预算按 `actor_id` 和 `day` 两列共同定位 | 同一账号同一天不能各插一行再各算一份额度 |
| 外键 | 某列要指向另一张表中已经存在的对象，例如 `deep_usage.actor_id` 指向 `users.id` | 引用不存在的账号会违反完整性。账号删除时如何处理依赖行要看具体外键动作 |
| 检查约束 | `knowledge_bases.status` 只允许声明的状态值 | 可以挡住拼错的状态名，无法单独证明从原状态走到新状态合法 |
| 索引 | 额外维护一份便于查找的结构，可对指定范围要求唯一 | 能减少部分查询的扫描量，也会增加写入与存储开销。唯一索引还能阻止条件内重名 |
| 事务 | 把相关写入归为共同完成的一次操作 | 在建库和写审计之间抛出异常时，回滚避免只留下其中一条 |

### 19　Engine、Connection、Session 和事务有什么区别？

**回答**　Engine 负责数据库方言、连接创建和连接池管理。Connection 表示借出的一条连接。ORM Session 跟踪这一组业务操作加载和修改的对象，需要执行 SQL 时使用连接。事务界定一组操作何时一起提交或回滚。知据的 API 进程持有 Engine，服务函数在明确作用域中创建 Session，避免把同一个业务会话拿给多个线程同时操作。

**追问一　为什么启动成功后，数据库检查仍可能失败？**　[create_database_engine](../app/backend/src/zhiju/db/session.py)先创建延迟连接的引擎。`/health` 只证明应用能响应，`/health/database` 才实际借出连接执行 `SELECT 1`。即使后者成功，也未证明应用表已迁移或向量库可用。

**追问二　连接超时、池等待超时和语句超时有什么不同？**　等待空闲连接、建立新连接、执行 SQL 是三个阶段。项目分别设置了 `pool_timeout=5`、`connect_timeout=5` 和 `statement_timeout=5000` 毫秒的语句限制，前两个以秒计。排查时先确认卡在借连接、连网络还是 SQL 等待锁。不能把各自的限制直接说成整个请求的总时限。

### 20　add、flush、commit 和 rollback 什么时候发生？

**回答**　`add` 将新对象交给 Session 跟踪，`flush` 把待执行的改动发到当前事务，仍可以整体回滚。某些查询前可能[自动刷新](https://docs.sqlalchemy.org/en/21/orm/session_basics.html#flushing)，提交也会先刷新。提交成功后，其他事务何时能看到新值还取决于自己的快照。以[建库事务](../app/backend/src/zhiju/knowledge_base/service.py)为例，刷新后拿到新增 ID 供审计记录引用，成功退出 `session.begin()` 时提交，异常退出时回滚。即使拿到了 ID，后续步骤仍可能失败。

**追问一　为什么知识库和审计放同一个事务？**　若建库已经持久化而审计写失败，追查操作人时会缺少对应事件。放在同一关系数据库事务里，可以让两者共同成功或回滚。这个保证不自动覆盖文件系统和 Qdrant。

**追问二　expire_on_commit=False 有什么代价？**　提交后可以继续读取已加载属性，便于把结果转换为接口响应。如果其他事务稍后改了那条记录，本地对象可能仍保留旧值。关键决策要重新查询或刷新，不能把可读取的属性等同于最新授权。

**跟一遍真实事务。** 在 [create_knowledge_base](../app/backend/src/zhiju/knowledge_base/service.py) 的 `with Session(...), session.begin()` 这行下，从成功和失败方向各走一遍。

| 运行到哪一步 | 当前对象和数据库各发生什么 | 如果此处失败 |
|---|---|---|
| `Session(...), session.begin()` | 建立这次工作的会话与事务范围，首次执行 SQL 时取连接 | 连接错误上抛给接口层处理 |
| `require_admin` | 在事务内重新查询账号并持有共享行锁 | 已停用或已失去管理权则终止 |
| 构造 `KnowledgeBase`、`add` | 新对象待写入，`created_by` 来自已验证的操作人 | 尚未提交，不应返回“创建成功” |
| `flush` | 发出插入，取得新库 ID，仍处在事务中 | 重名等唯一冲突会进入异常路径，当前事务回滚 |
| `record_admin_action`，正常退出 | 记录动作，完成待写入操作并提交，关闭会话 | 若审计写入失败，先前插入也不能单独保留 |

注意建库这里没有先做同名查询，直接依赖唯一约束。对 `IntegrityError` 取数据库原始错误码，`23505` 表示唯一冲突，转换成业务冲突，由接口返回 409。其他完整性异常会继续抛出。用户创建等场景即使先查一次重名，也仍需约束兜底。

**如果面试官问 ACID。** 原子性是建库和审计共同提交或回滚。一致性需要数据库约束与正确业务逻辑一起维持，例如未删除的库不能重名。隔离性决定并发事务之间哪些改动可见、何时必须等待，不能从“用了事务”推出所有读写已经排好队。持久性依赖数据库保存已提交结果的能力，无法替代备份或覆盖独立存储。项目的 [create_database_engine](../app/backend/src/zhiju/db/session.py) 没有为所有业务强制设置串行化隔离级别。被问到某台实例的实际隔离级别，要看该实例和连接的生效配置。

### 21　先查名称是否重复，再插入，为什么还会出错？

**回答**　假设管理员甲和乙同时建一个叫“网关”的库。甲查到没有，乙也查到没有。二者都继续插入，如果数据库没有唯一约束，就可能出现两个同名库。项目用[部分唯一索引](../app/backend/src/zhiju/db/models.py) `uq_knowledge_bases_name_not_deleted` 约束 `status != 'deleted'` 的记录，业务层将数据库唯一冲突映射为 409。

**追问一　为什么不对名称直接加全表唯一？**　已经彻底删除的名称允许复用，归档、删除中和删除失败的记录还可能恢复或重试，仍应保留名称。索引条件直接表达了这个业务范围。

**追问二　项目还有哪里用到了类似设计？**　`uq_turns_running` 仅对状态为 `running` 的轮次按会话 ID 唯一，允许保存很多历史轮次，但同一会话最多有一个正在处理。数据库负责跨连接约束，进程内还会对账号并发提前拒绝。两个约束的主体不同。

**动手，把 ORM 编译成 SQL 看看。** 回到 [p_backend_lab.py](learning/practice/p_backend_lab.py)，找到 `compile_sql`。在 `print(ddl)` 和 `print(share.compile(dialect=dialect))` 行放断点，右键文件选 **Debug**。前面的 HTTP 示例会自动运行，停到 SQL 部分时关注 Variables。与 [test_models.py](../app/backend/tests/test_models.py) 的做法一致，先建一个延迟连接的引擎取出 PostgreSQL 方言，再释放引擎。这里不调用 `connect` 或 `execute`。

```python
wanted = {"uq_knowledge_bases_name_not_deleted", "uq_turns_running"}
for name in ("knowledge_bases", "conversation_turns"):
    table = Base.metadata.tables[name]
    for idx in table.indexes:
        if idx.name in wanted:
            ddl = CreateIndex(idx).compile(dialect=dialect)
            print(ddl)
query = select(User.id).where(User.is_active.is_(True))
share = query.with_for_update(read=True)
skip = query.with_for_update(skip_locked=True)
```

1. 第一次停下看 `name`、`idx.name` 和 `idx.unique`。元数据 `Base.metadata.tables` 保存程序已经声明的表，`table.indexes` 给出表上的索引集合。把 `str(ddl)` 放入 **Evaluate Expression**，读末尾的 `WHERE`，判断归档库是否仍占着名字。
2. 点 **Resume** 到第二个索引，改看 `conversation_id` 和 `running`。如果一段会话有一百条结束记录和一条进行中记录，只有后一条受这条部分唯一规则限制。
3. 第三次停下，分别求值 `str(share.compile(dialect=dialect))` 和 `str(skip.compile(dialect=dialect))`。原始 `query` 描述要查什么，两个派生语句表达不同锁定行为。移除两处断点，点击继续，在 Debug 的 Console 中核对实际 SQL。

前两条应看到 `UNIQUE INDEX`，分别限定 `status != 'deleted'`、`status = 'running'`。后两条能找到 `FOR SHARE` 和 `FOR UPDATE SKIP LOCKED`。这里为看语法故意把两种锁都示范在用户表的一条简化查询上。实际派发锁的是任务记录，权限复核也会按指定用户 ID 过滤。实验没有数据库连接，不能证明哪条语句真的等待过，或实际实例已安装这些索引。

### 22　共享锁、排他行锁与 SKIP LOCKED 分别解决什么问题？

**回答**　普通读取只需看到一份数据。需要依赖这个结果继续写入时，可能要求别人暂时不能修改或删除该行。[require_admin](../app/backend/src/zhiju/auth/service.py)使用 `with_for_update(read=True)` 在 PostgreSQL 上获取共享行锁，保护写事务中复查过的权限。修改同一文档发布状态时则使用更新锁，让竞争更新按顺序执行。

**追问一　待派发任务为何使用 skip_locked？**　[派发查询](../app/backend/src/zhiju/knowledge_base/documents.py)一次选择到期记录，跳过正被其他事务锁住的行。这样两个调度者能先处理不同记录，不必为了第一行堵住后续工作。跳过的记录需要靠后续扫描再次处理。这种行为适合可重复扫描的任务表，不适合要求完整准确的报表。

**追问二　两个管理员同时停用对方，如何防止一个管理员都不剩？**　只锁各自目标行可能让双方都观察到“还有另一人”。知据的 [`_managed_user`](../app/backend/src/zhiju/auth/service.py) 在事务里先取得用户表的 `SHARE ROW EXCLUSIVE` 锁，再复查操作人并加载被管理账号。`update_user` 判断本次变更是否会减少启用管理员，必要时在同一事务中统计剩余人数。代价是影响并发写入，适用于当前低频管理场景。

**拿甲乙两人走一遍。** 初始两人都是启用管理员。甲的事务先取得表锁，乙申请同类锁时等待。甲确认停用乙后仍有自己，保存并提交。乙随后取得表锁，重新查询操作人，此时乙已停用，权限检查失败。另一种情况是甲想停用自己，而此时已只剩甲一名管理员，剩余人数为 0，操作会因冲突被拒绝。前者靠串行化后的复查拦截，后者靠剩余人数判断拦截。

**如果发生死锁怎么办？** 先区分“乙单向等待甲完成”和“甲等乙、乙又等甲”。后者形成循环等待。排查应画出各事务已经拿到的锁与正在申请的锁，尽量统一获取顺序，把慢网络操作移出持锁区间。若决定重试，要从新的事务开始，重新校验权限和状态，尤其不能把已有副作用的外部调用盲目再做一遍。这是排障思路，项目没有在所有写事务外自动套重试。

### 23　怎样处理 N+1 查询？批量读取后顺序错了怎么办？

**回答**　一次查到 N 个候选 ID，再为每个 ID 单独查询正文，会形成 1+N 次访问。即便单条查询很快，累计网络往返、连接占用和权限检查也会放大耗时。[search_detailed](../app/backend/src/zhiju/knowledge_base/retrieval.py)使用一批候选 ID 以及允许的代次做过滤，联查片段、代次和上传信息，再构造 `by_id` 字典。

**追问一　SQL IN 列表里的顺序不能直接用吗？**　没有显式排序时不能依赖数据库返回顺序。知据按检索器原始名次遍历，再根据 ID 查字典。若某条在检索期间被撤销，则跳过该条。这个动作同时保留排名语义和来源边界。

**追问二　批量一定越大越好吗？**　批次太大也会增加参数数量、读取字段、序列化和内存成本。应先限制候选，尽量只读当前需要的列。验证性能可记录每个阶段的 SQL 数量、计划、行数、延迟及锁等待。没有测量时不要承诺具体倍数的提速。

**把顺序问题落到三个编号上。** 检索顺序是 C、A、B，查库时 A 对应的代次已经被替换。批量查询可能返回 B、C。按数据库顺序直接取第一条就把 B 提到了第一位。项目先做 `by_id = {B: B的行, C: C的行}`，再按 C、A、B 依次查，得到 C、跳过、B。原排名依然是 1 和 3。这里只消除了候选正文逐条取回的问题，整条检索流程还有授权、代次、配置及其他查询。面试中要问清“N+1”具体在计哪一段的访问次数。

### 24　多个进程同时扣减共享额度，怎样防止超卖？先查再扣有什么问题？

**回答**　把“还有足够额度”和“扣减”放进同一次受约束的数据库写入，校验申请量为正，检查实际更新的行数。余额方式要求旧余额至少等于申请量。累计用量方式要求旧用量加申请量不超过总量。多个进程共享这一份记录，进程内部的锁只能管本进程。还要另问重复提交算不算同一笔，第 39 题处理这个问题。

**项目例子。** [DeepUsage](../app/backend/src/zhiju/db/models.py)以账号和 UTC 日期组成主键，用 `reserved_tokens` 保存预留量。[DeepBudget.reserve](../app/backend/src/zhiju/chat/budget.py)先判断单次请求上限，再用 PostgreSQL 的 `INSERT ... ON CONFLICT DO UPDATE ... WHERE ... RETURNING` 处理首次写入或有条件累加。如果累加后会超出当天上限，就不会返回成功行。

**追问一　用一个算例说明，为什么不能先查再加？**　假设限额 100，已预留 80，两个请求各申请 15。两边都从旧值 80 做判断就会各自通过。条件更新要求实际更新时旧值最多是 85。第一个提交后变成 95，第二个便不再符合，避免两边一起超额。

**追问二　取消为什么不把额度全退？**　服务可能已接受并处理部分输入，客户端却没拿到完整回执。保守预留有助于约束风险，可能让实际使用低于已预留数字。预留量、供应商返回的实际 token 数、按单价估计的费用与最终账单是四个不同口径。深入检索还会取通用预算与专用预算中更严格的值。

**把这句长 SQL 按执行路径读。** `INSERT` 先尝试创建账号当天的额度记录，首笔写入前 Python 已检查本次申请不高于日限额。`ON CONFLICT` 表示这两个主键字段已有记录。`DO UPDATE` 使用数据库中的旧值累加。`WHERE` 只有旧值不超过“总额度减申请量”才允许更新。`RETURNING` 将成功写入的值返回给程序，冲突且条件不满足时没有返回行，代码据此抛出预算异常。普通与深入模式共享同一份日记录，深入模式还用更严格的申请上限。

**三个并发约束可以互换吗？** 单个 API 进程的 `ChatRuntime` 约束同时活跃的账号和请求。项目 `Settings` 默认总名额为 5，每个账号在本进程最多 1 项。数据库部分唯一索引约束同一持久会话只能有一条运行中轮次。每日预算则按账号和 UTC 日期约束总预留。部署多个进程时，两个不同会话可能绕过单进程账号上限，仍会竞争同一日预算。扩容前必须区分需要全局共享的上限和允许各进程独立承担的容量。

### 25　为什么有了 ORM 还需要 Alembic？发布失败能否直接降级数据库？

**回答**　ORM 模型描述程序期望的结构，Alembic 记录从旧结构迁移到新结构的具体步骤及先后关系。[迁移环境](../app/backend/migrations/env.py)在离线模式生成 PostgreSQL SQL，不连接数据库。在线执行则必须显式指定配置，防止误选开发或生产实例。当前基线 [迁移测试](../app/backend/tests/test_migrations.py)检查唯一顶端为 `0014`。

**追问一　能否直接采用自动生成的迁移？**　要逐项审阅。列重命名可能被误解为删列再建列，新加非空字段需要处理历史数据，大表改动可能长时间持锁。项目的 `include_object` 防止未被当前模型管理的已有表被自动当成应删除对象。

**追问二　索引回退和数据库降级有什么区别？**　[索引回退](../app/backend/src/zhiju/knowledge_base/index_lifecycle.py)在兼容的已发布历史代次间切换文档指针。数据库降级会改变表结构，可能丢失新增字段数据。应先确认失败发生在哪一层，核对备份、兼容性和恢复演练，不能因为文档新版不正确就对整个数据库做结构回退。

## 五　Celery、Redis 与故障恢复

### 26　接口返回后还有任务要做，何时用进程内后台任务，何时引入 Celery？

**回答**　短小、可以随 API 进程退出而丢失的操作，进程内后台任务比较简单。文档解析、OCR、索引构建需要较长时间，还要支持重试、调度和重启恢复。知据使用独立工作进程执行，API 负责申请和审批，PostgreSQL 保留可恢复的任务状态，Redis 传递任务消息。这样工作进程与 API 的资源和部署可以分开，代价是增加队列、调度与故障恢复逻辑。

**追问一　任务消息里放什么？**　[worker.py](../app/backend/src/zhiju/tasks/worker.py)只发送申请 ID 或索引代次 ID。工作者用 ID 重新查当前状态和权限，从共享存储取资料。消息不附带完整原文、数据库密码或模型密钥。序列化选用 JSON，并限定接受内容。

**追问二　如何查看进度？**　项目设置 `task_ignore_result=True`。接口读取数据库中的申请、代次、尝试次数、阶段和错误码。消息进队列和已经发布是两个不同的状态。若只能确定“正在处理”，就不应编造 73% 这样的进度数字。

### 27　Celery Beat、Redis、worker 和 PostgreSQL 怎样配合？Redis 重启后怎么办？

**回答**　先分清谁记住“要做的事”、谁负责提醒、谁真正执行。Beat 按时间发送任务消息，Redis 是消息代理，worker 执行被调度的函数。若 PostgreSQL 保存了业务待办，可以在队列恢复后扫描未完成项并补派。只把任务存进消息代理时，能否恢复要看代理持久化与投递保证。知据的 [create_celery](../app/backend/src/zhiju/tasks/worker.py) 配置 Beat 每 5 秒安排一次派发任务，每 10 秒安排一次清理任务。`dispatch_documents` 先接续已批准且解析好的申请，再按数据库记录派发待建索引和待解析的 ID。

**追问一　如果拿到待办 ID 后，给 Redis 发消息失败呢？**　[待派发记录](../app/backend/src/zhiju/knowledge_base/documents.py)在数据库里先将下一次派发时间推后 30 秒。消息若没发出去，记录仍是排队状态，服务恢复且后续扫描到期后可再次派发。已经开始执行的任务则需看租约是否失效。这个恢复过程依赖持久数据库记录和调度正常运行。

**追问二　每 5 秒调一次，就能保证 5 秒内开始解析吗？**　不能。还要看消息排队、Redis 可用性、工作者数量、数据库竞争和下一次允许派发的时刻。排障时应分别记录进入队列、领取任务及完成处理的时间。

### 28　消息为什么会重复投递？延迟确认、预取和可见性超时能保证只执行一次吗？

**回答**　如果先确认再执行业务，确认后进程崩溃，队列可能不再补送。如果做完再确认，做完到确认之间崩溃，同一消息可能重来。两种顺序都留了故障窗口。消费者需要按稳定的业务编号识别重复，在提交结果时同时检查当前状态和执行权。预取只影响提前拿到多少条工作。

**再看配置。** `task_acks_late=True` 推迟确认消息，`task_reject_on_worker_lost=True` 为工作者异常丢失后的重新入队提供恢复机会。`worker_prefetch_multiplier=1` 限制预取数量，避免某个工作者提前占住过多长任务。项目 Redis 代理的 `broker_transport_options` 指定 `visibility_timeout=180`，表示配置意图。可见性窗口结束后尚未确认的消息有机会重投。实际时间还受代理客户端、共享该代理的其他应用和恢复扫描影响，见 [Celery 的 Redis 传输与可见性说明](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html)。

**追问一　索引任务最长远超 180 秒，会发生什么？**　消息可能再次出现，即使旧工作者仍然活着。项目不会把“又收到一次 ID”直接理解为“应再次执行全部工作”。[process_index](../app/backend/src/zhiju/knowledge_base/indexing.py)只领取 `queued` 状态，进入 `building` 后使用租约和续期保护，重复消息检查状态后退出。

**追问二　能承诺外部模型只收费一次吗？**　不能。上游已执行而客户端丢失响应、租约过期后重试等情况仍可能产生额外调用。确定性的片段 ID、状态条件和发布前令牌检查能避免重复发布或错误覆盖，不能等同于外部服务端对每次请求去重。

**先分清三个计时器。** 消息在 Redis 可见性窗口内没有被确认，可能再投递。数据库租约表示谁在什么时间以前有权继续做这次任务。Celery 工作时间上限约束一次任务最多可占用工作进程多久。三个时钟可能重叠，不能互相代替。

| 从哪里读 | 默认值或本项目设置 | 对应动作 |
|---|---|---|
| [消息代理](../app/backend/src/zhiju/tasks/worker.py) 的 `visibility_timeout` | 180 秒 | 消息有机会再次被工作者收到，并不直接授权发布 |
| [配置](../app/backend/src/zhiju/settings.py) 的 `index_lease_seconds` | 默认 180 秒，可改 | 每次成功续期都从当前时刻重新计算截止时间 |
| 索引任务的 `soft_time_limit`、`time_limit` | 3,300、3,360 秒 | 前者提供任务中断处理机会，后者是工作执行的硬限制 |

假设任务在第 0 秒领取，第 120 秒成功续期，租约延至第 300 秒。即便第 190 秒再次收到同一消息，数据库仍记录 `building`，重复领取不成立。若第 120 秒之后再无心跳且进程已崩溃，到第 300 秒以后，调度扫描才有机会重新排队。扫描需要实际运行，还要考虑数据库锁和总尝试次数，无法保证整点恢复。

### 29　同一份数据要写数据库和搜索引擎，只写成功一边就崩溃，用户会读到什么？

**回答**　先明确哪个存储决定对外可见的版本。若允许短时间看到旧内容，但不允许看到半成品，我会在独立版本中写新索引，校验完整后再提交发布指针。读取只接受当前版本，外部查询返回后再核对。失败时旧版继续提供服务，首次发布失败则暂时无可读版本。后台按版本补写或清理，避免把其他任务的结果删掉。

**项目例子。** [process_index](../app/backend/src/zhiju/knowledge_base/indexing.py)先认领任务，再按批嵌入并用确定性 ID 写 Qdrant。每批之间重新检查租约和管理员权限。向量数、关键词索引可查询性与对应数量通过后，才在关系库事务中写原文、停用旧发布代次、切换指针和更新任务状态。若数据库所指的外部索引本身丢失，应报不可用并从权威原文重建，不能把空结果解释成业务上确实不存在。

**追问一　任务恢复后旧工作者又活了怎么办？**　租约过期的任务可被调度器重新排队。当前实现对中断尝试达到 3 次的记录标记 `worker_interrupted`，这里是总尝试次数达到上限。重新领取会得到新的令牌。迟到的旧工作者即使返回了外部结果，也无法通过状态、令牌与过期时间复核。

**追问二　管理员此时请求回退，会覆盖其他人的新发布吗？**　[rollback_generation](../app/backend/src/zhiju/knowledge_base/index_lifecycle.py)要求提供预期当前代次，在外部索引检查前后都加锁复核。当前代次发生变化、正在构建、旧资料不完整或配置不兼容会阻止切换。对已成功回退且仍处于当前发布状态的相同目标可直接返回。

**面试官把故障挪一步会怎样？** 假设旧代次 G1 正在服务，G2 一共 23 段，按每批最多 10 段分成 10、10、3。沿 [process_index](../app/backend/src/zhiju/knowledge_base/indexing.py) 中 `uuid5`、`_heartbeat`、`store.upsert`、`stage = "publishing"` 依次找位置。

| 故障位置 | 还能查到什么 | 为什么以及如何恢复 |
|---|---|---|
| G2 前两批写完，进程消失 | 仍查 G1 | G2 可能已有 20 个点，但发布指针未动。尝试未耗尽时，租约过期后可再领取 |
| G2 全部 23 个点已写，尚未提交关系库 | 仍查 G1 | `uuid5(代次, 序号)` 为同一代次同一序号生成相同 ID，重做同一批可覆盖该点。数量检查与数据库事务仍须完成 |
| 事务成功提交，消息确认丢失 | 正常情况下查 G2 | 新旧指针状态随事务持久化。重复消息到达时 G2 已离开 `queued`，不会再次按新任务领取 |
| 嵌入调用抛出已处理异常，程序有机会写失败状态 | 仍查 G1 | 已记录的 `failed` 与进程失联留下的 `building` 不同。排查错误码后走重试或重建入口，不能假设再等 180 秒自动恢复 |

把重复处理后业务结果仍一致称为幂等。这里的保障落在相同代次和片段序号、任务状态、租约令牌与发布检查上。它没有让 PostgreSQL 和 Qdrant 共享一笔事务，异常时仍可能需要清理孤立索引。

### 30　下游存储故障，怎样让无关任务照常执行？删除请求应何时生效？

**回答**　按依赖拆任务。需要故障存储的步骤限时退出，保留可重试记录。无关步骤继续执行，必要时分开工作进程和并发额度。删除先撤销访问资格，再异步清理各处副本，向用户区分“已不可访问”和“已清理完成”。若下游长期不可用，还要限制积压量、告警并核对恢复后的欠账。

**项目例子。** 原件解析可能只用本地文件和解析库。若循环派发任务时同步等待每份旧向量清理，Qdrant 出故障会连带阻塞新申请。知据把清理单独调度，[cleanup_index_task](../app/backend/src/zhiju/tasks/worker.py)尝试取得一个 PostgreSQL 咨询锁，竞争失败就直接退出。每次最多清理一个代次，设置独立超时。这样能缩小故障影响范围，但任务仍可能竞争同一组工作者，不能宣称完全隔离。

**追问一　删除请求返回后，磁盘文件一定没了吗？**　[hide_documents](../app/backend/src/zhiju/knowledge_base/index_cleanup.py)先把文档标为删除中并清空公开指针，撤销发布资格。后台再清向量、片段和不再被引用的原件。失败保留 `delete_failed` 及错误原因，后续可以重试。保留清理记录有助于追查迟到写入，不能把“不能再读”当作“所有副本已经物理清除”。

**追问二　怎样验证清理故障没有把派发路径绑住？**　[调度测试](../app/backend/tests/test_worker_dispatch.py)为清理函数设置故障，将一条上传申请交给派发函数，检查发送动作只携带正确 ID，并检查独立周期清理配置。这个测试验证代码调用关系，真实队列积压、存储故障和恢复时间还要在独立环境中验证。

## 六　遇到故障，怎样拿证据排除错误判断

以下是面试练习。先在 PyCharm 对照已有源码、测试和部署定义，再做纸上推演。SQL 和 Redis 部分只解释怎样读，示例没有连接实例、写入数据或测过延迟。下列“如果”都表示假设。

### 31　直连时逐字输出，部署后等到最后才弹出一整段，怎么查？

**回答**　先把“第一条事件很晚才生成”和“早就生成，却被后面的某层攒住了”分开。假设上游第 1 秒就发出 `start`，第 4 秒发出 `delta`，第 8 秒发出 `done`。如果代理入口到第 8 秒才一起交出三条，优先查响应缓冲。如果两边都到第 8 秒才出现第一条正文，先查检索、上游等待和任务排队。`start` 是开始信号，`delta` 才有正文，两个时刻应分开记。

**追问一　你怎样确定请求真的到了 FastAPI？**　用 [Compose 定义](../app/compose.yaml) 和 [Nginx 配置](../app/deploy/nginx.conf) 在纸上连线。入口收到 `POST /api/chat/stream`，普通 `/api/` 规则配合以斜杠结尾的 `proxy_pass` 去掉前缀，交到 `api:8000` 的 [POST /chat/stream](../app/backend/src/zhiju/api/routes/chat.py)。这里的 API 没直接向宿主机发布端口。不要把本机开发直连的地址套到这份部署上。拿返回头的 `X-Request-ID` 对照 [RequestTrace](../app/backend/src/zhiju/core/request_trace.py) 记录的路由和状态。该日志的 `total_ms` 记录整体耗时，单独看它无法证明第一段什么时候到达。没有编号还要排除中间层删头和请求未收到响应。

**追问二　是不是把 330 秒改大就行？**　路由声明 `text/event-stream` 和 `X-Accel-Buffering: no`，仓库的代理也设了 `proxy_buffering off`。先核对生效配置、额外代理和调用方是否持续读取。`proxy_request_buffering` 控制的是请求体方向。`proxy_read_timeout 330s` 限制代理连续两次从上游读取之间的等待，和问答的业务截止时间分开。若已经拿到 200 后半途断流，回到第 15 题查终止事件。参见 [Nginx 代理模块的缓冲、超时和路径替换规则](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)。

**追问三　现场没有模型配额，能验证到哪一步？**　在 [test_chat_http.py](../app/backend/tests/test_chat_http.py) 找 `test_real_http_disconnect_closes_generation`。找到测试替身连续交出 `start` 和 `delta` 后等待的代码，再看客户端读到“公开部分回答”就断开，以及 `stopped.wait(3)` 和 `active_count` 断言。要实跑，先清掉断点，从函数旁选 Run。这能检验本机回环 HTTP 的逐段读取与取消。若要验证代理，下一步是在隔离部署中用同一份可控输出分别采集代理前后的首事件、首正文和结束时间。现有测试没有经过 Nginx。

### 32　把 FastAPI 服务从一个进程扩为四个，为什么可能反而更慢？

**回答**　[得物工程开发一面复盘](https://www.nowcoder.com/feed/main/detail/3dffc2f2aac24dab8a1e7614b6360cc5)记录了从 FastAPI 接口追到部署、进程、线程和协程的问法。拿知据推演，进程各有一份运行状态。线程可共享本进程的对象，协程在等待期间让出执行机会。开四个服务进程会有四份独立的资源管理状态，数据库、模型服务与机器内存却仍然有限。先查瓶颈和共享资源剩余量。详见 [FastAPI 进程与内存](https://fastapi.tiangolo.com/deployment/concepts/)。

**追问一　项目现在就有四个进程吗？**　四个是算例。[容器入口](../app/deploy/api.Dockerfile)传 `--no-reload`，[启动函数](../app/backend/src/zhiju/__main__.py)调用 Uvicorn 并启用应用工厂，没有写死四个进程，也没有声明接收 `--workers` 参数。直接把此参数贴到 `python -m zhiju` 后面会被本项目参数解析器拒绝。Uvicorn 自己的 [workers 与 reload 选项](https://uvicorn.dev/settings/)不能同时启用。Celery 的 `--concurrency=2` 属于后台资料处理。

**追问二　给个数字，怎样估算数据库压力？**　[数据库引擎](../app/backend/src/zhiju/db/session.py)设置了等池时限，未显式传 `pool_size` 和 `max_overflow`。按 [SQLAlchemy 2.1 同步 QueuePool 的默认值](https://docs.sqlalchemy.org/en/21/core/pooling.html)，每个池可保留 5 条常规连接，峰值临时再借 10 条。若每个 API 进程一个这样的池，四进程理论同时借出上限为 `4 × (5 + 10) = 60` 条。连接按需创建，不能据此说启动立刻连 60 条。还要为工作进程、迁移和管理连接留空间。若池里没空位，更多线程可能都堵在借连接上。

**追问三　每账号一轮的限制还有效吗？**　打开 [test_chat_stream.py](../app/backend/tests/test_chat_stream.py)，在 `test_configured_five_global_slots_keep_per_account_limit` 的 `assert runtime.active_count == 5` 设断点再 Debug。展开 `runtime._jobs`，移除该断点，在 `with pytest.raises(RateLimitError, match=reason):` 内的 `runtime.start(actor, pending)` 再设断点。按 F9 两次，分别观察 `actor in runtime._jobs` 和 `reason`。第一次账号已占用，第二次新账号遇到总容量已满。撤掉断点，F9 到测试通过。测试只构造一个 [ChatRuntime](../app/backend/src/zhiju/chat/runtime.py)。它的构造参数默认 4，实际 [应用工厂](../app/backend/src/zhiju/main.py)传入 [Settings](../app/backend/src/zhiju/settings.py) 的配置，默认 5。四个同配置进程名额相加为 20，同账号访问不同进程时不会共享这个字典。要保证跨进程的单账号约束，还需设计共享占用记录和过期回收。现有会话唯一索引和日预算各自保护不同对象，见第 21、24 题。

### 33　接口查得慢，怎样用 EXPLAIN 找出真正费时的步骤？

**回答**　[笙韶的后端面试复盘](https://www.nowcoder.com/discuss/464419182218616832)记录了从慢查询追问到执行计划和组合索引的过程。先确定时间花在借连接、等锁、执行 SQL，还是后面组装结果。只有定位到数据库语句后，才进入计划分析。面经中出现的 MySQL `type` 字段不能照搬到 PostgreSQL。这里读的是扫描、过滤、排序等节点组成的树。

**追问一　拿你项目里的 SQL 举例。**　从 [会话路由](../app/backend/src/zhiju/api/routes/conversations.py) 跳到 [list_conversations](../app/backend/src/zhiju/chat/private_store.py)。用户编号来自认证结果。为读清主干，下面省略登录和账号复核，保留 ORM 会读取的五列。示例 UUID 为虚构值。先在纸上圈出账号、排序和页长。

```sql
EXPLAIN
SELECT id, owner_id, title, scope, updated_at
FROM conversations
WHERE owner_id = '00000000-0000-4000-8000-000000000001'::uuid
ORDER BY updated_at DESC, id ASC
LIMIT 20 OFFSET 0;
```

从下往上读。`Seq Scan` 顺序读表，`Index Scan` 借索引找记录，`Sort` 排序，`Limit` 只需要前若干项。执行器可能提前停止，也可能先对大量行排序。`cost` 是优化器的成本单位，`rows` 是估算输出行数。小表直接读完再排可能更便宜。不要只凭出现顺序扫描就要求加索引。

**追问二　怎样验证估计准不准？**　普通 `EXPLAIN` 只展示估算。若有隔离的代表性测试库，才考虑对上面的只读查询把首行替换为 `EXPLAIN (ANALYZE, BUFFERS)`，这会真的执行查询。对比实际行数、循环次数、过滤丢弃行数、排序方法和缓冲页命中或读取。假设某个节点估计每次 2 行，实际平均 80 行，`loops=10`，则总输出约 800 行，每次低估 40 倍。先核实统计信息、账号数据偏斜和参数。不能直接累加父子节点时间，父节点已计入子步骤的工作。见 [PostgreSQL 18 计划示例](https://www.postgresql.org/docs/18/using-explain.html)与 [ANALYZE 的执行副作用](https://www.postgresql.org/docs/18/sql-explain.html)。

**追问三　优化后怎样证明有用？**　固定测试数据、页长、账号规模和并发，分别测首页与深页，重复取样。对照计划扫描行数、读页数、数据库耗时和接口耗时。假如 SQL 已降至毫秒级但请求仍慢，回到连接池、鉴权和序列化逐段查。第 21 题的离线编译只能展示生成语句，不会产生数据库执行计划。

### 34　有了联合索引，为何列表还排序？翻到深页为什么会重复？

**回答**　[Conversation 模型](../app/backend/src/zhiju/db/models.py)有 `ix_conversations_owner_updated(owner_id, updated_at)`。把索引想成先按账号分组，组内按更新时间排列的目录。账号固定后，B 树可反向扫描获得时间倒序。[实际查询](../app/backend/src/zhiju/chat/private_store.py)还要求同一时间按 `id` 升序排列。索引没列出 `id`，不能保证同一时间内的顺序，计划可能出现增量排序或完整排序。

**追问一　把索引改成三个字段就一定行吗？**　如果性能数据支持，可比较候选 `(owner_id, updated_at DESC, id ASC)`。三个字段全按升序建，反向扫描会把时间和编号一起反转，不符合这里的混合方向。新增索引要多写、多占空间，对话更新还要维护排序键。若只按时间筛选，缺少前导账号会影响效率。PostgreSQL 18 在合适的数据分布下可能选择跳跃扫描，不能背成“必定不走索引”。见 [多列索引](https://www.postgresql.org/docs/18/indexes-multicolumn.html)与[排序方向](https://www.postgresql.org/docs/18/indexes-ordering.html)。

**追问二　只读索引能省去全部表访问吗？**　现有索引缺少查询需要的标题、范围等列。即使把列都加进去，PostgreSQL 还要判断当前事务能否看见该版本。页面没有可见性标记时仍要访问表。检查计划的 `Heap Fetches`，同时衡量把大字段塞入索引的代价。见 [Index-Only Scan 的可见性条件](https://www.postgresql.org/docs/18/indexes-index-only-scans.html)。

**追问三　手推两页结果。**　按新到旧为 A、B、C、D，第一页取 A、B。新会话 X 插到头部，第二页 `OFFSET 2` 跳过 X、A，结果 B、C，B 重复。跳过的行也需要计算，见 [LIMIT 与 OFFSET](https://www.postgresql.org/docs/18/queries-limit.html)。现有接口使用偏移分页。若设计下一页游标，可保存上一页末项的时间 `t` 和编号 `b`，继续限定本人账号，并增加 `(updated_at < :t OR (updated_at = :t AND id > :b))`。时间越小越靠后，同一时间编号越大越靠后。若 C 被更新后排到第一页，游标仍可能漏掉它。严格快照和实时会话列表是两个不同需求。

### 35　同一笔事务查两次，怎么会得到不同结果？为什么数据库没提示死锁？

**回答**　多版本并发控制（MVCC）允许数据库保留行的不同版本，查询按自己的可见性规则读取。假设按 PostgreSQL 默认的“读已提交”运行。甲在一个事务中查询开放库列表。乙随后将其中一库归档并提交。甲在原事务里再次执行普通查询，此时可能少一行。两次查询开始时看到的已提交数据不同，乙并没有把未提交改动泄露给甲。这个过程也不需要双方互相等待。

**追问一　改为可重复读能解决撤权吗？**　可重复读通常沿用本事务第一次非事务控制语句取得的快照。查看长期稳定报表时有用，但可能继续读到较早状态。[连接设置](../app/backend/src/zhiju/db/session.py)没有强制指定应用事务的隔离级别，实际取决于连接生效设置。要确认可在目标测试事务内查看 `SHOW transaction_isolation`。写操作要看 [require_admin](../app/backend/src/zhiju/auth/service.py) 的事务内复查与共享行锁。长问答另有 [monitor 和 check_access](../app/backend/src/zhiju/chat/service.py)，在生成期间检查访问权，不把一次授权当作仍然有效的证明。见 [PostgreSQL 18 事务隔离](https://www.postgresql.org/docs/18/transaction-iso.html)。

**追问二　谁在等谁，怎么确认？**　在纸上画甲等乙的一根箭头是单向等待，乙又必须等甲释放资源才形成环。若有获准观察的隔离数据库，可用下面的诊断查询看等待锁的进程编号和阻塞者。它不返回用户 SQL 文本。

```sql
SELECT pid, wait_event, pg_blocking_pids(pid) AS blockers
FROM pg_stat_activity
WHERE datname = current_database()
  AND wait_event_type = 'Lock';
```

假设 101 的 `blockers` 是 `{202}`，只说明采样时 101 被 202 阻挡。再核对 202 是否还在事务中、何时开始、还在等谁。空结果不能排除已解除的阻塞，也看不到应用层等连接池的请求。参见 [pg_stat_activity 等待事件](https://www.postgresql.org/docs/18/monitoring-stats.html)和 [pg_blocking_pids](https://www.postgresql.org/docs/18/functions-info.html)。

**追问三　捕获异常再跑最后一条 SQL 行吗？**　`40P01` 表示检出死锁，`40001` 表示序列化失败。应先回滚，评估能否有界重试整个事务，连同生成修改内容之前的读取、权限和前提检查一起重做。`23505` 唯一冲突需要看业务含义，这里同名建库按 409 反馈。若事务外已经调用模型，重新跑整条业务还可能重复计费。见 [SQLSTATE 错误码](https://www.postgresql.org/docs/18/errcodes-appendix.html)和[事务重试边界](https://www.postgresql.org/docs/18/mvcc-serialization-failure-handling.html)。只读 [test_daily_budget_atomic_and_spent_after_cancel](../app/backend/tests/test_deep_budget_postgres.py) 的算例，日限额 9，三个请求各抢 5，只有一个能预留成功，之后再用 4 正好达到 9。这里验证的是条件写入，不能当成做过死锁演练。

### 36　Redis 已经返回成功，断电后还可能丢任务吗？RDB 与 AOF 怎样选择？

**回答**　[金山面经](https://www.nowcoder.com/feed/main/detail/e27e63895811477a847bfbd6ed7ca744)记录了从缓存问题追到持久化和能否把 Redis 当主存储。要把“处理了命令”“落入可恢复的存储”“任务已发布”分开。RDB 在某个时刻留下数据快照，故障恢复到这份快照时，后续写入可能不在里面。AOF 记录恢复数据所需的写操作，仍要问操作系统何时把更新同步到持久介质。每次写入后同步成本较高，每秒同步则保留风险窗口。见 [Redis 持久化与刷盘策略](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/)。

**追问一　知据到底配了哪一种？**　打开 [redis-entrypoint.sh](../app/deploy/redis-entrypoint.sh)，看 `appendonly yes`、`appendfsync everysec` 和 `save ""`。这份部署定义启用 AOF，每秒同步，关闭自动定时 RDB 快照。[Compose](../app/compose.yaml) 将 Redis 的 `/data` 绑定到宿主数据目录。假设刚刷盘，随后收到一条派发消息，还没等下一次同步主机就掉电，近期约一秒的写入可能丢失。不能把一秒当成所有磁盘故障下的保证。挂载目录也不能防止底层介质损坏或误删。

**追问二　消息没了，为什么申请还在？**　API 保存申请，数据库保留业务状态。[dispatch_documents](../app/backend/src/zhiju/tasks/worker.py) 后续按数据库记录发 ID。假设 [pending_dispatches](../app/backend/src/zhiju/knowledge_base/documents.py) 在 12:00:00 选中排队记录并提交，把下次派发推至 12:00:30。这次消息丢失且没有人领取，工作恢复后，下一轮到期扫描仍能找到它。若数据库已记为 `processing`，要看租约和尝试次数。若已经变成 `failed`，恢复代理本身不会自动把它改回排队。

**追问三　看上去恢复了，怎么证明没有发布两次？**　沿同一申请 ID 查解析状态，再沿代次 ID 对照 [pending_indexes 和 process_index](../app/backend/src/zhiju/knowledge_base/indexing.py) 的状态、令牌和当前发布指针。对照 [丢失租约的测试](../app/backend/tests/test_indexing_postgres.py) 中 `test_lost_lease_never_publishes` 的最后断言。该测试在写完向量后替换租约令牌，预期搜索仍为空，记录保留新令牌，状态仍是 `building`。数据库状态机约束发布，外部嵌入调用仍可能重复。若丢失的是 PostgreSQL 或原件，Redis 的 AOF 无法重建这些资料，需按[第 13 章](learning/13.md)分存储恢复并核对一致性。

### 37　Redis 能 PING，为什么任务还在积压？内存满了能不能开 LRU？

**回答**　`PING` 只能说明当时能收到回应。知据 [check_redis](../app/backend/src/zhiju/core/readiness.py) 做认证和 `PING`，不会真的发任务。[Redis 配置](../app/deploy/redis-entrypoint.sh) 是 `maxmemory 256mb` 和 `maxmemory-policy noeviction`。到达内存限制后，增加内存的写操作可能被拒绝，而普通读取或 `PING` 仍能成功。LRU 是优先淘汰最近很少使用的键。把消息代理改成允许淘汰所有键，可能丢掉队列相关数据。见 [Redis 内存淘汰策略](https://redis.io/docs/latest/develop/reference/eviction/)。

**追问一　拿到一张绿色健康页，下一步要什么证据？**　先核对检查范围。`/health` 只看应用响应，`/health/database` 执行一次数据库查询。管理员的 [/operations/readiness](../app/backend/src/zhiju/api/routes/operations.py) 调用依赖探测，还要读响应体的 `status` 和各项结果，模型明确标成 `not_probed`。即使三项都好，也没证明 Beat 还在发任务或 worker 有空处理。PyCharm 里在 [test_readiness_distinguishes_dependency_failure](../app/backend/tests/test_readiness.py) 的 `assert result["status"] == "degraded"` 先下断点再 Debug，核对 `result["redis"]` 为 `"unavailable"`，`result["models"]` 为 `"not_probed"`。撤掉断点，F9 到测试通过。用例替换了探测函数，演示的是故障分类。

**追问二　从哪些数字区分写入被拒与消费太慢？**　下面是对已有监控或隔离环境只读结果的判读方法。看连续两次采样的增量，累计计数包含旧事件。字段见 [Redis INFO](https://redis.io/docs/latest/commands/info/)。

| 看哪里 | 可能的观察 | 接下来检查什么 |
|---|---|---|
| `INFO memory` 与 `INFO commandstats` | `used_memory` 接近 `maxmemory`，相关写命令的 `rejected_calls` 增长 | 结合代理客户端的内存不足错误确认原因，拒绝计数本身不说明唯一原因 |
| `INFO persistence` | `aof_last_write_status` 报错 | 核查所在卷的空间、写入权限及持久化错误，区分磁盘写失败与内存压力 |
| 申请时间及 worker 处理状态 | 最早排队时长增长，执行中的任务长期占满工作进程 | 比较到达速率、完成速率、上游耗时和租约续期，再评估扩容 |
| `next_dispatch_at`、`attempts` | 下次派发时间反复后移，尝试次数不变 | 扫描可能正常，但发消息到实际领取之间出了问题。核对发件错误、队列名和消费者是否在线 |

**追问三　假设每分钟进 12 个，出 8 个，十分钟后怎样？**　起初没有积压且速率不变，每分钟多 4 个，十分钟多 40 个。增加内存只能推迟上限。先保护入口、恢复写入和消费能力，再确认最早逾期记录开始消退。[任务入口](../app/backend/src/zhiju/tasks/worker.py)的默认队列为 `zhiju-ingestion-v1`，Beat、派发和清理同样需要代理。不能用单一队列长度替代数据库待办总数，更不应清空队列来消除告警。

### 38　高成本查询是否该缓存？怎样处理穿透、击穿、雪崩和撤权？

**回答**　先测相同输入、相同访问范围、相同版本的重复率，再问旧数据允许保留多久。假设一次计算 200 毫秒，每次读缓存多花 5 毫秒，命中率 1%，其他开销先忽略。平均时间变成 `5 + 0.99 × 200 = 203 毫秒`，缓存反而拖慢请求。命中率到 50% 时变为 105 毫秒。还需加上回填、失效、鉴权的成本，核对慢请求和后端负载。若最终结果难以安全复用，可以只缓存稳定的中间数据。

**项目例子。** [金山面经](https://www.nowcoder.com/feed/main/detail/e27e63895811477a847bfbd6ed7ca744)提及三类缓存故障，[后端社招复盘](https://www.nowcoder.com/discuss/353159155022241792?sourceSSR=dynamic)追问了旁路缓存的一致性。知据用 Redis 传递后台消息，登录会话查 [PostgreSQL](../app/backend/src/zhiju/auth/service.py)。[系统提示词](../app/backend/src/zhiju/chat/context.py)与[分词器](../app/backend/src/zhiju/file_rag/token_budget.py)有进程内 `lru_cache`，并没有把问答正文放进共享 Redis。后面全部是假设设计。

**追问一　先讲一个最小读写流程。**　旁路缓存由应用决定什么时候查权威数据。读时先检查身份和范围，查缓存，缺失时回源，再设置带过期时间的值。写时先完成数据库事务，再让旧缓存失效。过期时间简称 TTL，定义多久后该条缓存不能继续命中。参见 [Redis Cache-Aside](https://redis.io/docs/latest/develop/use-cases/cache-aside/)。

| 情景 | 先看什么 | 可选做法及代价 |
|---|---|---|
| 穿透。许多请求问根本不存在的 ID | 是否大量不同的无效 ID 连续回源 | 先限流、校验格式。对确实不存在的数据短暂缓存空值，刚创建时要失效。不能把甲无权读取转成所有人的“空值” |
| 击穿。某个热点键刚过期 | 同一键的回源数突然上升 | 合并相同范围的并发加载，只让一次计算回源，其他请求限时等待。单进程合并管不到其他实例 |
| 雪崩。许多键一起过期或缓存服务失效 | 整体命中率下降，数据库或模型请求大涨 | 给批量写入的 TTL 加随机差，限制回源并发，超载时返回可识别的忙碌结果。随机过期无法解决整台服务不可用 |

**追问二　写库后删缓存就永远一致了吗？**　甲未命中，已读到旧代次 G1，回填前暂停。乙提交 G2 后删除旧缓存。甲恢复，又写回 G1。短 TTL 只限制过期时间，无法避免这次回填。可让键包含服务端核实的代次，后续请求只看 G2。若删除动作本身失败，仍要有持久重试或版本校验。不能依赖缓存是否存在判断当前权限。

**追问三　同一个问题为什么连账号加进去也不够？**　同一账号问“它可以重试吗”，上一句可能谈的是 401 或 503。知识库、会话上下文、版本、筛选配置、模型与提示词都会影响结果。即使内容相同，命中后还要核验当前授权和证据可见性。读 [search_detailed](../app/backend/src/zhiju/knowledge_base/retrieval.py) 取回候选后重查 `_visible_documents` 的部分，再读 [stream_answer](../app/backend/src/zhiju/chat/service.py) 的访问检查。优先对稳定且不含用户内容的对象做复用。真的考虑缓存答案前，先测重复率、节省的时间、撤权成本和隐私风险，并与消息代理隔离容量。

## 七　系统设计与优化，换一个业务还会做吗

下面八题都是白板设计。题设里的数字是为推理构造的，方便现场手算。每次抽一题，先确认需求，再画出请求经过的组件，用一处失败检查设计。最后把“打算怎么做”和“在自己项目里验证过什么”分开陈述。只听到题目时不妨先停十秒，想想哪一个条件变了，你就会换方案。

### 39　批量翻译耗时十分钟，创建请求超时重发三次，如何保证只建一个任务？

**口述答案**　我会拆成创建任务和查询结果两个接口。客户端为一次翻译意图生成一个幂等键，网络重试沿用这个键。服务端验证身份和输入后，在同一个数据库事务里登记幂等键、创建任务、记下待发送的事件。提交后就返回任务编号，让客户端拿着它查进度。重试时核对调用人和参数，返回同一个任务的当前状态。

**现场画四次提交。** 初次和三次重试分别到了四个进程。数据库对“租户、调用账号、操作名、幂等键”做唯一约束。第一个事务抢到记录，写入 T7 并提交。其余事务遇到同键冲突，读取已提交记录，核对原文件版本、目标语言等参数。相同就返回 T7，若把法语换成德语却仍用原键，应报参数冲突。首个事务若已回滚，下一次可重新创建。拿不到明确结果时保留原键重查，不能靠本进程的字典判断成功。

**追问　直接对文件内容去重不行吗？**　同一文件可以按两份术语表各翻译一次。内容相同无法证明用户只想创建一笔任务。反过来，相同的请求键也要设保留期，至少覆盖约定的重试时间。过了保留期再到达的迟到请求，需要另定规则。读 [AWS 的幂等请求设计](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)时，留意“同一个标识，不同意图”的例子。

**再追问　数据库提交后，队列不可用怎么办？**　刚才同事务留下的待发事件就是事务发件箱。独立进程扫描并重发。假设已发出消息，来不及标记成功就崩溃，仍会重复发。消费端按任务编号有条件地领取，写结果前核对领取资格。若外部翻译服务能按业务编号查进度或去重，就复用该编号。否则远端已扣费而本地未收到回执时仍有重复收费风险，先对账再决定是否重试。[事务发件箱的故障窗口](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html)也解释了为什么仍需消费端去重。

**怎样验证。** 用四个并发请求撞同一键，分别模拟提交前回滚、提交后丢响应、消息投出后丢确认。核对任务表只有一个成功创建的编号，翻译结果只发布一次。另记实际外部调用次数，别拿任务行数替它作证。知据的第 27 题提供了按业务状态补派的例子，通用创建接口的幂等键和专用发件箱是本题设计。

### 40　模型服务每分钟最多接 120 次请求，同时只能跑 8 个，四个 API 进程怎样共享？

**现场题面**　模拟稳定流量，每秒进来 2 个请求，每个只调一次模型，平均占用 5 秒，无重试。请估算理论吞吐量和每分钟积压量。若每个请求要先规划再生成，哪几个假设会变化？

**口述答案**　我先问清每分钟是固定自然分钟还是任意连续 60 秒，再确认两个上限在哪个账号下共享。速率管一段时间能启动多少次，并发管此刻有多少次没结束。即使速率没有超标，慢请求也会占满并发。四个进程若各放 8 个，合起来可能放到 32 个。需要由共同的入口调度，或在共享存储里原子地检查并占用名额。

**算给面试官看。** 假设每次调用平均占用 5 秒，一条用户请求只调用一次，无重试。平均每秒来 2 次，持续下去需要约 `2 × 5 = 10` 个并发位置。只有 8 个时，即使完全没有切换开销，每分钟也只能处理约 `8 × 60 ÷ 5 = 96` 次。持续按 120 次进入，每分钟大约多积 24 次。若一次回答调用规划和生成各一次，限额要按上游调用逐次计算。平均值也没有替突发和慢请求预留空间。

**追问　每秒补两个令牌就够吗？**　有容量的令牌桶允许积累后突发。若上游严格要求任意 60 秒内不超过 120 次，桶里预存的额度会影响边界。这个规模可以维护最近 60 秒的启动记录。按统一时钟移走窗口外记录，再检查剩余次数和在途数，满足两者才登记此次启动。判断与登记要一次完成。请求结束归还并发位，已发生的那次启动仍留在窗口统计里。

**题设变化　甲公司在批处理，乙公司的交互请求全在排队。**　把两种任务分队列，给交互任务保留部分容量，还可按租户轮流取任务。只允许有限等待，预计赶不上截止时间时尽早告知忙碌。进程失联时共享名额要能恢复，可以用带持有者标识和续期的租约。上游任务可能还在运行，若硬上限绝不能超，需向上游确认完成或等待明确的最长执行期限。共享计数服务不可用时，不能让四个进程都按满额放行。

**验证边界。** 在测试时钟上把 120 次启动放在跨分钟边界的两侧，逐个滑动窗口检查。再让 8 次调用持续不返回，确认第 9 次不会启动。模拟一个工作进程退出和一次迟到的释放操作，核对旧持有者不能释放新名额。同时比较两类用户的排队时间和拒绝率，避免总吞吐好看却有人一直等不到。

### 41　下游偶发超时，开了重试后故障反而扩大，怎样算出放大了多少？

**现场题面**　假设客户端、服务端和 SDK 各自都允许初次失败后再试两次，底层一直失败，没有提前截止。每秒有 10 笔原始操作。请估算最坏情况下底层调用量，再提出缩小放大倍数的设计。

**口述答案**　我会把客户端、服务和 SDK 的重试配置放到同一张时间线上。先确认每层说的是“最多尝试几次”还是“失败后再试几次”。再找出哪一层知道操作是否能重复、用户还愿等多久，集中在这一层有界重试。临时故障可以等一等，输入错误、权限拒绝和已确定超出单次上限的请求，原样重发没有帮助。

**推演。** 假设三层都允许初次失败后再试两次，最底层每次都失败，上层也都继续重试，且没有更早的截止时间。一笔用户操作最多会引发 `3 × 3 × 3 = 27` 次底层尝试。若原来每秒 10 笔，持续故障时对应的总尝试量可达每秒平均 270 次，具体何时发出还取决于等待间隔。只保留一层、总共尝试两次，上界降为每笔 2 次。这个推算说明调用量如何变化，没证明成功率会上升。

**追问　总共只给 2 秒，第一次已经花了 1.4 秒。**　先为返回结果留 0.2 秒，只余 0.4 秒。若下游明确要求 1 秒后再试，这次直接停止。若是可重复的短查询，预计等待与重试能放进余量，才尝试一次。为避免许多客户端一起重试，在允许的等待范围内加入随机差。连续故障时还可临时停止发起新调用，恢复期只放少量探测请求。可对照 [AWS 对超时、退避与随机等待的解释](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)。

**题设变化　模型已经向用户展示了一半文本。**　重新生成可能收费，措辞和数字也可能变化，直接拼在上次输出后会制造重复或矛盾。优先按服务支持的任务编号恢复原结果。无法续传时明确标记这一轮中断，重新生成应有独立的结果边界。

**怎样证明修好了。** 在隔离环境让替身先失败一次再恢复、持续超时、发送首段后断开。按同一业务编号统计上游尝试数、超时后仍在执行的调用、完整成功率、总等待和额外用量。优化前后用相同故障脚本比较，还要看恢复时是否出现第二次流量尖峰。

### 42　向量和关键词检索能并发吗？一个先报错，另一个还要不要等？

**现场题面**　假定授权 30 毫秒、向量化 160 毫秒、向量搜索 50 毫秒、关键词搜索 90 毫秒、融合与重排 120 毫秒，随后生成 3 秒。画依赖关系，算出并发对检索和总耗时各自的理论收益。

**口述答案**　先画依赖顺序。查清权限和版本后，一路先把问题转成向量再搜索，另一路直接按关键词查。两路之间没有输入依赖，可以尝试并发。合并和重排需要候选，放在它们后面。要不要等失败的一路，取决于接口承诺。若要求完整双路，就取消尚未结束的兄弟任务并清理资源。若允许单路降级，要在返回结果里说明实际用了哪一路。

**先算理论收益。** 假定授权 30 毫秒，向量化 160 毫秒，向量搜索 50 毫秒，关键词搜索 90 毫秒，融合与重排 120 毫秒。顺序执行共 450 毫秒。理想并发要花 `30 + max(160 + 50, 90) + 120 = 360 毫秒`。省下的是重叠的 90 毫秒，整段缩短 20%。如果两路都要排队等同一个连接，并发未必能节省这段时间。生成还需 3 秒时，总等待从 3.45 秒变为 3.36 秒，约缩短 2.6%。

**追问　Python 里直接用 gather 可以吗？**　默认的 [asyncio.gather](https://docs.python.org/3.14/library/asyncio-task.html#asyncio.gather) 遇到一个普通异常会把它传给等待者，其他任务可能继续执行。要求一起成功时可以使用 [TaskGroup](https://docs.python.org/3.14/library/asyncio-task.html#task-groups)，子任务出现非取消异常时取消其他任务，退出时等待清理，并处理异常组。若业务允许关键词一路超时，才在该分支把明确的超时转换成可记录的降级结果。不要把撤权、取消或程序错误都吞成空列表。

**再追问　同步向量客户端包进协程就能重叠执行吗？**　阻塞调用仍会占住事件循环。可改用异步客户端，或用有上限的线程执行同步操作，并确认连接、数据库会话和用量预留能安全地被各分支使用。协程取消后，底层线程仍须限时结束。知据的[混合检索](../app/backend/src/zhiju/knowledge_base/retrieval.py)当前顺序执行两路，这里讨论的是候选改法。

**验证。** 让两路替身都发出“开始”信号后再允许任一路结束，以此证明执行确实重叠。交换完成顺序，融合后的名次要相同。再注入一路超时、执行中撤权和客户端断连，确认没有越权交付或遗留任务。真实压测再看端到端延迟、连接池等待、必要证据覆盖率和降级比例。

### 43　一个 Python 服务跑几个小时就被内存限制终止，怎样区分内存泄漏和瞬时峰值？

**口述答案**　我先从退出记录确认确实因内存超限被终止。把容器和各进程的内存、并发任务数、输入大小、待处理队列放在同一时间线上。固定一批输入重复执行，每轮都让队列排空，观察空闲后的基线是否持续抬升。若只在大文件并发时冲高，优先检查单任务峰值。若相同工作重复完成后仍留下越来越多对象，再找谁一直引用它们。

**白板题　一个 30 MiB 的压缩包为什么能耗尽 1 GiB 内存？**　假设解压解析后每份同时保留 180 MiB 中间数据，另有 60 MiB 序列化副本。四份同时到达峰值需要 `4 × (180 + 60) = 960 MiB`，进程原本占 160 MiB，合计 1,120 MiB，已超过 1,024 MiB。即使每个对象最终都能释放，进程也可能等不到释放。可先限制并发到两份，再按页解析、分批写出，避免整份结果同时留在多个列表。

**追问　怎样找到保留对象的代码？**　在隔离副本里从任务开始前启用 [tracemalloc](https://docs.python.org/3.14/library/tracemalloc.html)，预热后取第一份快照，跑多轮并排空后取第二份，用 `compare_to` 按分配位置比较总字节数和对象块数量。若某个缓存增长，先检查键是否包含每次都不同的请求编号，再查容量、过期和引用释放。快照告诉你在哪里分配，仍要沿对象引用确认为什么没释放。

**换个现象　快照几乎不变，进程常驻内存却增长。**　继续查原生解析库的分配、内存映射、分配器留下的空间和独立子进程。进程常驻内存是操作系统观察到的物理内存占用，和 Python 分配追踪覆盖的范围不同。不要只凭一张曲线判定某个 Python 列表泄漏。

**验收。** 先对比单份和四份并发的峰值，再把同样的短任务跑多轮，记录每轮空闲基线。优化后同时核对输出条目、行号、处理耗时和队列最老任务的等待时间。只把并发压到 1 可能不再超内存，却让业务长期排队。

### 44　同一会话在两台设备同时追问，旧请求晚回来，怎样防止它覆盖新上下文？

**口述答案**　我会先确认产品要一条线性对话，还是允许从同一条回复分叉。线性对话需要明确的前后关系。请求带上它所依据的上一轮编号和本次消息编号。服务端先核对会话所属账号，在短事务内检查当前轮次并登记正在处理的请求。生成放在事务外，写回时再次验证执行资格和所依赖的版本。若允许并行分叉，就给每条消息保存父消息编号，分别沿各自的上文组织输入。

**画一个竞争过程。** 甲乙都看到第 12 轮。甲提交“换成周报”，乙同时提交“把它翻译成英文”。如果甲先占到第 13 轮，乙的“它”很可能仍指第 12 轮的日报。线性产品可以提示乙有进行中或更新的消息，刷新后确认再提交。即使按到达顺序排队，若不核对乙原先看到哪一轮，就可能把日报翻译悄悄变成周报翻译。

**追问　甲已超时，接替者已经完成，旧结果能否落库？**　每次领取生成新的执行标识。写回同时要求任务仍在运行、执行标识相同、会话版本仍符合预期。条件更新影响零行时丢弃迟到结果，禁止用它覆盖接替者。不要为等待模型而把数据库行锁持有几十秒。

**题设变化　另一个设备刚删除“偏好英文”的记忆。**　会话轮次和账号偏好有各自的变化顺序。可以给偏好维护独立版本，删除时更新版本并使缓存失效。下一次组装前按账号和现行版本重新取值。若产品承诺删除后不再交付依赖旧偏好的在途结果，还需定义删除与交付谁先发生，复核后取消或重新生成。已经发出的请求和已经显示的文本不能靠删一行记录撤回。

**验证。** 人为暂停甲的模型返回，让乙提交、甲的执行资格过期、接替者完成，再放行甲。核对最终历史、下一轮实际消息和每个任务的结束状态。另测重复消息编号、换账号、删除偏好后开新会话。知据已有[同会话运行中轮次约束](../app/backend/src/zhiju/db/models.py)和[个人历史读取](../app/backend/src/zhiju/chat/private_store.py)。按父消息分叉和偏好版本检查是本题讨论的扩展。

### 45　百万段资料要换嵌入模型，业务白天不能停，怎样迁移和回退？

**现场题面**　假设 100 万段都要重算，处理上限每秒 100 段，线上变更每秒占 20 段。估算理想回填时间。假如第 7 版的回填比第 8 版的在线写入更晚完成，你如何处理？

**口述答案**　我会把“查询编码器、文档向量、预处理规则、检索集合”当成一组配置切换。即便两个模型都输出 1,024 维，也没有理由认为每一维表达相同含义。先让旧版本继续服务，新建独立索引，用同一批权威原文重算。迁移期间同步新增、修改和删除，核对数据与检索质量后再逐步放量。

**追问　历史回填和线上更新撞在一起会怎样？**　假设后台读到了文档第 7 版，还在计算，线上已经把第 8 版写到新索引。如果旧任务回来直接覆盖，数据就倒退了。可以让每个版本使用独立标识，由业务数据库只放行当前版本。回填开始前先记下变更起点并保证其后变更可重放，完成后追平增量。删除也要有记录，防止历史任务把已删除文档重新放出来。参考 [Qdrant 的模型迁移示例](https://qdrant.tech/documentation/tutorials-operations/embedding-model-migration/)。

**估算所需时间。** 假设 100 万段都要重算，限额和存储允许每秒处理 100 段，同时每秒有 20 段变更也占用这份能力。在没有重试、额外开销和积压的简化条件下，净回填速度每秒 80 段，至少需要 `1,000,000 ÷ 80 = 12,500 秒`，约 3 小时 28 分。若新变更就占满每秒 100 段，迁移无法追平。还得为两套索引、增量记录和失败重试预留空间及预算。

**再追问　两边数量一样就能切吗？**　数量相同也可能少了一份新版、多了一份旧版。逐批对照文档版本、片段标识、缺失和删除清单，再用允许用于测试的相同问题分别查两套系统。先比错误码、近义问法和跨文档题的必要证据覆盖，另计权限错误、延迟和费用。若还要比较完整答案，保持生成组件相同。每条请求固定一组配置，禁止新查询向量查旧集合。

**回退条件。** 放量前约定错误和质量边界。若新版本漏掉关键材料，先停放量，确认旧索引持续接收更新和撤回，再切回旧配置。旧索引已落后时，优先追平或限制受影响范围。知据已有[空间签名和代次校验](../app/backend/src/zhiju/knowledge_base/indexing.py)，这里的双版本在线迁移仍需独立建设和演练。

### 46　优化后首字 P95 从 5 秒降到 3 秒，为什么你仍可能建议回退？

**现场题面**　模拟两轮各 1,000 个有效请求。有正文的从 990 个降到 900 个，首字 P95 只在有正文的请求中统计。4 秒内有正文的从 920 个变成 880 个，其中随后断流或失败的从 10 个变成 30 个。按全部请求计算按时且完整交付的比例。

**口述答案**　我先问计时从哪里开始，第一条状态事件算不算首字，超时、取消和没有正文的请求算在哪里。P95 是把一组延迟从小到大排，观察大约第 95 百分位的位置。若只统计有正文的请求，提前拒掉慢请求也能让这个数字变好。要同时看所有有效请求里，有多少能在目标时间内看到正文并完整拿到结果。

**算一遍。** 假设两轮各 1,000 次有效请求，问题、负载和计时口径相同。题设要求 4 秒内有正文且最终完整交付。下面两组为模拟数据。

| 指标 | 优化前 | 优化后 |
|---|---:|---:|
| 有过正文的请求 | 990 | 900 |
| 只在有正文的请求里算首字 P95 | 5 秒 | 3 秒 |
| 在 4 秒内看到正文 | 920 | 880 |
| 其中后来断流或失败 | 10 | 30 |
| 4 秒内有正文且完整交付 | 910 | 850 |

首字 P95 缩短了 `(5 − 3) ÷ 5 = 40%`，全部请求达标率却从 91% 降到 85%，损失 6 个百分点。若原先约定至少 90% 达标，就应停止放量，按发布预案回退。仅凭这张表还不知道具体是哪一行代码导致。可以先查没有正文的 100 次为何结束，再查早早有正文却断流的 30 次。可对照 [Google SRE 对成功与失败延迟的区分](https://sre.google/sre-book/monitoring-distributed-systems/)。

**追问　怎样把一次性能优化讲完整？**　假设准备并发执行第 42 题的两路检索。沿同一请求编号记录排队、鉴权、查询编码、两路搜索、重排、首次正文和最终事件的时刻。先确认具体慢请求的关键路径，再只改两路调度。两条并发分支的耗时有重叠，各阶段的 P95 也可能来自不同请求，不能把它们相加当作端到端 P95。

**再追问　如何排除“新版本碰巧遇到简单问题”？**　离线按同一题逐条配对，固定语料、模型、缓存条件和到达速率，多次交替运行。在线按用户或会话稳定分组，分别看短问、长上下文、跨库、冷启动和高峰时段。保留超时与降级记录，再核对答案正确率、引用支持和每次成功交付的成本。若改动同时缩短了证据，必须另做只改证据长度的对照，才能区分收益来自并发还是少给了材料。

**怎样说真实经历。** 回到[项目实测](../app/docs/validation.md)，分别解释统计有正文的首字延迟、按全部请求计算的限时完整交付、按独立会话检查的质量。三者回答不同问题。这里的 5 秒、3 秒和 1,000 次只属于面试推演。

## 八　现场演练　用十分钟讲清楚三段代码

**从项目自己的测试开始。** 先按 [PyCharm 准备](learning/pycharm.md) 选好包含 pytest 的解释器。打开 [conftest.py](../app/backend/tests/conftest.py) 看自动生效的 `isolate_settings`，它会在测试期间临时配置虚构账号和数据库参数。后面的测试用内存引擎、受控替身或离线编译，真实断连用例只在本机回环地址监听临时端口，生成器由测试提供。无需连接开发数据库或调用外部模型。

1. 在 **Project** 窗口展开 `backend → tests`。先打开 [test_health.py](../app/backend/tests/test_health.py)，点击 `test_health_returns_ok` 定义左侧的绿色三角选 **Run**。在测试树里展开这一项，确认通过，双击名字能回到对应函数。
2. 用项目树右键测试文件，选择该文件的 **Run pytest** 项，运行整个文件。按表内文件逐个执行，避免直接运行整个 tests 目录。右键某个函数只测一项，右键该文件则包括文件内所有用例。前面单跑的健康测试已经包含在第一组，合计时只数一次。
3. 开篇的 [p_backend_lab.py](learning/practice/p_backend_lab.py) 最后一行检查 `find_spec("celery") is not None`。若显示 `可发现 celery True`，再运行第三组。若为 False，仅跑前两组共 33 项，第三组按[第 10 章](learning/10.md)读测试源码并标未执行。可以对照[后端 CI 依赖范围](../app/.github/workflows/backend-ci.yml)，不需要在 Windows 启动 Linux worker。

| 组别 | 在项目树中依次运行哪些文件 | 预期合计及断点 |
|---|---|---|
| 身份、数据库和迁移 | [test_health.py](../app/backend/tests/test_health.py)、[test_access_boundary.py](../app/backend/tests/test_access_boundary.py)、[test_database.py](../app/backend/tests/test_database.py)、[test_models.py](../app/backend/tests/test_models.py)、[test_migrations.py](../app/backend/tests/test_migrations.py) | 16 项。在 `test_protected_routes_require_identity` 的状态断言处 Debug，看 `path` 改变时 `response.status_code` 是否始终为 401 |
| 流与断连 | [test_chat_stream.py](../app/backend/tests/test_chat_stream.py)、[test_private_stream.py](../app/backend/tests/test_private_stream.py)、[test_chat_http.py](../app/backend/tests/test_chat_http.py) | 17 项。调试选 `test_stream_error_is_terminal_and_not_success` 的事件列表断言。真实 HTTP 用例先清掉断点正常 Run，避免暂停造成超时 |
| 任务调度 | [test_worker_dispatch.py](../app/backend/tests/test_worker_dispatch.py) | 1 项。在 `send.assert_called_once_with` 处 Debug，看 `send.call_count` 为 1，传给派发器的是申请 ID |

**遇到红色怎么读？** 先双击失败项，找自己项目中最接近断言的那一行。若整个文件收集失败，先看解释器和导入错误。若失败在 `assert`，比较实际与期望，选择函数左侧绿色三角里的 **Debug**，在断言上一行停下检查变量。若只有真实 HTTP 用例在暂停时失败，取消断点后正常运行，区分人为暂停与真正的资源清理错误。

**现在开始十分钟口述。**

1. **前 3 分钟，解释身份。** 打开 [get_current_user](../app/backend/src/zhiju/api/dependencies.py)。指出用户 ID 的来源、何时查库、哪里验证角色、什么情况下返回 401。把 `GET /knowledge-bases` 的路径画到查询条件为止。
2. **中间 4 分钟，解释部分失败。** 打开 [ChatRuntime](../app/backend/src/zhiju/chat/runtime.py) 和[流式测试](../app/backend/tests/test_chat_stream.py)。挑一个“已收到部分回答后上游失败”的用例，先预测 `start → delta → error`，再指出怎样避免第二个终止事件、何时能释放名额。
3. **最后 3 分钟，解释任务恢复。** 打开[工作者](../app/backend/src/zhiju/tasks/worker.py)和[索引任务](../app/backend/src/zhiju/knowledge_base/indexing.py)。在纸上写下“第三批向量成功、发布事务还没开始”这个故障点。分别说清 PostgreSQL 的当前指针、Qdrant 已有的点、调度器何时接管，以及为什么迟到工作者无权发布。

**验收**　当前基线三组依次为 16、17、1 项，共 34 项。先确认测试树的各文件通过数，再试着不看答案解释其中一条断言。若真实断连测试失败，检查是否允许本机监听临时回环端口及清理事件是否触发。这三组分别检查接口行为、受控时序和派发逻辑，不能据此宣称已经演练 PostgreSQL 恢复、验证真实模型效果或完成生产压测。

[回到项目面试手册](interview.md) · [继续练习 LangChain、RAG 与 Agent](interview-ai.md)
