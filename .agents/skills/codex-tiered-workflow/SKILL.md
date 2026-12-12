---
name: codex-tiered-workflow
description: Use when allocating tasks across model tiers or agent hosts, initializing native workflows and fast models, or arranging independent review.
---

# 分层档位协作工作流

用户当次要求优先。本技能只分配已获授权的工作，不扩大项目、权限或外部操作范围。

## 问题查询与记录

将 [project-corrections](../project-corrections/SKILL.md) 作为本工作流的查询与记录入口。该技能导入 [索引](../../../docs/corrections/index.md) 和 [完整记录](../../../docs/corrections/records.md)，案例正文只维护在完整记录中，不逐条追加到技能指令。

主窗口开始任务时加载该技能和索引。仓库内按上述相对路径定位记录库；安装后按安装器写入的实际路径定位。跨项目使用时以已安装入口为准；其他项目的问题注明真实来源与适用范围，不在当前目录另建同名副本。入口缺失或无权访问时说明具体阻碍，继续原任务中可安全执行的工作；未完成的查询或同步必须在简报中说明。

主窗口或执行者遇到报错、异常、返工、用户纠正，或准备重新实现已有方法时，必须先用该技能查询，再尝试新的解决办法。阅读命中条目全文，核对范围、环境、版本与权限，最小复验适用且已验证的方案后优先复用。没有匹配或方案不适用时再正常排查，并保留必要的原始问题与验证回执，供最终检查回顾；无需为没有实际问题的任务编造条目。

## 四档分工

| 档位 | 当前参考 | 适用任务 |
| --- | --- | --- |
| 主力 Astra | `gpt-6.3-astra` | 需求、验收标准、前端设计、架构、权限判断、复杂排查和结果整合 |
| 中等 Sol | `gpt-6.2-sol` | 边界明确的模块实现、跨文件调试、集成测试 |
| 快速 Terra | `gpt-6.1-terra` | 有时限的局部修复、快速定位和需要少量判断的检查 |
| 简单 Luna | `gpt-6-luna` | 按固定规则提取、批量替换和重复核对，使用 max 和 Fast |

Codex 先核对技能旁的 `scripts/resolve_models.py` 与当前宿主可用目录。Astra 和 Sol 按系列选最新稳定版，Terra 和 Luna 核对配置中的指定版本。只读查询不写配置。用户指定版本时按指定版本执行，跳过相应自动升级。目录、权限或工具不可用时保留原配置，说明受影响的任务，不虚报切换成功。主窗口和审查建议 xhigh，按任务调整推理强度，不修改用户的速度偏好。

先判断授权、风险、模态和必要工具。图片、音视频、截图、扫描件及渲染检查走具备所需能力的宿主原生入口，由独立 Astra 核验原件。模型名称不能证明支持相应模态。Luna 和 DSH 仅限非多模态任务，不能用转述代替视觉核验。

再按判断难度分工。简单且可机械核验的步骤交给 Luna。有时限且范围明确的步骤交给 Terra。中等复杂度的工作交给 Sol。涉及歧义、权限或关键取舍时由 Astra 处理。赶时间时拆出能独立快办的部分，保留必要的检查。新证据改变难度时，先核对已完成部分和原任务状态，再分配剩余工作。无需为了凑齐四档拆分简单问答。

## 接收与分派

优先沿用宿主已有计划、原生子代理、状态查询和审查入口。核对执行者的确切型号、工具和权限。子任务简报只含目标、必要输入、允许修改的文件、约束、验收方法及回报格式。附上问题库入口和相关编号，要求执行者先查询再处理，回传脱敏报错及验证证据。由主窗口串行维护问题库。

需要跨进程回执或原生入口不能满足参数要求时，可用 `python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py --help` 查看参数。下列命令分别演示中等、快速、简单、独立验收与查询。只在已授权目录工作，默认只读，确需写入时显式指定 `--sandbox workspace-write`。此脚本只接收文本任务，`--multimodal` 会拒绝派发，不会自动识别简报中的模态。

```sh
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py submit --backend sol --cwd "/absolute/project" --task-title "模块实现" --brief-file "/absolute/task.txt" --sandbox workspace-write
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py submit --speed-priority --cwd "/absolute/project" --task-title "快速定位" --brief-file "/absolute/fast.txt"
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py submit --backend luna --cwd "/absolute/project" --task-title "固定规则核对" --brief-file "/absolute/simple.txt"
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py submit --phase review --cwd "/absolute/project" --task-title "独立验收" --brief-file "/absolute/review.txt" --sandbox read-only
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py status --job-file "/absolute/project/.workflow-runs/cw-.../job.json"
```

## 可选的 DeepSeek 与 DSH

仅在用户明确选择该路径且授权传递必要材料时启用。优先使用应用内模型和安全凭据设置，禁止把密钥写入简报、项目或回执。缺少应用内能力时才用 DSH Bridge，先运行 `dispatch.py discover` 核对实际目录和权限，显式指定 `--backend dsh`。原本在 DSH 中开展的工作可用本会话原生入口。外部派发使用同一真实项目目录，标题只在简报和回执保留，不保证界面标题同步。

普通 DSH 任务仍由 Astra 验收。仅明确选择 DSH 速度优先流程时，执行与独立验收都显式传入 `--backend dsh --speed-priority`，验收另加 `--phase review --sandbox read-only`。每次提交使用独立会话。其他快速任务执行默认 Terra，独立验收默认 Astra。

## 等待与异常处理

通过派发脚本得到任务回执后，保留该任务的 `job_file` 和 sessionId，并定期用 `status` 查询同一任务。Codex 执行者的 `completed` 须有真实轮次结束通知；DSH 的 `completed` 须有当前轮 `turn.end` 且结果为 `done`，仅有 `idle` 不算完成。只有同一轮返回非空结果才能继续。结果保存在回执目录的 `result.txt`。`needs_attention` 由旗舰档接回处理；权限不足不自动扩大权限。`submission_unknown` 表示投递状态不确定，先按回执中的同一 sessionId 查询 DSH，不能另建任务盲重试。

所有任务须等待当前轮真正完成、结果内容返回，并读取 `result.txt` 及必要产物后，才能基于其结果开展整合、验收或其他依赖步骤。在此之前，主窗口及其他执行者只处理与该任务无依赖、文件范围不重叠的并行工作；没有可并行的工作时就等待并查询状态。不得跳过执行者返回的内容，不得依据预计结论、过程日志或尚未完成的文件推进后续步骤，也不得自行或另行派发重复调查、实现或验收同一任务。任务运行较久或暂时无新输出不构成接管理由。

DSH 不可用、未启动、模型未配置或任务失败时，回报具体阻碍。只有确认原任务不再执行，或用户明确要求中止且已完成中止后，旗舰档才可在原授权内接回分析或修复；接回前核对已有产物并明确剩余范围，避免重复工作。`needs_attention` 先处理请求或阻碍并确认任务状态，不能直接视为任务失败。不能悄悄换档、改模型或自动安装其他依赖。没有可用执行接口时如实说明。

## 并行与上下文

只在任务独立、工具允许且确有收益时并行；遵守当前并发上限。为各执行者分配互不重叠的文件，共享入口和集成修改由旗舰档串行协调。共享目录没有隔离效果，必须保留用户与其他执行者的修改。被派发的执行者只完成收到的简报，不递归重分配。

子代理使用当前工具支持的确切模型标识；优先 `fork_turns="none"` 并提供完整简报，只在必要时使用有限轮次。需要模型覆盖时不能使用完整历史 fork。

回报包含完成情况、结论、产物路径、实际验证结果、风险与待决事项。完整日志留在文件中，主窗口只读决策需要的片段。中低档执行者遇到业务判断、范围扩大、权限问题或测试失败，停止相关修改并回报旗舰档，由旗舰档决定下一步。

## 独立验收与发布

成品由未参与实现的 Astra 独立只读验收。显式 DSH 速度优先模式按上节执行。只提供成品、具体要求和必要原始材料，不附制作过程或预设结论。自检不能代替独立验收。审查者不可用时说明限制。实质问题交回修复，只复验受影响部分。

每次更新工作流都要复核新增、修正和失效的问题。先同步本地正文与索引，再把经验证、与工作流相关且能安全公开的方法整理进发布仓库的 `docs/workflow-cases.md`。按版本列明本次核对的编号，没有变更时注明原因。不要复制私人记录或原始证据。更新 .gitignore 和发布检查，核对工作树及实际暂存内容后再提交。发布须有用户授权。

最终独立检查同时包含问题回顾，无需用户再提醒。为此单独提供本次任务可核实的用户纠正、原始报错与验证回执，以及 project-corrections 入口；不传完整制作过程或制作者预设的复盘结论。审查者自行查找本次遇到的问题及实际给出的解决方法，与现有记录核对，指出需新增、更新、标记失效或仅复用的内容及其证据。缺乏证据的原因和方案标明未确定，不将推测写成已解决；没有可补录内容时明确报告。

主窗口按 project-corrections 规则将核实的结果写入完整记录并同步索引，保留问题表现、用户真实要求、最终采用的方案和验证状态。自行发现的问题注明发现来源，不能冒充用户的专门纠正。记录同步属于收尾步骤；普通案例不改写技能正文。审查者只复核本轮新增或修改的记录及受影响部分，不递归派发或重新执行整项任务。

修复实质问题后复验受影响部分。前端检查实际渲染和关键交互，文档检查最终文件。审查通过不能代替运行或产物证据。交付时说明产物、验证和剩余限制，区分本地完成、提交、推送和发布。

完成简报必须说明本轮记录变更。若新增或更新了条目，列出各自数量、编号、问题标题、此次新增的解决办法或修正内容、验证状态与链接，不能只写“已同步”。仅复用时注明复用编号；没有新增或更新时简要说明。若仍有同步受阻或待验证的条目，如实保留限制。
