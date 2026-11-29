# 阶段九决策记录 · 谁可以改变任务结果

## 单任务控制流

```mermaid
flowchart TD
    CLI[CLI 读取可信任务和 JSON 配置] --> W[Workflow 创建运行目录与全局账本]
    W --> P[固定 Docker 镜像执行预检]
    P --> G[固定 Git commit 的授权普通 blob]
    G --> A[Repair Loop 与内存 Workspace]
    A --> H[原始 History]
    H --> C[实际消息与可选影子视图]
    C --> B[全局账本预留一步与 Token]
    B --> M[模型或脚本]
    M --> T[结算并校验动作]
    T -->|search / read / replace| A
    T --> O[版本、读取收据和错误观测]
    O --> C
    T -->|submit| S[冻结候选与摘要]
    S --> R[可选串行只读 Session]
    R --> V[归档审查意见后进入 Verifier]
    S --> V
    V --> D[从固定基线重建候选；每例独立容器]
    D --> J[控制侧 pytest 对照受保护期望]
    J --> W2[Workflow 校验候选、用例、证据绑定并写终态]
```

每次运行创建新的 Runtime、Workspace、History、Detector 和预算对象。请求序号归属于 run；Reviewer 的 Session ID 由 run ID 和角色组成。候选的 patch_hash 标识固定 commit 和实际文件变更；candidate_hash 还包括公开任务、授权文件及其版本。两个摘要的用途不同。同一候选可由多个 Session 读取，只有 Repair 的 replace 能更改工作副本。正式 CLI 的 run.start 保存实现文件摘要；任务清单与配置归档在可信控制侧。

## 配置和证据

| 入口（configs/） | 实际生效的策略 | 使用依据 |
|---|---|---|
| 无参数或 base.json | 原始反馈、词面搜索、10 步，观察和审查关闭；正式账本与独立验收启用 | 保留原提示和工具行为；逐次请求与影子作兼容性对照 |
| structured-control.json | 仅结构化错误反馈 | 第三阶段同期 1/6 对 2/6，五道新题成功数相同，作为实验基础组 |
| shadow.json | 与 base 相同的实际消息；额外生成候选视图，记录版本、读取收据与停滞信号 | 第七阶段的节省量为本地字符，本阶段比较请求正文 |
| ast-experiment.json | 基于结构化对照，仅更换检索后端 | 定义级召回有离线证据，multi-self 能覆盖两个目标文件；阶段六无线上结果 |
| context-experiment.json | 结构化对照启用版本核查和重复同类错误视图 | 需独立评测；影子先验证可重建性 |
| intervention-experiment.json | 结构化反馈、错误序列观测及有界纠正消息 | 三连错信号可由合成轨迹触发，阶段三结构化六条未触发 |
| review.json | 结构化反馈，默认两角色串行；repair 最多 10，总共 14 次调度 | 本地规则审查替身，独立 Session；14 步配置仅作演示。做公平实验必须给两组相同总额度 |
| 独立 JSON | review 支持 none / correctness / regression / dual；context 支持 off / shadow / candidate；observe、detector、intervene 独立配置 | 非法枚举、负数、未知字段直接报错；完整字段和默认值见 reliablefix/config.py |

正式入口复用早期 benchmark 目录中的纯 Python 策略实现。发布时须同时带上两个包。关键词重排、预算提示仍可通过原配对驱动复跑。规则审查无模型成本；真实 Reviewer、候选返修和并行审查尚未集成。历史结果保留原代码身份；需要逐字节冻结环境时在独立检出使用 eaedbf3；阶段二的批驱动使用 c019850 和 benchmark/README.md 所列 Git 对象与镜像。新的预算检查会提前拒绝超额请求，所以新的 base 无法替代原提交。

## 四个实际取舍

1. Workflow 负责资源准入和业务裁决。将 Session 配额拆成彼此独立的总量会允许越过任务上限。现在每个本地 Reviewer 请求也占一步，角色等分本地请求、输入字符和输出字符额度，局部未用完的额度不挪给同伴。审查缺额可结束并继续独立验收。
2. 请求前预留 `len(json.dumps(messages).encode()) + 128 + 32 × 消息数` 输入额度和 2048 输出额度。请求成功按实际 usage 结算，缺失、失败或取消保守记入 unconfirmed；本地 Actions 成功使用零模型 Token。估算按 JSON UTF-8 字节和框架余量，含中文的 ASCII 转义会放大预留。缺少服务端同版本分词器、隐藏模板及计费协议，误差无经验证的通用上下界。若回报超过预留，按实入账、停止并标记 budget_overrun，已经发生的用量不能追回。账本限制本地调度，供应商硬费用上限仍需供应商支持。
3. 每次发送前用单调时钟计算剩余期限。HTTP 使用剩余时间与 60 秒的较小值；容器运行和控制侧 pytest 也取剩余期限与局部上限的较小值。响应迟到时先结算再丢弃，取消退出时保守记账。同步 HTTP 的 socket 超时和 Ctrl+C 不能保证停止远端计费；本地交互输入、Git 子进程和中断后的清理可能跨过任务期限。串行降低控制复杂度，同时牺牲并行吞吐。
4. 影子视图和 Detector 仅消费工具观察；候选视图显式开启时才进入 Repair 请求。控制器只在既有 user 消息追加确定性干预，记录原始历史、实际正文和视图的各自摘要。Reviewer 只接收公开快照和本角色的读取结果，输出仅归档。Verifier 使用另一条数据路径，重新载入固定基线，容器获得源文件和单例驱动，控制侧持有期望与 pytest。测试数据和证据档案由可信操作者读写。

## 终止、恢复与清理

| 阶段或事件 | 处理和终态 |
|---|---|
| 参数不合法 | CLI 启动失败，尚未调度任务 |
| Docker 预检、Git 读取或验收设施故障 | environment_error，记录阶段；预检失败时模型与目标程序均未执行 |
| 工具 JSON、路径、精确匹配错误 | 生成 tool.result 并消耗本步；模型可在剩余预算内纠正 |
| 错误重复 | Detector 只记录；显式干预使用冷却期、本地上限及全局剩余额度 |
| 全局步数、预留额度不足 | budget_exhausted；没有提交时不执行验收 |
| 模型传输错误、本地 socket 超时、用户中断 | model_error、model_timeout、cancelled；本次任务不自动重试 |
| 达到绝对期限、模型迟到 | deadline_exhausted，迟到动作不能写工作区 |
| 观测或视图构造失败 | observer_error 或 context_error；停止后续调度，保留原始动作和工具结果 |
| 单角色返回非法数据、超时或额度不足 | 保存角色状态；任务尚有时间则继续独立验收。用户取消会取消审查并终止任务 |
| 候选程序超时、异常输出、异常退出 | 局部超时为 timeout；可收集的错误输出/退出码进入独立断言，产生 verification_failed；Docker 启动或清理故障为基础设施错误 |
| 验收摘要、用例集或结果不符 | invalid_evidence；证据保留供复核 |
| 通过独立验收且有实际改动 | succeeded；其余已验收业务反例为 verification_failed |

Docker daemon、内核、固定镜像、控制侧 Git、pytest、清单和本机归档目录均在信任边界内。探针检查禁网、只读根、非 root、能力、CPU、内存和进程数。这里的隔离证据仅适用于已运行的配置和样本。哈希用于对象关联；本地归档可被有权限的宿主用户改写，现有证据没有外部署名或不可抵赖性。
