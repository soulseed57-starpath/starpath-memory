# Starpath Memory · 星途·永续记忆插件

**在 Codex 里修完一个 bug，换到 TRAE 或 DeepSeek Harness 还能接着做。** 新会话可以查到上次改了什么、哪些测试已经通过、还有哪些待办，并回到原始对话核对细节。

Starpath Memory gives **OpenAI Codex, TRAE and DeepSeek Harness (DSH)** persistent AI memory across sessions. A local MCP server lets your coding agent search past conversations and project documents. Start a new session in any connected tool and ask “Which tests passed last time, and what still needs checking?”

插件将历史问答、项目文档和待办索引保存在本地 SQLite 数据库中，自动更新受管的 `AGENTS.md` 项目简报。同一项目的多个工具共享长期记忆，不同项目各自独立。

## 选择安装方式 · Choose your integration

| 插件 · Integration | 接入方式 | Setup notes |
| --- | --- | --- |
| [Codex 记忆插件 · Codex memory plugin](memory/plus/codex/README.md) | 项目级 MCP 服务，保留自编手册 | Keeps your existing hand-written `AGENTS.md`. |
| [TRAE 记忆插件 · TRAE memory plugin](memory/plus/TRAE/README.md) | MCP 与 Hooks，归档并接管项目手册 | Archives your original `AGENTS.md` and replaces it with a managed brief. |
| [DeepSeek Harness 记忆插件 · DSH memory plugin](memory/plus/dsh/README.md) | 项目级 MCP 服务，需 Node.js 和 DSH CLI | Requires Node.js and the DSH CLI. Launch via `.dsh/memory/start.cmd`. |

[安装到项目](#安装到项目) · [验证接续效果](#如何验证接续效果) · [使用许可](#使用许可)

**Quick start on Windows** — With Python 3.12 (Tcl/Tk included) and uv installed, run `build.cmd` from the repository root, then open `install.cmd`. Select your integration. **Choosing a project folder immediately installs the plugin and imports project sessions.** Reload the project and ask about a previous task. Review the [license](LICENSE) before use.

## 使用场景与实际效果

假设你昨天在 Codex 里修复了重复提交问题，已经通过单元测试，但还没验证键盘操作。今天换到已接入同一项目的 TRAE，新建会话后可以这样问：

> 上次修复重复提交时改了什么？哪些测试已经通过，还有什么没验证？请列出依据。

插件可以从已同步的项目记录中找出相关问答、验证结果和待办。当前对话足够时直接继续，缺少依据时再查简报或原文。中途进度保留在工作动态和完整问答中，交接摘要只引用用户输入和正式答复。没有采集到答复时，不据此判断任务成败。

## 插件管理哪些内容

| 内容 | 插件如何管理 | 你可以怎样使用 |
| --- | --- | --- |
| 项目手册 `AGENTS.md` | 自动维护受管简报，整理当前任务、约束、进展和待核实事项 | 新会话先读简报，再按需查原始规则 |
| 项目知识库 | 自动索引 README、开发文档和目录规则等受支持的资料，保留来源 | 按关键词定位依据，区分项目通用规则和子目录规则 |
| 会话与历史问答 | 采集关联到当前项目的会话，按时间、主题和问答轮次组织 | 按日期、关键词或编号回查原话、上下文及后续纠正 |
| 备注与待办 | 将备注、计划和来源消息关联保存 | 从未完成事项回到原始需求，核对接下来要做的事 |
| 离线面板 | 在项目内生成可搜索的本地快照 | 查看当前工作和历史资料，关闭客户端后仍可查看最近一次快照 |

### AGENTS.md 会被改写吗？

- **Codex、DSH** 会保留已有的自编手册。插件在文件缺失时可创建简报，后续仅自动更新由它管理且未被外部修改的版本。
- **TRAE** 安装时会归档原手册并接管根目录的 `AGENTS.md`。原文可以通过 `memory_search(item_id=1)` 分页回查。请勿直接编辑自动生成的简报。

接管后，插件在各已接入宿主的项目记忆目录中保存 Windows 当前账户加密的原手册备份 `manual.dpapi`。如果共享库丢失，保留任一份匹配的备份即可在同一账户、同一项目路径下恢复。独立运行的 Codex 或 DSH 会还原原文，重新接管的 TRAE 会重新归档。插件仅自动替换与发布记录完全一致的简报。旧版本尚未生成备份时，请在移除原库前先升级并完成一次同步。

### 如何在固定的上下文窗口内实现无限记忆索引？

模型的上下文窗口大小固定，项目记忆索引却可以随项目持续增长。插件将会话和文档保存在本地 SQLite 数据库中，自动建立并更新索引。新会话先读取项目简报，再根据当前任务检索相关问答和文档，按需调取原文。即使一条记录早已离开当前上下文，仍可通过索引找到它。

“无限记忆索引”指可索引的历史总量不受单次上下文窗口大小的限制。实际容量取决于本地存储和数据库限制，每次调取的内容仍需放入模型可用的上下文窗口。

记忆可以跨会话保留，前提是项目库仍然可用。它不会随 Git 源码自动迁移到另一台机器。请妥善备份项目库，并在迁移前验证历史记录能否读取。

## 如何验证接续效果

1. 安装后重新加载目标项目，在一次会话中记录一个具体任务和一项待办。
2. 等待同步，在同一项目中新建会话，或切换到另一个已接入的 Harness。请助手调用 `memory_home` 查看近期简报。
3. 用 `memory_turns` 搜索任务关键词，再用 `memory_recall` 回查对应消息。用 `memory_search` 检索文档依据。
4. 在目标项目的 `.codex/memory/`、`.trae/memory/` 或 `.dsh/memory/` 下打开已安装端的 `index.html`，核对面板中的项目名称和最近快照。面板搜索仅覆盖当前快照。

## 使用许可

本项目采用自定义的[星途·永续记忆插件许可证 1.0](LICENSE)（[中文译文](LICENSE.zh-CN.md)）。个人可出于非商业目的免费学习、使用、修改和分享本插件，也可使用 Harness 等工具开发。商业使用须事先取得书面许可。

**本项目不向 Anthropic 及第三条列明的相关主体授予任何权利。** 任何个人或组织使用、指示或允许其产品直接或间接接触本插件或参与开发，即失去本协议授予的全部权利，包括继续使用插件的权利。只读访问也受限。仅在其他无关项目中使用这些产品不影响授权。详见[许可证第三条](LICENSE.zh-CN.md)。

这项限制旨在防止项目内容经使用者的工具链间接暴露。只要使用者让受限工具接触项目内容或参与本插件的开发，就触发限制，无须证明提供方实际上传、留存、抓取数据或将其用于训练。

## 安装到项目

运行环境为带 Tcl/Tk 的 Windows Python 3.12。DSH 还需要 Node.js 和可用的 DSH CLI。使用源码包时先按下方说明运行 `build.cmd` 生成安装包。

双击 install.cmd 打开安装窗口。点击目标 Harness 的名称（Codex、TRAE 或 DSH），Windows 会弹出文件夹选择框。多端安装时先打开“多选”，勾选目标 Harness 后点击“选择项目文件夹”。将项目文件夹拖到 install.cmd 上可指定弹框的起始位置。

**选定文件夹后立即安装或更新，无需再次确认。** 取消选择会回到 Harness 选择窗口。安装会写入项目配置并导入会话，选择 TRAE 还会归档并接管 AGENTS.md。窗口显示进度和结果。“停止后续安装”会等待当前安装完成。

安装后重新加载目标项目。项目级配置涉及 Codex 的 `.codex/config.toml`、TRAE 的 `.trae/mcp.json` 和 `.trae/hooks.json`，以及 DSH 的 `.dsh/profiles/` 下的配置。只会安装所选的 Harness 适配器。

发布给其他用户时一起提供根目录 LICENSE、LICENSE.zh-CN.md、install.cmd、install.py、图标 `memory/plus/codex/plugins/starpath-memory/assets/icon.png` 及所需客户端的 `memory/plus/<客户端>/memory.pyz`，保留相对目录结构、版权声明和第三方许可文件。

## 构建与验收

Windows 下使用 Python 3.12 和 uv。在项目根目录运行 build.cmd 构建三端，或运行 build.cmd codex、build.cmd trae、build.cmd dsh 单独构建。首次运行需要安装依赖。版本清单在 memory/plus/requirements.txt，完整构建依赖锁定在同目录 requirements.lock。调整版本时一起更新。

运行 test.cmd 重建并执行单元测试、隔离安装、跨端接续和离线面板验收。完整验收需要支持 Zstandard 的 Node.js 和 Chrome。测试使用临时工程，Windows 用户加密服务需可用。

## 源码和交付

- memory/plus/core 存放共享存储和检索模块。project_store.py 选择项目库并处理旧库合并。
- memory/plus/standalone.py 负责安装，external.py 提供 MCP 服务，takeover.py 负责手册与简报，build_package.py 控制出包文件清单。
- memory/plus/codex、memory/plus/TRAE、memory/plus/dsh 各自生成 memory.pyz。安装统一使用根目录 install.cmd。
- memory/tests 保存独立回归。发布包只带通用程序和空库，不带开发机数据、宿主身份或个人面板。
- 首次安装所在宿主目录可能持有共享库。升级时保留项目数据库、索引、原手册和绑定文件。

## 隐私与发布

插件会读取目标项目关联的会话和文档。项目数据库、索引、原手册备份及离线面板可能含有私密内容。生成的 AGENTS.md 可能包含项目摘要，客户端配置可能包含本机路径。公开目标项目之前请单独检查这些文件。忽略规则不会移除已跟踪的文件或旧提交。

发布源码时保留测试程序。测试使用合成示例，安装包从 schema.sql 新建空库。不要直接压缩开发目录或已安装插件的项目。发布前运行 test.cmd，检查 Git 暂存清单，确保其中没有本机配置、缓存、数据库或会话文件。
