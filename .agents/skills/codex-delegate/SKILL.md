---
name: codex-delegate
description: >-
  Delegate codebase recon, coding, refactoring, debugging, or code review to
  local Codex CLI (`codex-worker` / `codex-review`) while Antigravity stays
  lightweight planner and verifier.
---

# Codex 派活指南（低耗主控 + Codex 执行）

你是主控，负责需求对齐、方案决策与结果验收；将广度调研、具体编码、重构、排障与 Code Review 派给本机 `codex-worker` / `codex-review`。

## 1. 分工与调研分层（省主控 Token 且保掌控力）

> 核心原则：**广度翻找归 Codex，定点核验归主控；侦察必带文件行号，拍板绝不下放。**

- **分层调研**：
  - **规划阶段硬上限（先侦察再深读）**：派活前主控只精读任务入口与核心契约（已作为规则自动注入的 `AGENTS.md` 不重复 `read_file`），**直接读取业务源码不超过 5 个文件**。需要跨多文件追调用链、全仓检索、通读长文档/大文件或排查复杂根因时，立即派 `codex-worker --read-only` 返回 **≤15 行结构化侦察卡**（每条结论附 `文件路径:行号` 与关键符号，单列 `冲突/隐藏风险/待拍板分歧点 ≤3 条`，严禁替主控做架构拍板）。
  - **定点抽查保掌控**：对迁移、并发锁、鉴权等高风险改动或存疑结论，按侦察卡给出的 `文件路径:行号` 定点抽查 20~50 行验真后再拍板。
- **开发分工**：
  - **自己顺手做**：仅限无需通读业务源码、无需跑测试套件的极小改动（如单处文案/配置微调、方案讨论）。
  - **派给 Codex**：凡涉及读多个源码文件、代码实现、多文件重构、难缠 Bug 修复、补测试或需运行验证套件的任务，一律派给 `codex-worker`。

## 2. 派活前规范与交接单（防返工 + 低噪 I/O）

1. **工作区干净与切片隔离**：派活前先查 `git status`（有无关未提交改动先提交/清理，或用 `--worktree` 隔离）；跨多层/多文件大任务拆成可独立验证的小切片，单次聚焦少数相关模块。
2. **交接单 4 要素（不预读粘贴大段源码）**：
   1. **目标** — 要改什么或查什么，预期交付什么（只给路径/契约索引，Codex 会自行读仓库与 `AGENTS.md`）。
   2. **范围与现有未提交改动** — 允许操作的文件或模块，以及需避开的已有改动；禁止顺手重构无关代码，**禁止为迁就新实现擅改既有测试的业务断言**（确需变更须单独说明）。
   3. **硬约束与边界** — 权限、接口兼容性和依赖要求；涉及状态流转、并发、持久化或外部 I/O 时，提前写明回滚、幂等/重试与中间态恢复要求；要求新增测试显式隔离外部环境（不依赖本机真实数据库、代理或线上通知），且日志与输出不暴露明文凭据。
   4. **验收命令与低噪回报格式（必带）** — 给出具体验收命令并要求 Codex 亲自跑通，最终回复严格控制在 **≤12 行中文结构化摘要**（改动文件清单、核心变更、验证结果统计、残余风险），不贴大段代码或原始刷屏日志。

## 3. 派活与审查命令

> 注意：`codex-worker` / `codex-review` 需要联网及读取 `~/.codex` 登录态，在沙箱受限时需申请放行执行。

### 1. 派活写代码与只读侦察：`codex-worker`

```bash
# 常规任务（默认 medium，workspace-write）
codex-worker -C <项目根目录> "目标、文件边界、约束与≤12行摘要要求"

# 较难任务（切到 high，封顶 high，不开 xhigh） / 独立 Git worktree 隔离
codex-worker --hard -C <项目根目录> "复杂重构或棘手 Bug 说明"
codex-worker --worktree -C <项目根目录> "隔离改造任务说明"

# 只读侦察（不改文件）
codex-worker --read-only -C <项目根目录> "排查 X 问题，输出≤15行侦察卡（含文件:行号与风险分歧点）"

# 按需放开完整权限（仅在用户明确授权、且确实需要本机 Chrome/Chromium 或 SSH 运维时使用）
codex-worker --allow-full -C <项目根目录> "跑实机 Chromium 截图验收 / SSH 只读核查"

# 不满意或需要追改：用上次输出末尾的 session_id 续聊
codex-worker --resume <session_id> -C <项目根目录> "补充修改要求"
```

- `codex-worker` 已默认注入执行者授权声明（给定范围内直接实施并自测，无需二次请示）以及临时产物放工作区（如 `.tmp/`，不丢 `/tmp`）的约定。
- **权限边界**：默认严格使用 `workspace-write`；`--allow-full` 只有在用户明确同意、且任务确实依赖本机 Chromium 或联网/SSH 时才能加。
- **项目目录 `-C` 规范**：`codex-worker` 默认通过 `app-server` 绑定并展示在 Codex 桌面端侧边栏，有明确项目必传项目根目录（含 `.git`/`AGENTS.md`/`README.md`），避免传深层子目录或多项目父目录；无明确项目由 `CODEX_WORKER_DEFAULT_DIR` 收容（勿传 `/tmp`），省略 `-C` 时优先使用该环境变量否则 `.`；`codex-review` 默认作用于当前仓库 `.`。
- **会话与模型**：同一功能的连续迭代、返工修 Bug 用 `--resume <session_id>`；独立新模块或旧会话过长时新开干净会话。需按任务指定模型可加 `-m <model>`，否则沿用 `~/.codex/config.toml`。

### 2. 代码审查与回执追踪：`codex-review` / `--task-id`

```bash
# 审查当前未提交改动（默认 medium）或对比主分支（high）
codex-review -C <项目根目录>
codex-review --hard --base main -C <项目根目录>

# 同一单沿用 --task-id 并将回执写到仓库外 JSONL（避免进入 git / review 范围）
codex-worker --task-id fix-validation --receipt-log ~/.codex/receipts.jsonl -C <项目根目录> "修复校验逻辑与约定范围内的测试"
codex-worker --task-id fix-validation --receipt-log ~/.codex/receipts.jsonl -C <项目根目录> --resume "<session_id>" "补齐失败退出码验证"
codex-review --task-id fix-validation --receipt-log ~/.codex/receipts.jsonl -C <项目根目录>
```

## 4. 合并验收、Review 熔断与会话卫生

1. **合并预检 + 静默输出**：Codex 完成后，尽量将 `git diff --stat` 与验收命令合并为**单条复合命令**一次跑完，减少主控轮次；测试优先静默/摘要模式（避免 `-v` 全量刷屏和整段 `git diff` 灌入主控上下文），仅在失败时看关键错误栈末尾或按行号定点抽查 diff。
2. **分级处理 Review 意见**：预检全绿后按需跑 `codex-review`；只把**当前任务范围内的阻断项（P0/P1）与高性价比改进**打包交给 `codex-worker --resume <session_id>` 返工（**干活中途不要传 `--reveal` 或调 `--reveal-only`**，避免 Codex 桌面端提前打开占住写锁）；范围外的历史问题登记到后续任务。
3. **Review 上限 2 轮熔断（禁止尾盘重编码）**：`codex-review` 严格上限 2 轮（「实现 → 第 1 轮修复 → 第 2 轮复核」）。若第 2 轮仍有阻塞项，主控先按行号定点核验真伪，再按体量分流：仅 1~2 处极小修补（≤2 个文件且不改测试）由主控直接补刀；凡涉及多文件或测试改动，主控将精确修改清单发给**最后 1 次收口型 `codex-worker --resume <session_id>`**，修完跑静默验收全绿即收口（**不再触发第 3 轮 `codex-review`**）；仍不收敛则停止并向用户列出选项。
4. **收尾同步桌面端与简洁汇报**：整轮验收全绿且确认不再 `--resume` 后，执行 `codex-worker --reveal-only <session_id>` 后台同步到 Codex 桌面端侧边栏（不抢焦点、未打开时自动跳过）；用简洁中文汇报改动、验证结果与风险。
5. **主控上下文卫生**：每完成 1 个独立任务/开发切片并提交后，主动提醒用户开启新窗口或执行 `/compact` 压缩历史，避免长会话上下文滚雪球；若后续仅为按既定计划派活与验收，可提示按需切换更轻量的主控模型。
