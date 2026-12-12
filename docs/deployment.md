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

安装器不改 `config.toml`。旧工作流若仍使用成对的 Sol 6.1 或 6.2 默认值且未配置新档位或固定版本，升级时会把协调和审查改为 Astra，并补齐 Sol 和 Terra。自定义审查模型、已有 DSH 选择和额外字段会保留。部署前核对预览，保留备份。已启动的会话不会被切换。全局重装仅保留指向同一已安装脚本的标准自动同步命令。路径更换或项目级重装时，若原托管区段含写入选项，预览会提示恢复只读查询。自定义同步规则请放在托管区段外。

## 使用宿主原生工作流

优先沿用宿主计划、原生子代理和状态查询。普通子代理默认选 Sol，主窗口、关键决策和独立审查选 Astra。Terra 处理需要快速反馈的任务。简单重复的步骤用 Luna。先确认输入模态、工具和权限，多模态任务及其验收须在能查看原件的原生入口完成。

### 核对和同步型号

以下示例在已安装项目根目录运行。全局安装时将 `wf` 改为实际技能的 scripts 目录。默认只读。Astra 与 Sol 按数字比较目录中可见的稳定版本，Terra 和 Luna 保留现有指定版本。目录缺项、版本倒退或权限不足时停止更新。固定版本可以在本机 `workflow.json` 中设置 `"pinned_models": {"astra": "gpt-6.3-astra", "sol": "gpt-6.2-sol"}`，再运行同步命令。也可只固定一个系列。

```sh
wf=.agents/skills/codex-tiered-workflow/scripts
python3 "$wf/resolve_models.py"
python3 "$wf/resolve_models.py" --apply-workflow
```

只有在用户明确授权的可信安装中才启用全局同步。使用 Python 3.11+ 和实际的 `CODEX_HOME`，缺省为 `~/.codex`。全局同步更新已有 Astra 主模型、已有 Sol 默认子代理和相邻工作流配置。仅在首次明确从 Sol 主模型切到 Astra 时追加 `--migrate-sol`。自定义供应商和不匹配的主模型会阻止写入。不要从未核验的项目运行全局写入命令。

```sh
python3 "$wf/resolve_models.py" --apply-defaults
```

同步前在目标旁保存私有备份，后续替换失败时尝试恢复本次已改的文件。断电或回滚时再次失去权限须人工核对备份。启用定期同步的环境可在任务开始时运行上述命令。临时指定型号时跳过自动更新，并查验运行时是否支持。

### 脚本派发

以下命令为相互独立的示例。在简报中写清输入、授权范围、产物和验收要求。默认只读，确需写入时显式添加 `--sandbox workspace-write`。审查使用新的只读会话，只提供成品和必要原始材料。

```sh
python3 "$wf/dispatch.py" submit --backend sol --task-title "模块实现" --brief-file "/absolute/task.txt" --sandbox workspace-write
python3 "$wf/dispatch.py" submit --speed-priority --task-title "快速定位" --brief-file "/absolute/fast.txt"
python3 "$wf/dispatch.py" submit --backend luna --task-title "固定规则核对" --brief-file "/absolute/simple.txt"
python3 "$wf/dispatch.py" status --job-file "/absolute/project/.workflow-runs/cw-.../job.json"
python3 "$wf/dispatch.py" submit --phase review --task-title "独立验收" --brief-file "/absolute/review.txt"
```

`--speed-priority` 默认执行 Terra。独立审查默认 Astra，即使同时指定速度优先也一样。交给脚本的任务只支持文本，带 `--multimodal` 会在创建任务前停止。核对同一任务的终态并读取非空的 `result.txt` 后，再推进依赖工作。等待期间只做不重叠的独立工作。`needs_attention` 需要核对原因，`submission_unknown` 须先查询原会话，不要重复提交。

### 可选的 DeepSeek 和 DSH

仅在用户选择且允许共享必要材料时使用。支持应用内 DeepSeek 的宿主通过安全设置管理凭据并使用原生入口。缺少直连能力时，可启动 DSH Desktop 并运行下列命令。保持同一真实项目目录，不把凭据、个人目录或实时选择写回发布仓库。

```sh
python3 "$wf/dispatch.py" discover
python3 "$wf/dispatch.py" submit --backend dsh --dsh-model "<selectionId>" --task-title "有界任务" --brief-file "/absolute/task.txt"
```

仅明确选择 DSH 速度优先流程时，执行和验收都加 `--backend dsh --speed-priority`，验收另加 `--phase review --sandbox read-only`。新建独立会话，核对当前轮结束和实际回答。普通 DSH 任务默认交给 Astra 验收。可选的 [DSH 技能共享适配器](../tools/dsh-codex-import/README.md) 使用本机生成的清单。

## 交付和更新

每次更新先核对本地问题库和上一版之后的变化。将与工作流有关的已验证方法脱敏后写入 [排错案例](workflow-cases.md)，用 `## 版本号 一览` 作为标题，按版本列出编号，保留旧条目。没有可公开的新案例时记录核对结果。同步 `VERSION`、`bundle.json` 和 `CHANGELOG.md`。检查本地私有材料和新产生的文件类型，必要时补充 `.gitignore` 和检查规则。保持两个公开记录模板为空。

先运行 `python3 scripts/check.py`，逐项暂存确认可公开的文件，再运行 `git diff --cached --check` 和 `python3 scripts/check.py --staged`。检查实际差异，尤其是凭据、个人路径、日志、回执和新二进制文件。自动扫描不能替代人工检查。未经授权不推送或发布。
