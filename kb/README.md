# kb · 本地工程知识库 CLI

用于知识库 v2.0 P0 的按授权纯文本检索、元数据与链接检查、只读审计。只使用本机文件，不建立数据库、查询日志或持久缓存。知识库的 `.kb/README.md` 定义授权边界、元数据和基线。五类 Markdown 可以独立使用。工具源码在 toolkit 维护。

## 运行

需要 Python 3.10+ 和 [pyproject.toml](pyproject.toml) 列出的依赖。P0 在 Linux 的 Python 3.14.4 验证。依赖已安装时可在本目录运行 `python3 -B kb`，Windows 使用 `py -3 -B kb`。也可在自备虚拟环境中使用本机依赖和构建工具离线安装。

```sh
python3 -m pip install --no-index --no-build-isolation --no-deps .
kb doctor --root "<知识库绝对路径>" --json
```

无需安装的示例在下文使用 `python3 -B kb`。从其他工作目录调用时把 kb 替换为本脚本的绝对路径。默认根目录取配置文件中的 root，其次使用 KB_ROOT 和当前目录。显式 --root 必须与配置绑定的根一致。

## 最小授权

没有配置时只提供环境诊断，搜索、统计和审计不开放任何文档。用户确认权限和内容后，在两个仓库外的用户私有目录设置 JSON。禁止把配置、业务文件和输出写入工具目录。先逐项复核变更，再更新摘要。不要自动把搜索命中的文件加入授权。

```json
{
  "version": 1,
  "root": "<本机知识库绝对路径>",
  "documents": {
    "02-Tech-Stack/example.md": {
      "access": "private",
      "sha256": "<已审查文件的64位小写SHA256>"
    }
  },
  "repositories": {
    "example-project": "<本机获准工程的绝对路径>"
  }
}
```

将示例路径改成实际路径。查看单个获准文件的内容摘要可运行以下命令。

```sh
python3 -B -c "import hashlib,pathlib,sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())" "<已审查文件>"
```

- 配置优先级依次为 --config、KB_CONFIG、默认用户配置路径。默认位于 Linux 的 XDG_CONFIG_HOME 或 ~/.config、macOS 的 ~/Library/Application Support、Windows 的 APPDATA 下的 engineering-kb/config.json。
- documents 使用正斜线相对路径，授权精确绑定文件字节和分类。可用 public、private、internal，旧笔记用 legacy。摘要变化、分类不匹配和符号链接均拒绝。禁止通配授权。限制级、未分类、Raw、个人履历和官方资料不进入核心搜索。根 INDEX 与 Schema 是可信的本地控制文件。只匹配授权文档对应的索引行。
- repositories 仅用于 YAML 结论的逻辑证据引用，目标必须位于明确映射的根内。只检查文件存在性，不读取文件、执行命令、连接网络或证明版本正确。不要映射网络挂载。未映射或目标缺失提示 external_unavailable。
- 跨机时重新设置本机绝对路径并核查 SHA256。Git 换行转换可能改变原始字节。配置由使用者维护，依靠系统访问控制保护，不能代替系统权限或提供对抗恶意本地管理员的隔离。

## 命令

```sh
python3 -B kb doctor --config "<配置文件>" --json
python3 -B kb search "量化" "验收" --config "<配置文件>" --mode B2 --top 5 --json
python3 -B kb check --config "<配置文件>" --json
python3 -B kb audit --config "<配置文件>" --json
python3 -B kb stats --config "<配置文件>" --json
```

| 命令 | 返回内容与限制 |
|---|---|
| search | 每个参数是一个不区分大小写的字面词，词间取交集。带空格短语用引号。B0 匹配根索引行，B1 匹配正文，默认 B2 先索引后正文，稳定去重。无索引条目排末尾。结果含路径、文档 ID、生命周期及该文档的结论 ID 和状态。结论清单不是整篇的统一等级。 |
| check | 在授权集合内检查 Schema、ID、分类、核对日期、唯一章节与锚点、索引收录。未经授权的目标不探测，link_unchecked 无法区分断链和权限不足。只提供常见 Markdown 标题转换。 |
| audit | 在 check 基础上检查本机路径、部分凭据模式、HEAD 中缺失和文件字节变化。不调用 Git 写操作。缺 Git 或无 HEAD 时提示 git_unavailable。模式扫描不等于完整安全审计。 |
| stats | 只统计已授权且通过元数据解析的文档、分类和结论数。 |
| doctor | 检查根目录、配置格式和 Schema 加载，返回解释器与后端，不枚举文档。 |

默认输出缩进 JSON，加 --json 输出单行 JSON。退出码 0 成功，1 检查错误或 --strict 将警告升级，2 参数、配置、Schema 或加载异常，3 无授权文档或检索无命中。一个文件上限 4 MiB，Front Matter 上限 65536 字符。没有联网回退，不能把跳过的目标当作通过验收。

## 验收

测试只读取知识库的 Schema 与合成测试定义。按实际路径设置 KB_TEST_ROOT，缺省假定两个仓库同级且知识库目录名为 knowledgeBase。

```sh
python3 -B -m unittest discover -s tests -v
```

单测使用临时目录，包含独立的合成 Git 仓库和读取规则、执行检查、沉淀结果、再检索的端到端用例。另有 [replay.py](replay.py) 用于原审计语料的单独授权复测，必须依照知识库 `.kb/README.md` 运行。不能把该入口当作日常访问授权。没有完整工作区时不执行这一步。
