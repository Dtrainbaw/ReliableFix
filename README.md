# ReliableFix

ReliableFix 接收固定 Git 提交上的 Python 缺陷，通过受控工具形成候选，在隔离环境执行后由独立验证器裁决。阶段十已冻结 6 道保留题和单变量配对设计；其中三题已完成真实配对，词面与 AST 两组各通过 1/3。[逐题实验记录](runs/phase11-pilot/)。第一次使用请从 [安装、运行与五条演示路径](docs/deployment.md) 开始。[架构与信任边界](docs/adr-integration.md)

阶段九正式 CLI 支持 `--config configs/base.json`，通过 `configs/shadow.json` 可以观察同一修复过程；本地双视角规则审查使用 `configs/review.json`。在项目根目录运行 `python -m benchmark.security_eval run runs/my-new-eval` 可执行含真实 Docker 的全量评测并归档逐项结果。[配置与架构](docs/adr-integration.md)

Python 本地单任务 CLI。宿主需要 Python 3.10+、pytest、Git 和可用的 Linux Docker 引擎。本次实测宿主为 Windows、Python 3.14.6、pytest 9.0.3，容器使用固定摘要的 Python 3.12 镜像。

## 复跑首题

在本目录执行。当前工作区已备好裸库与镜像。新机器先将下列 Git 对象及镜像取到本地，只需准备一次。

```powershell
git init --bare experiments/python-upstream.git
git -C experiments/python-upstream.git fetch --depth=1 https://github.com/more-itertools/more-itertools.git 81c21a8db1c922260cd673841257fb9b112c1318
docker pull python@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b
```

本机 PowerShell 可先设置 `$py = 'D:/Python/anaconda/python.exe'`，在其他机器指定装有 pytest 的解释器。

```powershell
& $py -m reliablefix tasks/all-unique.json --script tasks/unchanged.json
& $py -m reliablefix tasks/all-unique.json --script tasks/known-fix.json
& $py -m reliablefix tasks/all-unique.json --script tasks/regression.json
$env:RF_TEST_DOCKER = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
& $py -m pytest -q
```

三个 CLI 命令的预期退出码依次为 1、0、1。配置官方 DeepSeek API 的进程凭据 `DEEPSEEK_API_KEY` 后可执行 `python -m reliablefix tasks/all-unique.json --steps 10`；可用 `RF_MODEL` 指定模型。CLI 不自动读取其他项目的凭据。交互调试使用 `--interactive`，每轮从标准输入接收一个 JSON 动作。

每次运行在 `runs/<run-id>/` 生成独立结果。先读 `result.json`，再读对应的 `trace.jsonl`、`candidate.diff`、`candidate.json`、`observations.json` 和 `pytest.txt`。提前终止的运行只产生已到达阶段的证据。新任务由可信操作者编写清单，列出固定 Git commit、允许读取与编辑的 Python 文件、操作程序及期望 JSON。候选只能修改清单声明的源码。pytest 在控制侧比较实际响应，候选代码只在容器内执行。

[实施计划](docs/core-delivery-plan.md) · [已确认架构决策](docs/adr-core.md)

第二阶段已完成六题资格检查和 Baseline 实验。[批量复跑](benchmark/README.md)

[工具错误反馈配对实验](benchmark/feedback-protocol.md)
