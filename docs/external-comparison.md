# 外部系统对照 · 架构证据与性能基线可行性

截至阶段十一，外部同题实跑数为零。SWE-agent 与 SWE-bench 是本次事后比较。Aider 和 OpenHands 的检索与停滞机制在阶段三、五已有调研记录。下表描述所引版本或文档中的能力；各项目可更换工具和执行后端。

| 维度 | ReliableFix | SWE-agent | OpenHands | Aider |
|---|---|---|---|---|
| 定位 | 固定 Python 缺陷及独立验收 | 自主处理仓库 issue | 通用软件开发 Agent 平台及 SDK | 与开发者协作修改仓库 |
| 循环 | 每步一个动作，Workflow 决定终态 | step 调用 forward_with_handling，保存历史与轨迹 | Conversation 驱动 Agent、工具与事件 | 用户任务、模型编辑、应用或反馈后继续 |
| 工具 | 搜索、读取、精确替换、提交 | 可配置 ACI 工具与命令环境 | 可注册执行器、终端、文件等工具 | 通过编辑格式修改文件，支持测试和 lint |
| 定位 | 词面或 Python 定义检索 | 可用仓库浏览与搜索工具 | 取决于工具集，历史版本有目录及文件搜索 | Repo Map 提取定义、引用，按文件图排序 |
| 上下文 | 可选版本化证据与历史视图 | 模板和历史处理器 | 会话事件和可选 condenser | 当前聊天文件与预算内仓库地图 |
| 工作区 | 授权 Git blob，内存单写 | 环境中的仓库检出 | 本地或远程工作区 | Git 工作树与提交 |
| 隔离 | 禁网容器运行候选，控制侧持有期望 | 可部署隔离执行后端，命令范围随配置变化 | 隔离取决于选择的工作区与运行环境 | 通常继承本地进程权限，可另在容器运行 |
| 错误恢复 | 结构化拒绝，可选有界干预 | 格式及命令错误由处理循环反馈 | SDK 可识别重复动作、错误观察与交替行为 | 编辑应用或检查失败可以反馈给模型 |
| 验收 | 绑定候选摘要、外部 pytest、非空改动 | submission 可交外部评测器 | 最终验收由任务或外部评测定义 | 可运行用户测试，独立验收需外接 |
| 轨迹 | 逐步请求、预算、工具、补丁与证据 | trajectory、模型统计、提交与退出状态 | 事件记录与可观测接口 | 聊天和 Git 编辑历史，可另采集请求证据 |
| 部署 | 本地 CLI、Git、Docker | 模型配置、工具包和执行环境 | SDK 可独立用，远程服务增加部署环节 | CLI、Git 和模型后端 |
| 任务范围 | 小型授权 Python 源集、JSON 行为验收 | 多种仓库修复、需要环境命令的任务 | 开放式开发与跨工具任务 | 人机协作、多语言文件修改 |

**ACI 和权限。** SWE-agent 通过工具接口定义模型能观察什么、能怎样行动。ReliableFix 同样把工具输出当作下一轮观察；封闭路径集合和唯一匹配替换使越权与编辑失败可分开计数。代价是模型不能自行执行项目测试或安装依赖。固定版本 step 会记录模型统计、submission 和 exit_status；这些字段本身不能证明问题已修复。[SWE-agent: Agent-Computer Interfaces Enable Automated Software Engineering](https://arxiv.org/abs/2405.15793) · [v1.1.0 agents.py，step 与 forward_with_handling](https://github.com/SWE-agent/SWE-agent/blob/v1.1.0/sweagent/agent/agents.py#L1115)

**图与索引。** RepoMap.get_ranked_tags 聚合跨文件定义和引用；get_ranked_tags_map_uncached 用 Token 预算选择可放入初始上下文的结构。ReliableFix 在模型发出 search 后按当前文件版本补回匹配定义，将剩余名额留给词面结果。实现成本更低，缺少动态派发和调用关系解释。[Aider v0.86.1 repomap.py](https://github.com/Aider-AI/aider/blob/v0.86.1/aider/repomap.py#L322) · [官方 Repo Map 说明](https://aider.chat/docs/repomap.html)

**停滞与独立验证。** OpenHands SDK 的 StuckDetector 可通过工具调用身份关联观察；ReliableFix 的 JSON 格式错误甚至没有合法工具调用，因此用运行步数关联原文与错误指纹，成功动作可清除局部连续失败。此处固定源码沿用阶段三记录，本轮 GitHub 网页返回 503，另核对了官方 SDK 架构。SWE-bench 是独立任务集及评测程序，按 instance 接收预测补丁并在对应环境运行项目测试。ReliableFix 的 verifier.verify 在单任务 Workflow 内重建候选、逐例取得实际 JSON 并向控制侧 pytest 交付证据。两者都隔离补丁生成与评分；任务分布、测试和分母不同。[OpenHands SDK 架构](https://docs.openhands.dev/sdk/arch/overview) · [StuckDetector 固定提交](https://github.com/OpenHands/software-agent-sdk/blob/cf8158bc25f5552c50ad131a5f0ce2dbc297789b/openhands-sdk/openhands/sdk/conversation/stuck_detector.py) · [SWE-bench 论文](https://arxiv.org/abs/2310.06770) · [官方评测入口](https://www.swebench.com/SWE-bench/guides/evaluation/) · [run_evaluation.py / run_instance](https://github.com/SWE-bench/SWE-bench/blob/v3.0.0/swebench/harness/run_evaluation.py)

工具抽象、运行隔离、历史压缩及外部测试已有成熟先例。项目可归属的工作是把授权 blob、版本收据、候选绑定、假成功回归与同题配对落到一个小型可复核系统。成熟系统支持的多语言、完整构建环境、人机协作和工具扩展均比本项目更广。

**优先外部性能比较对象为 Aider。** CLI 和 Git diff 适配成本相对低，官方支持 DeepSeek；指定当前别名的实际兼容性仍需验证。A 口径让它使用原生地图、编辑和测试，在不携带参考历史的干净仓库中运行；记录实际权限、调用及成本，结论限于整套系统。B 口径只提供相同授权文件、固定公开问题、限定可执行工具，外部计量代理统一十次请求、Token 预留与绝对期限，禁用额外模型调用或计入总账。只将白名单内最终 diff 转为 changes，交同一 Verifier；拒绝新增路径或测试修改。两种工作树都须去除能揭示参考提交的 Git 对象、隐藏期望和既有运行目录。若适配使 Aider 不能原生工作，单列兼容性与预算偏差，不合并两种结果。[Aider DeepSeek 配置](https://aider.chat/docs/llms/deepseek.html)

下一道门是无模型的脚本检查：固定输入、越权补丁拒绝、子请求计数、取消和补丁重建。当前未安装或启动外部系统，模型版本、精确额度和审计完整性尚未实测。该对照另需依赖与费用审批，不占 P0 已提预算。
