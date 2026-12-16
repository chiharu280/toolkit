# onnxops 使用教程｜从安装到 ONNX 部署前检查

拿到一个 ONNX 文件，想知道它使用哪个 Opset、包含多少个 Conv，或者导出后是否还保留 TopK？用 `onnxops` 可以直接读取计算图。整个过程不启动推理，不需要 GPU，也不改写模型。

**已有命令的读者**可直接跳到第 2 步。新机器先按第 1 步安装。示例面向 Ubuntu 和 Bash，命令对当前用户生效。

## 1. 在新机器上安装

解压交付包，进入含有 `install.sh`、`check.sh` 和 `onnxops.py` 的目录。先检查是否有同名命令，再检查 Python 3.10 或更高版本能否在隔离模式中导入 ONNX。

```bash
type -a onnxops
python3 -I -c 'import sys, onnx; print(sys.executable, sys.version, onnx.__version__)'
```

首次安装时，第一条提示找不到命令是正常的。若发现同名工具，请先核对来源。以下两条路线任选其一。

**路线 A · 已有依赖**　上面的 Python 检查成功时执行第一行。若另一个环境已有 ONNX，改用注释中的写法指定它。

```bash
bash install.sh
# PYTHON="$HOME/miniconda3/bin/python3" bash install.sh
```

**路线 B · 没有可用依赖**　确认下方目录尚未使用。需要 Python 的 venv 模块和可访问的 Python 包源。依赖只装进新环境。

```bash
python3 -m venv "$HOME/.venvs/onnxops"
"$HOME/.venvs/onnxops/bin/python" -m pip install onnx
PYTHON="$HOME/.venvs/onnxops/bin/python" bash install.sh
```

安装器把解释器绝对路径写到 `~/.local/bin/onnxops` 首行。保留这个 Python 环境，以后无需激活。重复安装相同内容会复用已有命令，目标文件不同则停止。安装器不修改 Shell 配置。

## 2. 用三节点小模型验收

在解压目录执行以下命令。第一条检查终端能否找到命令，第二条检查实际解析能力。

```bash
onnxops --help
bash check.sh
```

如果第一条提示找不到命令，先执行 `export PATH="$HOME/.local/bin:$PATH"`，再重试。它只对本次终端生效。新终端仍有问题时，检查登录配置中是否已加入该目录，避免重复追加。

验收脚本临时构造 `Relu → Add → Relu`，检查含空格的文件名、损坏文件和缺失文件，最后清理样例。预期输出如下，省略随机路径。

```text
ONNX Opset：ai.onnx=18
算子总数：3
算子类型数：2
算子类型    数量
Relu        2
Add         1
验收通过
```

这里两个 Relu 位于不同节点，所以算子总数是 3，去重后只有 2 种类型。验收脚本通过绝对路径调用工具，仍需单独确认 PATH。

## 3. 读取自己的模型

把示例路径替换为实际文件。带空格时保留引号，文件名以短横线开头时用 `--` 结束选项解析。

```bash
onnxops ./model.onnx
onnxops "$HOME/models/pose model.onnx"
onnxops -- -test.onnx
onnxops ./model.onnx > operators.txt
```

报告第一行给出绝对路径。第二行列出模型声明的各个域及 Opset 版本。其后是节点总数、类型数和按数量降序排列的明细。同数按名称升序排列。自定义域使用 `域名::算子`，便于区分同名实现。

## 4. 实战练习｜比较两个 YOLO-Pose 导出文件

假设当前目录有下面两个文件。先去掉路径行，再比较两份报告。diff 返回 1 表示发现差异。

```bash
onnxops yolo26n-pose-640.onnx > standard.txt
onnxops yolo26n-pose-640-dense.onnx > dense.txt
diff -u <(tail -n +2 standard.txt) <(tail -n +2 dense.txt)
```

2026-12-16 在 Ubuntu、Python 3.14.7、onnx 1.23.2 上实测。下表仅对应这两个文件，接收方可用自己的模型练习。交付包不含业务模型。

| 文件 | Opset | 节点 | 类型 | Conv | TopK | GatherElements |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| yolo26n-pose-640.onnx | 18 | 419 | 22 | 111 | 2 | 4 |
| yolo26n-pose-640-dense.onnx | 19 | 401 | 15 | 111 | 0 | 0 |

**如何用在 QNN 转换排查中？** 假设转换日志指向 TopK，第一份图有两个候选节点。用图查看器按日志中的节点名定位，核对输入形状、数据类型、K 和 axis，再查目标 SDK 与后端的限制。第二份图未出现 TopK，同时 Opset 也变了。替换模型前还要核对输出张量和后处理接口，并实际转换、对齐结果和测量板端耗时。仅凭少了 18 个节点无法判断速度或精度。

## 5. 读懂统计边界

源码中的 `onnx.load` 解析二进制 ModelProto，跳过外部权重文件。即使外部数据缺失也可能成功统计。内嵌权重仍会占用内存。

`count` 用栈遍历主图和属性中的子图，按域和 op_type 累加。If 两个分支都计入，Loop 循环体只计一次，本地函数只计调用节点。结果描述文件中保存的结构，不能直接推算运行次数、参数量或 FLOPs。工具只检查基本结构，未验证后端兼容性。

## 6. 排障与卸载

| 现象 | 检查与处理 |
| --- | --- |
| 帮助正常，但读取时报依赖错误 | 用 `head -1 "$HOME/.local/bin/onnxops"` 查看绑定的 Python，再用该解释器加 `-I` 检查导入。帮助会在导入 ONNX 前退出。 |
| 安装器拒绝覆盖 | 用 `type -a onnxops` 核对同名命令和路径。不要删除来源不明的文件。 |
| 文件不存在 | 用 `pwd` 和 `ls -l -- "文件路径"` 检查当前目录及引号。 |
| ONNX 格式错误 | 确认文件下载完整，内容是二进制 ONNX，排除文本、网页和 Git LFS 指针。 |
| 脚本调用失败 | 成功返回 0，常见文件或解析错误返回 1，命令行参数错误返回 2。错误写到标准错误流。 |

确认目标是本工具后再卸载。保留已有共享环境。

```bash
type -a onnxops
rm -- "$HOME/.local/bin/onnxops"
hash -r
```

工具源自本机已验证的 onnxops，交付版由安装器选择解释器。维护位置为 `toolkit/onnxops/`，配套笔记为 `knowledgeBase/03-Workflow-Tools/Shell-And-Scripts/onnxops.md`。
