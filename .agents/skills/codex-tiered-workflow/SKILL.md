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

## 每轮先收取 DSH 成果

主窗口每轮开始时先运行下方的 `resume`，包括用户要求继续、压缩上下文和重启后恢复。沿用原项目根目录。若早期任务指定过其他回执根目录，同时带上原 `--runs-dir`。新任务会在项目的 `.workflow-runs` 下登记自定义回执位置。查到多个待处理项时逐项核对。子代理只执行简报，不参与主窗口收件，也不再分派。

1. `running`、`submitting`、`submission_unknown` 或连接中断时，只用原 `job_file` 和 sessionId 继续查询。只有 idle、过程输出、部分文件或长时间无消息都不能证明已完成。待授权时处理原请求，不扩大权限。
2. DSH 的同一轮须有匹配的 turn.start 和 turn.end，结果为 done，且返回非空正文。缺正文的终态继续查同一轮，不能据此重做。出现不同会话或轮次时先核实原任务。Codex 也须有当前轮完成通知和实际结果。
3. 读取完整的 `result.txt`，确认对应的任务、产物和验证证据。预览可能截断。用回执的 `result_sha256` 执行 `accept`，只确认已经核对的那份内容。确认收件不代表成品通过独立验收。发现缺项时保留已完成部分，只处理剩余范围。
4. 回执未确认时，派发器返回 `pending` 并列出原任务。不要更换标题、项目路径或另开会话重发。只做不依赖结果且文件范围不重叠的工作。没有独立工作时等待并查询。终止或失败须有明确证据，接回前核对已有产物。

## 选用模型

日常工作留在当前主窗口。**只有需要切换模型或独立验收时才新开子代理**。调强度、分步骤或追求并行本身都不需要另开上下文。使用宿主原生计划和工具。需要切换时先查确切型号、模态、工具、权限与并发上限。只能传必要简报和获授权的输入，保留用户改动，不能扩大权限。无法满足要求时说明限制。

| 工作 | 选择 |
| --- | --- |
| 日常工作和默认子代理 | Astra（`gpt-6.3-astra`）medium 或 Sol（`gpt-6.2-sol`）xhigh，随当前方案 |
| 攻坚 | 复杂架构决策、关键权限判断、反复失败的疑难排查由 Astra xhigh 处理，必要时用宿主已支持的更高强度 |
| 电脑操控 | 需要识别屏幕并点击、输入、拖动、操作浏览器或桌面应用时，强制使用具备交互工具的原生 Terra（`gpt-6.1-terra`） |
| 多模态 | 图片、音视频、截图内容、扫描件和渲染检查强制原生 Astra。常规 medium，复杂 high，攻坚 xhigh 或更高 |
| 简单重复或速度优先 | 文本任务交 DSH，替代 Luna。核实可共享范围，不传凭据 |
| 独立验收 | 由未参与实现的 Astra high 或 Sol xhigh 只读验收，跟随当前日常方案。涉及视觉或音视频证据时必须由独立 Astra high 查看原件 |

界面截图用于决定下一步操作时交 Terra。截图作为需要解读的素材时交 Astra。混合任务按操作与判断拆开，不能让文字转述代替原件。速度优先不能覆盖电脑操作、素材判断、攻坚或独立验收的要求。

`resolve_models.py` 按数值比较可见的稳定版本，排除隐藏版和预览版，优先遵守 `pinned_models`。默认 `--profile auto`，Sol 追平或超过 Astra 时选 Sol，Astra 领先时选 Astra。`--profile astra` 或 `--profile sol` 可手动固定方案。只读查询不改变默认值。仅在授权的可信安装中用 `--apply-workflow` 保存工作流或用 `--apply-defaults` 同步主窗口和默认子代理的型号及强度。已启动的会话不随配置切换。缺目录、型号或权限时保留原设置并报告。

## 派发与收件

在技能的 scripts 目录可用 `route` 预览选择，`--computer-use`、`--multimodal` 和 `--challenge` 分别标记交互、素材判断和攻坚。文本派发器不能传递图像或控制界面，遇到前两种标记会要求使用相应的原生入口。它不识别简报语义，主窗口须先分类。默认只读。需要切换文本执行者时用 `--backend`，当前会话与默认型号不一致时传 `--current-model`。完整参数见 `python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py --help`。

```sh
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py resume --cwd "/absolute/project"
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py status --job-file "/absolute/project/.workflow-runs/cw-.../job.json"
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py accept --job-file "/absolute/project/.workflow-runs/cw-.../job.json" --sha256 "<result_sha256>"
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py submit --simple --cwd "/absolute/project" --task-title "逐项核对" --brief-file "/absolute/simple.txt"
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py submit --phase review --cwd "/absolute/project" --task-title "独立验收" --brief-file "/absolute/review.txt" --sandbox read-only
```

`--speed-priority` 与 `--simple` 均使用 DSH。先用 `discover` 核对实时目录。官方 DeepSeek V4.1 Flash 优先，目标为 v4.1f1214，暂兼容 1017。按目录实际标识选择。只有系列名时如实报告，不把别名当成已验证的后端构建号。已有的明确模型选择优先，切回官方自动选择可在授权同步时加 `--prefer-official`。官方不可用时先报告，未经授权不改走其他供应商。凭据只留在宿主安全设置中。

需要另开子代理时使用确切的模型和强度，优先 `fork_turns="none"`。简报只给目标、必要输入、允许修改的范围、约束、验收方法和回报格式，并附问题库入口与相关编号。共享文件由主窗口串行协调。子代理只回传结论、产物路径、验证证据、风险和待决事项。主窗口串行维护问题库。

## 独立验收与发布

只提供最终文件、具体要求和必要原始材料，不附制作过程或预设结论。自检不能替代独立验收。审查者不可用时说明限制。实质问题交回修复，只复验受影响部分。

用户从 GitHub 更新工作流后，确认实际更新成功，主动在当前对话发送一段本次版本的更新摘要。安装器返回 `update_summary` 时直接采用。若只更新了仓库，核对更新前后提交与变更记录，说明源码和已安装版本的区别。同一次更新只告知一次，预览、失败或没有变化时不发成功摘要。无需向外部联系人发送。

每次更新工作流都要复核新增、修正和失效的问题。先同步本地正文与索引，再把经验证、与工作流相关且能安全公开的方法整理进发布仓库的 `docs/workflow-cases.md`。按版本列明本次核对的编号，没有变更时注明原因。不要复制私人记录或原始证据。更新 .gitignore 和发布检查，核对工作树及实际暂存内容后再提交。发布须有用户授权。

最终独立检查同时包含问题回顾，无需用户再提醒。为此单独提供本次任务可核实的用户纠正、原始报错与验证回执，以及 project-corrections 入口；不传完整制作过程或制作者预设的复盘结论。审查者自行查找本次遇到的问题及实际给出的解决方法，与现有记录核对，指出需新增、更新、标记失效或仅复用的内容及其证据。缺乏证据的原因和方案标明未确定，不将推测写成已解决；没有可补录内容时明确报告。

主窗口按 project-corrections 规则将核实的结果写入完整记录并同步索引，保留问题表现、用户真实要求、最终采用的方案和验证状态。自行发现的问题注明发现来源，不能冒充用户的专门纠正。记录同步属于收尾步骤；普通案例不改写技能正文。审查者只复核本轮新增或修改的记录及受影响部分，不递归派发或重新执行整项任务。

修复实质问题后复验受影响部分。前端检查实际渲染和关键交互，文档检查最终文件。审查通过不能代替运行或产物证据。交付时说明产物、验证和剩余限制，区分本地完成、提交、推送和发布。

完成简报必须说明本轮记录变更。若新增或更新了条目，列出各自数量、编号、问题标题、此次新增的解决办法或修正内容、验证状态与链接，不能只写“已同步”。仅复用时注明复用编号；没有新增或更新时简要说明。若仍有同步受阻或待验证的条目，如实保留限制。
