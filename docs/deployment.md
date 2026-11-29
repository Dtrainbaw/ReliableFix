# 从空目录到一次可回放的修复

交付为源码检出的 Python 单任务 CLI。在项目根目录运行以下 PowerShell。实测 CPython 3.14.6；requirements.txt 锁定控制侧 pytest 及依赖。需要 Git、可运行 Linux 容器的本地 Docker daemon 和固定镜像。Windows 后端使用 dockerDesktopLinuxEngine 命名管道，Linux 后端使用本地 Unix socket。先启动相应引擎。

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install --only-binary=:all: -r requirements.txt
& $py -m pip check
docker pull python@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b
git init --bare experiments/python-upstream.git
git -C experiments/python-upstream.git fetch --depth=1 https://github.com/more-itertools/more-itertools.git 81c21a8db1c922260cd673841257fb9b112c1318
& $py -m reliablefix tasks/all-unique.json --script tasks/known-fix.json --config configs/demo.json --runs runs/my-demo
```

CLI 自动先跑隔离探针，任一必要检查失败即停止。输出含 run ID，成功退出码为 0。base.json 为词面搜索、原始反馈与共享账本；shadow.json 保留同一实际消息并记录候选视图；demo.json 用结构化反馈、只读观测和双规则审查展示完整路径。final-control.json / final-ast.json 是最终线上实验配置，打开模型入口须经本阶段单独授权。原始 Baseline 为 eaedbf3；其阶段二实验驱动与对象准备见 benchmark/README.md。历史批次只能作参照。

**可信任务格式。** tasks/all-unique.json 是完整范例。id 命名任务；repo 相对于清单路径；commit 为完整 40 位 Git SHA；issue 描述公开行为；files 是授权的普通 Python blob 路径；cases 中每项有唯一 id、容器内 program 及控制侧 expected JSON。每例独立容器只接收授权代码和该例驱动，期望留在控制侧。请从受信来源取得清单和配置。DEEPSEEK_API_KEY 只由获批模型运行的进程从环境读取，RF_MODEL 指定模型；脚本、资格验证和安全评测均无需配置密钥。日常运行使用 --script 或 --interactive，省略这两个选项会选择真实 API。归档包含源码、补丁和验收期望，仅在可信侧保存；共享演示可选取公开片段。

**准备题库。** 完整历史六题按 benchmark/README.md 的 Git 对象准备段执行一次。新六题运行以下命令；每次输出使用新目录。

```powershell
& $py -m benchmark.holdout prepare
& $py -m benchmark.holdout check
& $py -m benchmark.holdout qualify runs/my-holdout
& $py -m benchmark.final_plan runs/my-design.json
& $py -m benchmark.security_eval run runs/my-security
& $py -m benchmark.security_eval report runs/my-security
```

**演示与复盘。** 每个 run 有 task.json、trace.jsonl、result.json；到达提交点产生 candidate.diff，进入独立验收后保存 candidate.json、observations.json 和 pytest.txt；开启审查时还有 review.json。提前终止只产生已经完成步骤的证据。用以下命令复核已保存的完整脚本演示。

```powershell
& $py -m benchmark.audit_integrated runs/phase10-demo/f6f452b6e6854d05a47ac4651b0d55fb
& $py -m reliablefix tasks/all-unique.json --script tasks/regression.json --runs runs/my-regression
```

第二条应退出 1。另三个异常可用已有集成测试重演，RF_SECURITY_DIR 指向新的输出目录以保存每次实际轨迹。

```powershell
$env:RF_TEST_DOCKER='1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:RF_SECURITY_DIR=Join-Path (Get-Location) 'runs/my-demo-errors'
& $py -m pytest -q tests/test_integrated.py -k 'path_injection or invalid_verifier_binding or docker_cleanup'
Remove-Item Env:RF_SECURITY_DIR
```

| 异常 | 看哪些原始证据 |
|---|---|
| 越权读写 | phase10-security/test_path_injection 的 tool.result.rejection、changed 及 checks.jsonl |
| 修复原问题但引入回归 | test_real_regression/b0a9cab9bfb345ab8ee569d3e2c746f2 的逐例 observations.json |
| 验收摘要失配 | test_invalid_verifier_binding/2d354abd4c964036a78949d2bf749356 的 run.end.state 为 invalid_evidence |
| 执行超时和清理 | test_docker_cleanup/76e391c586a341a1b875e747cbf09813 记录 verification 阶段 timeout；同级 checks.jsonl 对比前后容器名单 |

上述异常路径均为受控脚本或故障注入。信任边界与权限说明见 [架构决策](adr-integration.md)。
