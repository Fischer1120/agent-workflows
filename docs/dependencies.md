# 依赖与来源

导出快照日期为 2026 年 12 月 15 日。分层协作技能、纠正记录技能、AGENTS.md 以及 DSH 和 Codex 派发脚本来自本机当前工作流。公开版按档位抽象重写分工说明，只替换模型名、路径和发布信息，保留权限、模态与验收要求。

`humanizer` 和 `humanizer-zh` 是 AGENTS.md 直接引用的文风依赖，随仓库一起提供，保留各自 MIT License。上游说明和参考资料放在技能目录中，可能包含适用于上游独立仓库的发布指令；本工作流的部署方式以本仓库说明为准。

Superpowers 7.0.1 的 15 个开发流程技能作为可选插件快照收录在 `optional/superpowers`，保留原目录和 MIT License，默认不启用。OpenAI Docs、文档、表格、演示、浏览器、Cloudflare、OKX 等领域技能未批量复制。需要这些能力的任务，应在目标宿主安装相应技能或插件。插件专属工具、OAuth、MCP、模型订阅和登录状态无法靠复制 SKILL.md 部署。

Python 3.10+ 支持核心安装及派发脚本。DSH 共享适配器使用 Node.js 和 Desktop 随附的技能服务；应用位置与版本以目标机器为准。参考型号为 Astra 6.3、Sol 6.2、Terra 6.1，简单重复和速度优先的文本任务使用 DSH 官方 Flash。全局 TOML 同步需要 Python 3.11+。运行时必须能使用所选型号和必要工具。

本仓库不是 OpenAI 或 DeepSeek 官方发行物。账户和权限仍由部署者自己的运行时管理。
