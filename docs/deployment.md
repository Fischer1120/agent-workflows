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

日常工作留在主窗口。只有切换模型和独立验收才创建子代理。Terra 负责识别屏幕并交互，Astra 负责判断图片、音视频和渲染结果。混合任务按操作与判断分开。普通多模态任务使用 medium 或 high，攻坚用 Astra xhigh 或更高。文本派发器遇到原生任务会停止并提示相应型号。

### 自动与手动切换

在已安装项目根目录执行，或将 `wf` 指向全局技能的 scripts 目录。

```sh
wf=.agents/skills/codex-tiered-workflow/scripts
python3 "$wf/resolve_models.py"
python3 "$wf/dispatch.py" route --computer-use
python3 "$wf/dispatch.py" route --multimodal --effort high
python3 "$wf/dispatch.py" route --challenge
python3 "$wf/dispatch.py" route --phase review
```

`resolve_models.py` 查询实时目录，`route` 使用最近保存的配置。自动模式按可见稳定版本的数字比较，排除隐藏版和预览版。Astra 领先时，主窗口和默认子代理使用 Astra medium，独立验收使用 Astra high。Sol 追平或超过时，两项日常默认值和独立验收都改用 Sol xhigh。多模态验收始终由独立 Astra high 查看原件。Terra 保持指定版本。可在本地配置中用 `"pinned_models": {"astra": "gpt-6.3-astra"}` 固定系列内的版本。目录缺项、非预期降级或配置不受支持时停止写入。

```sh
python3 "$wf/resolve_models.py" --profile sol
python3 "$wf/resolve_models.py" --profile auto --apply-workflow
```

第一条只预览。第二条保存自动模式到相邻的 `workflow.json`。手动固定方案时把 auto 改为 astra 或 sol。授权的可信全局安装可用 Python 3.11+ 执行下列命令，更新 `CODEX_HOME` 下的型号与强度默认值，保留速度设置和其他配置。仅在首次切回官方自动选择时加 `--prefer-official`，它会清除工作流内原有的 DSH 供应商和型号固定值。

```sh
python3 "$wf/resolve_models.py" --profile auto --apply-defaults
```

### DSH 派发与回执

每轮开始或恢复时先查原项目的回执。运行中、待授权、投递不明、暂时离线或正文迟到时只查询原会话。已有任务未核对时，重复提交会返回 `pending`。待处理任务仅允许推进互不依赖且范围不重叠的工作。

```sh
python3 "$wf/dispatch.py" resume --cwd "$PWD"
python3 "$wf/dispatch.py" status --job-file "$job"
python3 "$wf/dispatch.py" accept --job-file "$job" --sha256 "$digest"
```

`job` 是原回执里的 `job_file`。只有拿到当前轮完成事件并读完非空 `result.txt`、核对产物后，才用回执的 `result_sha256` 作为 `digest` 确认。确认绑定任务、轮次和内容，文件变动后重新核对。早期自定义回执位置要带原 `--runs-dir`。新任务在默认目录登记自定义回执位置。旧版回执缺少可核对的同轮完成证据时须人工核实，不能直接当成已验收。

```sh
python3 "$wf/dispatch.py" discover
python3 "$wf/dispatch.py" submit --simple --cwd "$PWD" --task-title "核对清单" --brief-file "$brief"
```

`brief` 指向已获授权的简报。速度优先时用 `--speed-priority`。DSH 默认选择官方 DeepSeek V4.1 Flash，目标 v4.1f1214，暂兼容 1017。目录只有系列名时记录实际标识，无法据此确认后端构建。官方不可用时先报告，只有经授权的本地固定值或显式 `--dsh-model` 才改走其他渠道。凭据留在宿主安全设置中，工作流不修改 DSH 桌面应用的其他会话。

`--phase review` 创建独立只读验收会话，速度标记不会让 DSH 自验。文本任务仅在切换模型时用 `--backend astra` 或 `--backend sol`，实际主窗口与配置不同时传 `--current-model`。可选的 [DSH 技能共享适配器](../tools/dsh-codex-import/README.md) 使用本机生成的清单。

### 从 GitHub 升级

在克隆目录运行 `git pull --ff-only`，沿用原项目或全局范围预览，再用 `--apply` 安装。成功升级时将安装器的 `update_summary` 作为一段简短的对话消息发给用户。只拉取了源码时根据提交差异和变更记录说明更新范围，不能宣称已安装。不要重复通知，也不要通过邮件等外部渠道发送。

## 交付和更新

每次更新先核对本地问题库和上一版之后的变化。将与工作流有关的已验证方法脱敏后写入 [排错案例](workflow-cases.md)，用 `## 版本号 一览` 作为标题，按版本列出编号，保留旧条目。没有可公开的新案例时记录核对结果。同步 `VERSION`、`bundle.json` 和 `CHANGELOG.md`。检查本地私有材料和新产生的文件类型，必要时补充 `.gitignore` 和检查规则。保持两个公开记录模板为空。

先运行 `python3 scripts/check.py`，逐项暂存确认可公开的文件，再运行 `git diff --cached --check` 和 `python3 scripts/check.py --staged`。检查实际差异，尤其是凭据、个人路径、日志、回执和新二进制文件。自动扫描不能替代人工检查。未经授权不推送或发布。
