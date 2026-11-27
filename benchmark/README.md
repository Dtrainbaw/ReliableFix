# 第二阶段评测协议

在 ReliableFix 根目录运行。冻结版本为 `eaedbf3cf1b70f1a951d22eab8e1bceba42efef7`。Benchmark 属于这个提交之后的外层驱动，保留当时的提示词、工具、预算、镜像和 Verifier。模型可见内容由原 Harness 组装。任务 issue 说明用户可观察的行为，files 包含该包的全部 Python 源文件。测试程序、期望、参考修复 SHA 和之前运行记录均由控制侧保存。公开历史缺陷可能出现在模型训练数据中，本协议只能控制运行时输入。

## 准备源码与环境

当前机器已备裸库。新检出需保留 Harness 冻结提交，并准备 Git、Python、pytest、同摘要的 Linux 容器镜像及本地 Docker 引擎。以下 PowerShell 只为新环境获取源码对象，不执行上游代码。

```powershell
git init --bare experiments/python-upstream.git
git init --bare experiments/boltons.git
foreach ($item in (Get-Content -Raw benchmark/suite.json | ConvertFrom-Json)) {
    $task = Get-Content -Raw "tasks/$($item.task).json" | ConvertFrom-Json
    $repo = Join-Path tasks $task.repo
    $url = if ($repo -like '*boltons.git') { 'https://github.com/mahmoud/boltons.git' } else { 'https://github.com/more-itertools/more-itertools.git' }
    git -C $repo fetch --depth=1 $url $task.commit $item.fix
    if ($LASTEXITCODE) { throw 'Git object fetch failed' }
}
docker pull python@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b
```

## 执行与重算

```powershell
$py = 'D:/Python/anaconda/python.exe'
& $py -m benchmark qualify runs/replicate-01
& $py -m benchmark run runs/replicate-01
& $py -m benchmark report runs/replicate-01
```

第一步要求新目录。每题在固定提交检查原版本的失败用例集合，再以参考提交中的源码变更覆盖同一基线，要求全部验收通过。环境信息保存在 environment.json，两组观察值、pytest 输出和判定保存在各题的 red 与 green 目录。所有题均通过这道门后才写 qualified.json。第二步使用当前进程配置的官方 DeepSeek 凭据，每题只运行一次、最多十步。模型运行目录已存在时停止，避免无意重抽样。第三步读取本地 Trace，适合复算已结束的批次。

工具计数取 tool.result，包含拒绝的动作；submit 为结束信号。模型请求次数取 model.request，有请求缺响应时 Token 标记为缺失。耗时取 run.end 的单调时钟秒数，包含探针、模型及验收。未提交的候选仅从成功编辑事件还原为 unsubmitted.diff，独立验收状态为未执行。summary.json 同时列出六题及排除历史校准题的五题结果。缺少某题结果时不计算该组成功率。基础设施错误占用本次尝试，逐题保留原因。不要将这个小样本外推为一般 Python 仓库修复率。
