# kb · 本地工程知识库 CLI

用于知识库 v2.0 P0.1 的按授权纯文本检索、元数据与链接检查、只读审计。只使用本机文件，不建立数据库、查询日志或持久缓存。知识库的 `.kb/README.md` 定义授权边界、元数据和基线。五类 Markdown 可以独立使用。工具源码在 toolkit 维护。

## 运行

需要 Python 3.10+ 和 [pyproject.toml](pyproject.toml) 列出的依赖。P0 在 Linux 的 Python 3.14.4 验证。依赖已安装时可在本目录运行 `python3 -B kb`，Windows 使用 `py -3 -B kb`。也可在自备虚拟环境中使用本机依赖和构建工具离线安装。

```sh
python3 -m pip install --no-index --no-build-isolation --no-deps .
kb doctor --root "<知识库绝对路径>" --json
```

无需安装的示例在下文使用 `python3 -B kb`。从其他工作目录调用时把 kb 替换为本脚本的绝对路径。默认根目录取配置文件中的 root，其次使用 KB_ROOT 和当前目录。显式 --root 必须与配置绑定的根一致。

## 配置与授权

没有配置时只提供环境诊断，搜索、统计和审计不开放任何文档。用户确认权限和内容后，在两个仓库外的用户私有目录设置 JSON。禁止把配置、业务文件和输出写入工具目录。只为有权使用的资料创建规则。不要自动把搜索命中的文件加入授权。配置 1 继续逐文件锁定 SHA256，升级工具不会迁移权限。

### 配置 2 的三种授权

- **可信集合**。由用户确认集合及每一个成员后才设为 `approved: true`。每名成员固定相对路径、文档 ID 和分类。禁用集合不产生授权。新增文件、同目录文件、目录重命名均不会自动加入。
- **单篇更新授权**。在 documents 中使用相同的 `id` 与 `access` 规则，不需创建集合。仅 public、private 的有效 Schema v1 文档支持以上两种授权。正文正常变化无需刷新摘要。ID、路径或分类变化、元数据失效、命中常见凭据模式时暂停检索，按原文人工复核。不得自动改分类以恢复访问。
- **摘要锁定**。documents 使用 `access` 和 `sha256`，适合固定证据、获准的 internal 笔记及已审查的 legacy 旧文。摘要变化后必须复核。单篇锁与集合并存时两者必须同时满足。冲突规则报错，不降级到较宽松的规则。

```json
{
  "version": 2,
  "root": "<本机知识库绝对路径>",
  "repositories": {"toolkit": "<本机工具箱绝对路径>"},
  "collections": {
    "learning": {
      "approved": false,
      "members": {
        "02-Tech-Stack/example.md": {"access": "private", "id": "kb-example-note"}
      }
    }
  },
  "documents": {
    "03-Workflow-Tools/example.md": {"access": "private", "id": "kb-example-workflow"}
  },
  "deny": ["01-Projects/excluded/", "02-Tech-Stack/blocked.md"]
}
```

deny 的相对路径匹配文件或整个子树，优先于集合和单篇规则。禁止 glob，拒绝路径越界、符号链接及不明确的路径拼写冲突。受限或未分类内容不能因集合、摘要或本机映射放行。每份配置独立使用，显式配置替换整个配置；只有使用者可批准临时配置，不能用它绕过既有限制。配置文件和命令执行环境是信任边界。该工具不负责识别所有敏感内容或鉴别写入人的身份。

### 配置 1 与 SHA256 示例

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
- documents 使用正斜线相对路径，摘要规则精确绑定文件字节和分类。可用 public、private、internal，旧笔记用 legacy。摘要变化、分类不匹配和符号链接均拒绝。禁止通配授权。限制级、未分类、Raw、个人履历和官方资料不进入核心搜索。根 INDEX 与 Schema 是可信的本地控制文件。只匹配授权文档对应的索引行。
- repositories 中的 toolkit 可用于 doctor 检查本机工具箱入口是否存在。其他映射用于 YAML 结论的逻辑证据引用，目标必须位于明确映射的根内。只检查文件存在性，不读取文件、执行命令、连接网络或证明版本正确。不要映射网络挂载。未映射或目标缺失提示 external_unavailable。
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
| doctor | 检查根目录、配置格式和 Schema 加载，返回解释器、后端和工具箱入口可用性，不枚举文档。configured 只表示存在启用的规则，实际范围用 stats 验证。 |

默认输出缩进 JSON，加 --json 输出单行 JSON。退出码 0 成功，1 检查错误或 --strict 将警告升级，2 参数、配置、Schema 或加载异常，3 无授权文档或检索无命中。一个文件上限 4 MiB，Front Matter 上限 65536 字符。没有联网回退，不能把跳过的目标当作通过验收。

## 验收

测试只读取知识库的 Schema 与合成测试定义。按实际路径设置 KB_TEST_ROOT，缺省假定两个仓库同级且知识库目录名为 knowledgeBase。

```sh
python3 -B -m unittest discover -s tests -v
```

单测使用临时目录，包含独立的合成 Git 仓库和读取规则、执行检查、沉淀结果、再检索的端到端用例。另有 [replay.py](replay.py) 用于原审计语料的单独授权复测，必须依照知识库 `.kb/README.md` 运行。不能把该入口当作日常访问授权。没有完整工作区时不执行这一步。
