# antigravity-codex-kit

轻量级本地多 Agent 协作工具箱：使用 **Antigravity** 负责需求讨论、方案规划与结果验收，将具体的编码、重构与代码审查任务委托给本机 **Codex CLI** 执行。

无需配置额外的 MCP 服务或第三方依赖，仅包含两个基于 Python 标准库的 CLI 封装脚本与一份 Antigravity Skill。

## 设计特点

- **职责分离**：在 Antigravity 中完成需求对齐、架构讨论和最终验收；将边界清晰的实现、重构、问题排查和 Code Review 交给本机 Codex 执行。
- **可控的默认边界**：
  - `codex-worker` 默认使用 `workspace-write` 沙箱，支持 `--read-only` 只读模式、`--worktree` Git 隔离模式，以及仅在显式授权时按需开启的 `--allow-full`（对应 `danger-full-access`，用于本机 Chromium 渲染或 SSH 运维）。
  - 写模式下默认注入执行者指令：在给定任务范围内直接实施并自测，无需二次请示；需要主控验收的临时产物统一放在当前工作区内（如 `.tmp/`），避免散落到 `/tmp`。
  - 推理强度默认 `medium`，复杂任务可通过 `--hard` 切换至 `high`（脚本层限制上限为 `high`）。
  - 模型默认继承 `~/.codex/config.toml`，也支持通过 `-m` 按任务覆盖。
- **兼容 Codex 桌面客户端**：`codex-worker` 默认通过 `codex app-server --stdio` 协议发起与恢复会话，会话会绑定到对应的项目目录并以 `vscode` 来源记录，可在 Codex 桌面客户端中查看历史记录。
- **灵活的会话管理**：每次执行自动输出 `session_id`；同一任务的连续修改可通过 `--resume <session_id>` 延续上下文，独立任务则开启新会话。

## 目录结构

```text
.
├── bin/
│   ├── codex-worker                     # 封装 Codex 任务执行（默认 app-server，--worktree 时回退 codex exec）
│   └── codex-review                     # 封装 Codex 代码审查，输出「阻断项 / 建议项」结构化结论
├── .agents/skills/codex-delegate/
│   └── SKILL.md                         # Antigravity Skill，定义任务委托与验收流程
├── AGENTS.md                            # Antigravity 与 Codex 共用的项目约定
└── install.sh                           # 将命令与 Skill 软链至全局目录
```

## 环境要求

- [Antigravity](https://antigravity.google/)
- 本机已安装并登录 [Codex CLI](https://github.com/openai/codex)（基于 `codex-cli 0.169.0` 验证）
- Python 3（标准库，无额外依赖）
- `~/.local/bin` 已加入 `PATH`

## 安装

```bash
git clone https://github.com/Zoeoetheroad/antigravity-codex-kit.git
cd antigravity-codex-kit
./install.sh
```

`install.sh` 会创建以下软链接（修改本仓库文件即可直接生效）：

- `~/.local/bin/codex-worker` → `bin/codex-worker`
- `~/.local/bin/codex-review` → `bin/codex-review`
- `~/.gemini/config/skills/codex-delegate` → `.agents/skills/codex-delegate`

安装完成后，在任意项目中打开 Antigravity 均可自动识别 `codex-delegate` Skill。

## 使用方式

### 在 Antigravity 中调用

确认方案后，可直接指示 Antigravity 将具体开发或审查任务交由 Codex 执行，例如：

- “按这个方案交给 Codex 实现。”
- “让 Codex 重构这部分逻辑并补充测试。”
- “用 Codex 对当前改动做一次 Code Review。”

> 首次在 Antigravity 中执行 `codex-worker` / `codex-review` 时，由于需要访问网络及 `~/.codex` 凭证，需允许该命令执行。

### 命令行直接调用

```bash
# 常规任务（默认 medium，workspace-write 沙箱）
codex-worker -C /path/to/repo "实现 xxx 功能并补充单元测试"

# 复杂任务（切换至 high，上限 high）
codex-worker --hard -C /path/to/repo "排查并修复 xxx 并发问题"

# 只读分析（不修改文件）
codex-worker --read-only -C /path/to/repo "梳理鉴权流程并列出潜在边界问题"

# 在独立 Git worktree 中执行
codex-worker --worktree -C /path/to/repo "重构 xxx 模块"

# 延续已有会话（传入 session_id，或使用 last 延续当前目录最近一次会话）
codex-worker --resume <session_id> -C /path/to/repo "补充异常处理逻辑"

# 整轮任务收尾后，在后台将已有会话刷出到 Codex 桌面端（不再起新对话）
codex-worker --reveal-only <session_id>

# 预览或批量将历史未归属的 codex-worker 会话归位到匹配的 Codex 桌面端项目
codex-worker --sync-projects --dry-run
codex-worker --sync-projects

# 代码审查（默认审查未提交改动，也支持 --base <branch> / --commit <sha>）
codex-review -C /path/to/repo
codex-review --hard --base main -C /path/to/repo
```

## 说明

- **任务标识与回执**：`codex-worker` 和 `codex-review` 在状态行输出 `task_id`，省略 `--task-id <ID>` 时自动生成。派工、`--resume` 返工和审查可传同一 ID 来关联任务，续接会话仍使用 `session_id`。回执默认关闭，可用 `--receipt-log ~/.codex/receipts.jsonl` 或环境变量 `CODEX_KIT_RECEIPT_LOG` 启用（建议放在目标仓库外，避免被未提交审查或 `git add` 卷入），命令行参数优先，相对路径以调用命令时的目录为准。每次任务成功或失败追加一条 JSONL（新建文件权限为 `0600`），包含状态、退出码、耗时和一行输出摘要，`--reveal-only` 跳过写入。
- **在 Codex 桌面客户端中查看会话**：Codex 桌面端与外部 `codex-worker` 各自持有独立 `app-server` 进程，且同一会话受单写者文件锁（`thread-writer-locks`）保护。实测桌面端一旦通过 `codex://threads/<session_id>` 或手动点击加载某会话，会长期持有该会话写锁（切到其他会话也不会立即释放），导致后续 `codex-worker --resume <session_id>` 报 `already has an active writer`。因此 `codex-worker` **默认不自动在桌面端打开会话**（`CODEX_WORKER_REVEAL=never`），以保证连续 `--resume` 追改不受影响；确认任务收尾、需要直接交接给已运行的 macOS 桌面端查看或继续对话时，可显式加 `--reveal`（或设置 `CODEX_WORKER_REVEAL=auto|always`），在不抢焦点的前提下通过 `open -g -b com.openai.codex codex://threads/<session_id>` 后台刷出该会话。
- **统一默认项目目录（`CODEX_WORKER_DEFAULT_DIR`）**：`codex-worker` 传给 `-C` 的目录决定了会话在 Codex 桌面端侧边栏归属的项目。对于有明确仓库的任务，建议始终传入项目根目录；对于无明确已有项目的零散日常任务，可配置 `CODEX_WORKER_DEFAULT_DIR=/path/to/default-inbox` 统一收容未显式传 `-C` 的调用，避免桌面端侧边栏散落临时目录或杂项目录。显式传入 `-C` 时始终覆盖该环境变量；`codex-review` 针对具体仓库评审，不受该环境变量影响。
- **Codex 桌面端项目归属与历史归位**：新版 Codex 桌面端通过 `~/.codex/.codex-global-state.sqlite` 中的 `thread-project-assignments` 维护会话与项目的归属关系，而 `codex app-server` 的 `thread/start` 协议暂不接受 `projectId`，导致外部派发的会话容易散落在「最近」中。`codex-worker` 现已在会话完成后自动匹配 `local-projects`（优先级：主目录 `rootPaths[0]` 精确匹配 → 附加目录精确匹配 → 最长父目录前缀匹配 → `CODEX_WORKER_FALLBACK_PROJECT` / `CODEX_WORKER_DEFAULT_DIR` 对应项目）并写入归属（不覆盖已有归属；可设 `CODEX_WORKER_AUTO_ASSIGN_PROJECT=0` 关闭）。如需一次性整理历史未归属会话，建议先退出 Codex 桌面端后运行 `codex-worker --sync-projects`（会自动生成 `.codex-global-state.sqlite.bak-*` 备份，支持 `--dry-run` 预演）。同时仍建议保持「1 个 Codex 桌面项目只绑定 1 个专属主目录」，避免多项目共享目录时归属混乱。
- **在终端接管会话**：可通过 `codex resume <session_id>` 在终端交互界面中查看完整过程或继续对话。
- **Codex 配置解析失败**：如果旧版 CLI 不识别当前配置（例如 `web_search = "indexed"`），报错会显示实际调用的 CLI 路径和可取得的版本。默认沿用 `PATH`；可用 `CODEX_BIN="/absolute/path/to/codex" codex-worker --read-only -C /path/to/project "只回复 OK"` 为单次调用指定兼容的可执行文件。工作树模式与 `codex-review` 同样接受 `CODEX_BIN`；显式指定无效路径时不会回退到 `PATH`。无需为此更改现有 Codex 配置。
