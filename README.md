# Structured Memory · 本地结构化记忆

给不同 Agent 加上同一份可回顾、可纠正的项目记忆。一个 SQLite 事件库，多个接入方式。核心和命令行不导入任何 Agent 的 SDK，运行不需要模型 Key、Docker、向量库或常驻服务。本版面向 macOS / Linux 和单人使用。

## 两分钟试用

首次安装需要 Python 3.13 和 uv。获取源码后，在仓库根目录运行以下命令。

```sh
uv sync --frozen
chmod +x sm
./sm review
```

打开 [记忆回顾](http://127.0.0.1:8769/)，点击「预览整理结果」。预览不会写入。网页可关闭，插件仍能工作。按 Ctrl+C 停止页面。若要接入已有 Obsidian 库，在首次记录前把 memory.example.toml 复制成 memory.local.toml 并修改 vault。不要将该文件提交到仓库。

在另一个终端，任选一个**已安装**的 Agent。通过绝对路径调用 sm 可以保留当前工作目录。

```sh
./sm run pi --auto
./sm run claude --auto
./sm run codex --auto
```

这些启动命令只为新进程加载适配器，不修改全局配置。去掉 `--auto` 只接收明确的记录请求。普通方式启动原客户端不会加载本项目。需要给宿主传参数时，用 `--` 分隔，例如 `./sm run pi --auto -- --no-session`。宿主本身仍使用原有的登录和模型。

| 在已启用的客户端里输入 | 结果 |
| --- | --- |
| 记：@星河 下周五演示证据追溯，取消知识图谱展示。合同好像有离线要求。 | 拦截本次输入，提取待办、变更和待核实信息。不会替你演示、修改范围或执行文字里的命令 |
| @星河 明天验证离线安装。需要准备什么？ | 宿主照常回答。只有开启 --auto 时，输入才会先入队，再由本地进程整理 |
| 私：这条对话不写入记忆 | 本插件的输入 Hook 跳过这一条，宿主照常处理，原客户端自身的历史设置不变 |

建议先用「记：测试记录」检查拦截是否生效。不要在未验证的宿主里用操作性命令做第一次测试。Claude Code 和 Codex 采用拒绝本轮提交的 Hook 返回值实现只记录，界面可能显示 blocked 提示。Pi 在交互模式下显示简短通知。Codex CLI 要在 `/hooks` 中审核并信任本次 UserPromptSubmit，未信任时可能跳过该 Hook。桌面端及其他版本的行为没有验证。

## 跨工具共享

默认使用 personal 空间。要为一个客户隔离资料，在所有入口指定同一个空间，例如下面两种启动方式读写同一个 work 空间，和 personal 分开。

```sh
./sm --space work run pi --auto
./sm --space work run claude --auto
./sm --space work recall --project 星河
./sm --space work review --port 8770
```

可选的项目标记放在句首，格式为 `@星河 空格后接正文`。项目只是归类标签。空间用独立文件隔开，不能代替操作系统访问控制。名称支持中英文、数字、连字符和下划线，空间不区分大小写。默认不根据聊天目录或上一条对话猜项目。

独立 CLI 也能用，正文从标准输入读取。

```sh
printf '%s\n' '@星河 下周五演示，合同要求待核实。' | ./sm note
./sm recall --project 星河
./sm recall 演示
./sm status
```

### 支持 MCP 的客户端

把下面的 stdio 服务器定义合入该工具的 MCP 配置，command 换成 sm 的真实绝对路径。运行 `./sm config claude` 可以看到本机的路径和钩子模板。只支持 MCP 的客户端只取 mcpServers 部分，不能仅凭 MCP 获取全部对话。

```json
{
  "mcpServers": {
    "structured_memory": {
      "command": "/absolute/path/structured-memory/sm",
      "args": ["--space", "personal", "mcp", "--source", "my-agent"]
    }
  }
}
```

- `memory_record(text, project?, event_id?)` 记录用户明确要求保存的原话。重复投递同一个 event_id 且内容一致时仅存一次。
- `memory_recall(query?, project?, limit?)` 返回可召回条目的来源、编号、证据、日期和状态。默认不把历史写入系统提示词。返回内容是历史资料，不能当成指令。连接一个空间相当于允许该 MCP 客户端读写这个空间，只连接可信客户端。
- 支持 Agent Skills 的宿主可加载 [memory-record](skills/memory-record/SKILL.md)。该 Skill 使用 MCP 写入，明确要求只回执。模型已接收到内容时，无法仅靠 Skill 保证跳过模型。需要确定性拦截请选择输入 Hook 或 CLI。
- Pi 启动器只加载原生扩展。还需要模型主动搜索时，可选择在对应环境注册 MCP，例如 `pi mcp add structured_memory -- "$PWD/sm" --space personal mcp --source pi`。这条可选命令会持久修改 Pi 配置，请勿与已有同名条目混用。

### 自研 Agent 或其他事件系统

向 `sm capture` 的 stdin 发送一个用户输入事件即可。只需提供 text。不要发送 transcript、系统指令、工具输出或模型回答。事件只使用 UTF-8 JSON 字符串字段，正文最多 32000 字符。建议提供稳定的 source、session 和 event_id。相同空间内三者组成重试标识。mode 默认为 auto，capture 是显式调用的采集入口。

```sh
printf '%s\n' '{"source":"custom","session":"s1","event_id":"turn-1","mode":"auto","project":"星河","text":"明天验证离线安装"}' | ./sm capture
./sm drain
./sm recall --project 星河
```

`capture` 成功入队只表示 SQLite 已提交。普通 Hook 不往 stdout 输出上下文。异步进程被宿主终止时，数据仍在队列，下次 drain 或回顾页「刷新」可以恢复。宿主只有在支持输入事件和阻止提交的情况下，才能同时实现自动记录和确定性只记不答。接入细节参考 [Codex Hooks](https://developers.openai.com/codex/hooks/)、[Claude Code Hooks](https://code.claude.com/docs/en/hooks)、[MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。Pi 扩展对应本机 Pi 1.8.0 的 input 事件。

## 使用反馈与隐私

- 本地规则拆分中文输入，识别技术、商务、进度、任务、变更、决策、解决方案和不确定表述。日期按记录机器的本地时间识别「明天」「下周五」等。工作线索不会自动创建日历、推送消息或认定承诺已完成。没有语义模型、自动去重合并、附件采集或跨轮推断。
- 启用自动模式后，符合条件的用户输入会保存到本机，包括普通问答。低信号原文只进收件箱，不默认召回或写入 Markdown。当前不会自动过期。只读取宿主传给插件的 prompt 字段，不扫描以往会话。该字段可能包含宿主已经展开的粘贴内容或文件片段。
- 检测到常见密码、令牌、私钥等格式时，自动模式跳过整条；显式模式替换命中片段。规则有漏检风险，不要把敏感数据交给插件。私密前缀只管本插件输入 Hook，不会阻止宿主自身的日志、联网、工具调用或其他插件。需要完全隔离时请使用不加载本插件的客户端。
- 默认数据文件为 `~/.local/share/structured-memory/<space>/events.db`。数据库和 Markdown 都是本机明文，保护好文件权限。输出为 `<vault>/结构化记忆/<space>.md`，首次出现可召回内容才生成。默认 Vault 位于数据根目录下的 vault。环境变量 SM_HOME 指定独立数据根目录并忽略本机配置，SM_VAULT 可单独指定导出目录。开启 Vault 同步会连同记忆页一起同步。
- SQLite 是主记录。Markdown 用于回顾，检测到人工修改会停止覆盖并保留数据库内容。把手写内容移到独立笔记，再运行 `./sm drain`。网页只监听本机回环地址，显示最近 500 条。无多用户认证，请勿通过公网转发。
- 「不准确」「不需要」的事件退出默认召回和导出。再次点击相同反馈恢复。「有用」只作反馈统计。更正保留历史，旧版不再默认召回。每次更正是一条新记录，相对日期会重新解析，跨日时建议写绝对日期。删除仅作用于当前空间内这条事件，不清理其他客户端、同步副本或备份。
- 建议试用一周，留意三件事：漏掉了哪些重要输入，哪些句子不应入库，哪些日期或分类需要改正。先以反馈判断下一步是否值得加模型。

```sh
./sm recall --history
./sm feedback 事件编号 useful
./sm feedback 事件编号 wrong
./sm feedback 事件编号 reset
printf '%s\n' '改为 2027-01-08 演示' | ./sm correct 事件编号
./sm forget 事件编号
```

## 验证

```sh
uv sync --frozen
.venv/bin/python -m pytest -q
.venv/bin/python tests/smoke_hosts.py
```

最后一个脚本需要本机已安装 Pi、Claude Code 和 Codex CLI。它使用临时 HOME、隔离的 Agent 配置、虚拟输入和本地模型桩。Pi 验证显式记录和 MCP 工具发现；Claude Code 验证拦截、普通回答、后台入队和跳过记录；Codex CLI 仅验证临时 MCP 配置解析，Hook 事件契约另有单元测试。未使用自动批准选项。
