# Codex 与 DSH 工作流

派发器位于 [分层工作流脚本目录](../../.agents/skills/codex-tiered-workflow/scripts/)。配置、安装及完整示例见[部署说明](../../docs/deployment.md)。

简单重复和速度优先的文本任务使用 DSH，优先选择官方 DeepSeek V4.1 Flash。只传获准共享的必要材料。每轮先用 `resume` 查询原会话，收到完整结果并核对产物后再用 `accept` 确认。成品由独立 Astra high 或 Sol xhigh 只读验收。

运行 `python3 scripts/check.py` 验证派发规则和安装行为。离线测试使用模拟服务，真实派发还需要本机能访问相应的 DSH Bridge。
