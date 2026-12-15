# Agent Workflows

[![CI](https://github.com/Fischer1120/agent-workflows/actions/workflows/validate.yml/badge.svg)](https://github.com/Fischer1120/agent-workflows/actions/workflows/validate.yml)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](#环境要求)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

日常工作留在主窗口。稳定版更新后，工作流可以在 Astra 和 Sol 之间切换。Terra 操作电脑，Astra 判断多模态内容，DSH 处理简单重复或速度优先的文本任务。

[快速开始](#快速开始) · [工作流](#工作流) · [技能与组件](#技能与组件) · [排错案例](docs/workflow-cases.md) · [验证](#验证)

## 快速开始

需要 Python 3.10+ 和 Git。先克隆仓库，再预览目标项目的安装计划：

```sh
git clone https://github.com/Fischer1120/agent-workflows.git
cd agent-workflows

python3 scripts/install.py --project "/absolute/project"
```

核对输出路径后执行安装：

```sh
python3 scripts/install.py --project "/absolute/project" --apply
```

安装器会写入项目的 `.agents/skills`、`AGENTS.md` 和 `docs/corrections`。已有 `AGENTS.md` 只合并工作流与纠正记录区段，其他规则和已有记录保持原样；变更文件的备份位置会写入回执。安装完成后，在宿主中重新加载目标项目。

### 全局安装

```sh
python3 scripts/install.py --global
python3 scripts/install.py --global --apply
```

默认位置：

| 内容 | 路径 |
| --- | --- |
| 核心技能 | `~/.agents/skills` |
| 全局指令 | `~/.codex/AGENTS.md` |
| 纠正记录 | `~/.codex/agent-workflows/docs/corrections` |

使用 `--codex-home`、`--skills-home` 和 `--records-root` 可以调整位置。完整参数与升级方式见 [部署说明](docs/deployment.md)。

### 交给 agent 部署

也可以将下面的任务交给支持本地文件和命令执行的 agent：

```text
将 https://github.com/Fischer1120/agent-workflows 的核心工作流安装到当前项目。
先阅读 README.md、AGENTS.md 和 docs/deployment.md，在当前授权范围内预览并安装。
保留已有指令和纠正记录，检查安装路径、技能资源和备份；完成后报告实际验证结果。
```

## 工作流

| 工作 | 自动方案 | 执行条件 |
| --- | --- | --- |
| 日常工作和默认子代理 | Astra medium 或 Sol xhigh | Astra 领先时用 Astra，Sol 追平或超过时用 Sol |
| 电脑操控 | Terra | 在原生入口识别界面并操作电脑 |
| 多模态 | Astra | 直接查看图片、音视频和渲染成品，按复杂度调整强度 |
| 攻坚 | Astra xhigh 或更高 | 复杂架构决策、高风险判断、疑难排查 |
| 简单重复或速度优先 | DSH | 只传允许共享的文本材料，优先官方 DeepSeek V4.1 Flash |
| 独立验收 | Astra high 或 Sol xhigh | 只读，未参与实现。多模态验收用 Astra high |

同一模型的工作沿用主窗口。仅在需要切换模型或独立验收时另开子代理。混合任务分步处理，例如 Terra 操作软件并取得截图，Astra 核对截图里的成品。

### 每轮先查 DSH 回执

在项目根目录执行以下命令。全局安装时将目录替换为已安装的技能路径。

```sh
wf=.agents/skills/codex-tiered-workflow/scripts
python3 "$wf/dispatch.py" resume --cwd "$PWD"
python3 "$wf/resolve_models.py"
python3 "$wf/dispatch.py" route
```

未收到同轮完整答复时继续查询原任务。读完结果并核对产物后确认收件，再继续后续工作。手动切换方案、回执确认和官方渠道选择见[部署说明](docs/deployment.md)。

### 从 GitHub 更新

在仓库运行 `git pull --ff-only`，再按原安装范围预览并执行安装。成功升级后，安装器会在 JSON 开头返回一段 `update_summary`。由助手操作时，助手会在当前对话告知本次变化。首次安装、预览和重复安装同一版本不会触发升级通知。

## 技能与组件

默认安装 **4 个核心技能**；另有 **15 个可选开发流程技能**。

| 组件 | 说明 |
| --- | --- |
| [codex-tiered-workflow](.agents/skills/codex-tiered-workflow/SKILL.md) | 分工、派发、等待、整合与独立验收 |
| [project-corrections](.agents/skills/project-corrections/SKILL.md) | 查询和维护可复用的问题记录 |
| [humanizer-zh](.agents/skills/humanizer-zh/SKILL.md) | 中文文档的语言规范与润色 |
| [humanizer](.agents/skills/humanizer/SKILL.md) | 英文文档的语言规范与润色 |
| [Superpowers 7.0.1](optional/README.md) | 需求讨论、计划、TDD、排错、审查等 15 个技能，默认不启用 |
| [DSH 技能共享适配器](tools/dsh-codex-import/README.md) | 让 DSH 读取原技能正文和资源目录，可选安装 |

全局和项目的 [AGENTS.md 模板](templates) 随包提供。完整导出范围与源入口对应关系见 [导出清单](docs/export-inventory.md)。

## 环境要求

| 能力 | 前置条件 |
| --- | --- |
| 安装技能、运行离线检查 | Python 3.10+ |
| 调用 Codex app-server | 已登录的 Codex CLI，以及对应模型、推理强度和 Fast 权限 |
| 执行 DSH 任务 | 已运行且可访问的 DSH Desktop Bridge |
| 派发原生子代理 | 宿主提供原生子代理入口，并能指定实际模型标识 |
| DSH 技能共享与 Node 测试 | Node.js 和 DSH Desktop 随附依赖 |

全局默认模型同步需要 Python 3.11+。安装技能不会授予模型权限或迁移登录状态。

DSH 适配器的默认应用路径面向 macOS，其他安装位置可通过环境变量配置。其他 agent 可以复用技能和指令；派发脚本、工具入口与权限机制仍需按宿主适配。

## 文档

| 文档 | 内容 |
| --- | --- |
| [部署说明](docs/deployment.md) | 项目、全局安装，模型选择与派发示例 |
| [项目指令](AGENTS.md) · [全局模板](templates/global.AGENTS.md) | 协作、文档与验收要求 |
| [技能清单](bundle.json) · [导出对应关系](docs/export-inventory.md) | 供 agent 读取的入口与迁移范围 |
| [纠正记录](docs/corrections/index.md) · [排错案例](docs/workflow-cases.md) | 维护格式与脱敏经验 |
| [验证说明](docs/validation.md) | 实际测试结果、审查修复与验证边界 |
| [依赖与来源](docs/dependencies.md) · [变更记录](CHANGELOG.md) | 上游组件与版本变化 |

## 验证

```sh
python3 scripts/check.py
```

检查涵盖公开文件扫描、版本与排错案例核对、技能包校验和 Python 回归测试。已安装 DSH 依赖时，还可运行 **26 项 Node 测试**：

```sh
node --test tools/dsh-codex-import/test_provider.mjs \
  tools/dsh-codex-import/test_build_manifest.mjs \
  tools/dsh-codex-import/test_verify.mjs
```

这些测试覆盖安装和派发规则。真实模型任务仍需使用目标机器的账户单独验证；具体检查结果见 [验证说明](docs/validation.md)。

## 隐私与导出范围

公开包保留规则、代码、模板和可复用案例。本机认证、Bridge endpoint、运行简报、个人模型目录快照及无关私人项目历史未随包发布。

每次更新在 [排错案例](docs/workflow-cases.md) 中登记版本和脱敏后的修复方法。无新增时也写明核对结果。本地完整记录与证据不得写入发布包的两个空模板。提交前运行 `python3 scripts/check.py --staged`，直接检查 Git 暂存内容。任何提交仍需人工核对公开范围。

生成的 DSH `manifest.json` 含本机绝对路径，日志和回执也可能包含任务材料；它们已加入 `.gitignore`，应保留在本地。其他领域技能与插件的取舍见 [依赖与来源](docs/dependencies.md)。

## 参与贡献

欢迎通过 [Issues](https://github.com/Fischer1120/agent-workflows/issues) 报告问题，或提交 Pull Request。问题报告请附运行环境、复现步骤、脱敏后的错误和预期行为；涉及安装器的改动应附回归测试，并保留现有文件、权限与独立验收规则。

## 许可证

本项目使用 [MIT License](LICENSE)。Humanizer、Humanizer-zh 和 Superpowers 保留各自的上游许可证及署名，见 [第三方说明](THIRD_PARTY_NOTICES.md)。本项目不是 OpenAI 或 DeepSeek 官方发行物。

README 的组织方式参考了 [uv](https://github.com/astral-sh/uv/blob/main/README.md) 的简洁介绍与命令示例，以及 [Anthropic Skills](https://github.com/anthropics/skills/blob/main/README.md) 的技能说明方式。
