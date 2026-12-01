# 部署说明

## 项目安装

在克隆目录运行安装器，`--project` 指向需要使用工作流的项目。路径可以含空格。默认预览不写文件，`--apply` 才执行。

```sh
python3 scripts/install.py --project "/absolute/my project"
python3 scripts/install.py --project "/absolute/my project" --apply
```

新项目获得四个技能、项目指令和空的纠正记录。项目已有 `AGENTS.md` 时，安装器只合并带标记的工作流与纠正记录区段，保留其他规则。已有记录不覆盖，已有 DSH 模型选择在升级时保留，显式传入 `--dsh-model` 才替换。备份位置由安装回执给出。

## 全局安装

```sh
python3 scripts/install.py --global
python3 scripts/install.py --global --apply
```

需要自定义目录时使用：

```sh
python3 scripts/install.py --global \
  --codex-home "/absolute/codex home" \
  --skills-home "/absolute/agent skills" \
  --records-root "/absolute/workflow records" --apply
```

安装保留 `config.toml` 和 `workflow.json` 中的现有配置，显式指定 `--dsh-model` 时只更新相关模型选择。已接入 Sol 与 Astra 同系列自动更新的 Codex 环境继续使用本机原有的 `resolve_models.py`。认证由宿主配置。若现有指令标记损坏或目标路径经过符号链接，安装器会停止，需先核对输出中的具体路径。安装目录由宿主实际支持的位置决定。

Codex 的全局与项目指令、技能目录约定参考 [官方自定义说明](https://developers.openai.com/codex/customization/overview)。其他 agent 可以读取同一份技能，但它们的工具、子代理入口和运行时协议需要分别适配。

## 使用宿主原生工作流

Claude Code、Antigravity 等宿主优先使用当前版本的原生入口制定计划、分派子代理、查询状态和安排审查。已有任务计划时，沿用并更新。宿主提供等效功能的步骤可省去外部命令。

宿主若支持在应用内为子代理、独立任务或独立会话选择 DeepSeek，工作流初始化时先核对凭据。缺少有效凭据时，请用户在应用的安全配置入口录入 DeepSeek API Key。通过宿主的模型供应商设置验证连接和模型，再把可用型号设为非多模态任务的快速模型。密钥只通过宿主的凭据设置或受保护的环境变量提供。DeepSeek 任务的执行、状态查询和验收均走应用内入口。凭据或模型不可用时，报告配置问题，待该路径就绪再派发。

初始化时核对宿主是否支持为单个任务选择模型，并验证所需工具和权限。速度优先任务通过所选路径启动独立只读验收。

## 配置 DSH 与派发

工作流按模型档位分工，模型名只是参考实现。旗舰档（`gpt-6.1-sol`、Claude Opus、Gemini 4 等）负责需求与验收标准、任务分解、前端设计和关键决策；中等复杂度、边界明确、要求快速处理的非多模态任务交给 DeepSeek；简单、重复、可独立核验的快速任务交给低端档（`gpt-6-luna` 固定 `max` 并启用 Fast、Claude Haiku 等）；原生中坚子代理（`gpt-6.1-terra`）可选；攻坚档用于旗舰档明确无法解决的十分复杂问题，尽量少用。DeepSeek 快速模型和低端档限于非多模态任务。

外部宿主缺少应用内 DeepSeek 调用能力时，可使用 DSH Bridge。先启动 DSH Desktop，再运行已安装技能的 `scripts/dispatch.py discover`。从结果中选取实际启用模型的 `selectionId`，通过 `--dsh-model` 保存，或在每次派发时显式传入。

下面示例从已安装项目根目录运行：

```sh
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py submit \
  --backend dsh --cwd "/absolute/project" --task-title "有界子任务" \
  --brief-file "/absolute/brief.txt" --sandbox workspace-write --dsh-model "<selectionId>"
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py status \
  --job-file "/absolute/project/.workflow-runs/cw-.../job.json"
```

等待同一任务真正完成，读取 `result.txt` 和必要产物后再开展依赖工作。`idle` 不表示完成，`needs_attention` 不表示失败，投递状态不确定时先查同一会话。等待期间只处理无依赖且文件不重叠的工作。

低端档优先使用宿主入口。需要外部派发时，可用 `--backend luna` 调用 Codex 的低端档。该入口会核实服务端接受指定模型、`max` 和 Fast 后才开始任务。原生中坚子代理和攻坚档走宿主的原生子代理入口。

任务已经在 DSH 会话里发起时，省去 `scripts/dispatch.py` 的跨进程派发，直接用当前会话的原生子代理分派有界子任务。原本给低端档的简单快速任务合并到 DeepSeek 处理；其他宿主没有可用低端档时可合并到选定的 DeepSeek 路径。DSH 任务需要跨进程回执、状态查询或给其他宿主留验收记录时可用派发脚本。

已选择 DSH Bridge 的非多模态速度优先任务用 `--speed-priority` 派发，验收阶段加 `--phase review` 并保持只读：

```sh
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py submit --speed-priority --phase execute --cwd "/absolute/project" --task-title "速度优先执行" --brief-file "/absolute/execute-brief.txt" --sandbox workspace-write
python3 .agents/skills/codex-tiered-workflow/scripts/dispatch.py submit --speed-priority --phase review --cwd "/absolute/project" --task-title "DSH 独立验收" --brief-file "/absolute/review-brief.txt" --sandbox read-only
```

成品由未参与实现的另一个 DSH 会话或独立 DSH 子代理只读验收。DSH 内发起的同类任务直接在会话内完成，不再绕回派发脚本。

DSH 技能共享是独立的可选步骤，按 [适配器说明](../tools/dsh-codex-import/README.md) 生成本机清单并安装。清单含本机绝对路径，保持在本地。

## 交付和更新

更新前先拉取目标版本，再运行 `python3 scripts/check.py`。安装器支持重复运行；检查预览后再安装，保留备份和回执。脚本不会删除目标额外文件。

独立审查应只收到成品、具体要求及必要原始问题证据。审查者需核对实际文件和运行结果；有视觉成品时还需检查实际渲染。修复后复验受影响部分，最后分别报告本地完成、Git 提交、推送和发布状态。
