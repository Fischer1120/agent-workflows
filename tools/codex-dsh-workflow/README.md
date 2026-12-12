# Codex 与 DSH 工作流

公开版把可执行文件统一放在仓库根目录的 `.agents/skills/codex-tiered-workflow/scripts`。技能入口见 [SKILL.md](../../.agents/skills/codex-tiered-workflow/SKILL.md)，安装器为 `scripts/install.py`，支持项目和全局部署。

本页适用于使用 DSH Bridge 的宿主。Bridge 仅供缺少应用内 DeepSeek 调用能力的外部宿主使用。支持直连的宿主按 [部署说明](../../docs/deployment.md#使用宿主原生工作流) 初始化应用内 DeepSeek。

四档默认流程不需要 DSH。明确选择 Bridge 时，传入 `--backend dsh`，只处理允许共享的非多模态任务。选择 DSH 路径的速度优先任务由未参与实现的独立 DSH 会话或子代理只读验收。任务已经在 DSH 会话里发起时，用当前会话的原生子代理分派有界子任务。DSH 任务需要跨进程回执或状态查询时，可使用 `scripts/dispatch.py`。

派发和等待规则见 [部署说明](../../docs/deployment.md)。只有收到当前轮的真实结束状态并读取结果和必要产物后，才推进依赖步骤。权限、业务含义和模型可用性均以实际环境为准。

运行 `python3 scripts/check.py` 验证派发规则和安装行为。DSH 原生 Bridge 与Codex app-server 的离线测试在 `tests/workflow`，真实运行还需本机的相应服务和权限。
