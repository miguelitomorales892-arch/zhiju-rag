![知据 · ZhiJu RAG｜技术文档与项目知识库](docs/assets/zhiju.svg)

<p align="center">
  <a href="https://github.com/miguelitomorales892-arch/zhiju-rag/archive/refs/heads/main.zip"><strong>下载 ZIP</strong></a>
  &nbsp; · &nbsp; <a href="#快速开始">快速开始</a>
  &nbsp; · &nbsp; <a href="docs/getting-started.pdf">指南 PDF</a>
  &nbsp; · &nbsp; <a href="docs/development.md">本地开发</a>
</p>

**知据（ZhiJu RAG）** 帮你从项目手册、接口文档和故障记录中查找答案。可以接着上个问题追问，点开回答上的引用，在右侧核对当时的文档版本和原文。

[![前端检查](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/frontend-ci.yml/badge.svg?branch=main)](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/frontend-ci.yml)
[![后端检查](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/backend-ci.yml/badge.svg?branch=main)](https://github.com/miguelitomorales892-arch/zhiju-rag/actions/workflows/backend-ci.yml)

[![知据问答界面，左侧是历史对话，中间追问 HTTP 503 的处理方式，右侧高亮手册第 9 行](docs/assets/qa.png)](docs/assets/qa.png)

示例中，HTTP 401 和 503 的重试规则不同。点击第二条回答的 `[E1]`，就能核对[手册第 9 行](docs/examples/星桥网关运维手册.md?plain=1#L9)。

## 快速开始

下载并完整解压[源码包](https://github.com/miguelitomorales892-arch/zhiju-rag/archive/refs/heads/main.zip)，在自己的电脑上运行。首次启动需要联网下载镜像和依赖，无需另装 Python 或 Node.js。

- **Windows x64**　启动 Docker Desktop，使用 Linux 容器，双击项目根目录的 **`启动知据.bat`**。
- **Linux x86-64**　准备 Docker Engine 和 Compose 插件，在项目根目录执行 **`./start.sh`**。无执行权限时用 `bash start.sh`。

### 第一次使用

1. **配置模型**　向导自动生成存储凭据。按提示填写回答和向量服务的密钥。想先看界面，可以在第一个密钥提示处按回车跳过，之后再[补齐配置](docs/deployment.md#3-接入模型)。
2. **创建管理员**　按终端提示设置用户名和密码。服务启动后，在浏览器打开的[本机页面](http://127.0.0.1:8080/)登录。再次启动仍使用同一个启动文件。
3. **试问第一份文档**　配置好模型后，在「文档管理」新建知识库，上传 [星桥网关运维手册](docs/examples/星桥网关运维手册.md)。在「上传与审批」点「批准并入库」，等发布后试问「HTTP 503 时最多重试几次？」

> [!NOTE]
> 账号、原件和索引保存在本机。入库、语义检索和问答会向配置的模型服务发送相关资料或问题，可能计费。请先用公开示例体验。

## 从资料到答案

| 想做什么 | 在知据里怎么做 |
| --- | --- |
| 查一条错误码或配置项 | 在「资料检索」选择关键词检索。只记得大意时可用语义检索或混合检索。 |
| 同时查多个项目 | 展开「跨库检索与问答」，勾选相关知识库。结果和引用会标出资料来自哪个库。 |
| 连续排查同一问题 | 在「知识问答」查看流式回答，沿用历史对话追问。只问一次时可切换到临时问答。 |
| 核对某一版手册 | 按版本筛选文档，点击引用查看原文。文档更新后，历史引用仍指向当时保留的版本。 |
| 维护项目资料 | 上传 TXT、Markdown、PDF、DOCX 或 HTML。管理员可审批入库、复核 OCR、查看任务进度和操作审计。 |

## 文档与源码

| 入口 | 内容 |
| --- | --- |
| [使用手册](docs/README.md) · [图解指南](docs/getting-started.pdf) | 账号、检索、追问、引用与文档管理 |
| [部署与恢复](docs/deployment.md) · [配置样例](.env.example) | 手动部署、模型接入、备份、升级与恢复 |
| [本地开发](docs/development.md) · [环境与依赖](docs/environment.md) | 前后端热重载、依赖清单和测试命令 |
| [前端](frontend/src/) · [后端](backend/README.md) · [部署文件](deploy/) | Vue 与 TypeScript 页面、FastAPI 接口、后台任务和 Docker 镜像 |
| [检索与问答评测](backend/evaluation/README.md) | 评测协议、公开示例与零费用演练 |

知据独立开发，模块职责划分参考了 [Langchain-Chatchat](https://github.com/chatchat-space/Langchain-Chatchat)。
