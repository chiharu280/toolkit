# kb · 离线工程知识检索

Markdown 与 Git 保存原文和历史。kb 从五类目录发现 Markdown，按 CommonMark 标题建立本机 SQLite FTS5 索引，另提供独立的官方资料语料。工具由本仓库维护。日常检索在本地运行，无模型下载或常驻进程。首次安装缺依赖时允许 pip 下载，可用 `--offline` 禁止。

## 快速使用

```sh
kb doctor --json
kb stats
kb search "训练中断后如何恢复优化器状态" --top 5
kb search "scale_factor" --sections --top 3 --json
kb search "pose estimation" --corpus official
kb show "<上一步的知识库相对路径或文档 ID>" --section "<标题或起始行号>"
kb related "<知识库相对路径>"
kb stale --against "Python@3.12"
kb context "量化回灌" --top 3 --chars 2200 --json
kb check --json
kb audit --json
```

所有命令支持 `--json`。退出 0 表示正常，1 表示质量检查发现错误或严格检查遇到警告，2 表示参数、配置、源或索引故障，3 表示检索无匹配或文档未找到。有关联为空或无需复核也是正常结果。查询不记录日志。通过 `--root` 指定另一份知识库，配置中的 `repositories` 仅用于外部证据的存在性提示。

## 安装与路径

### 首次部署与修复

检出 toolkit、knowledgeBase 的 P1.1 版本。以下示例从两个仓库的父目录执行。普通阅读可直接用 Markdown。初始化需要 Git、Python 3.10+、venv/ensurepip 和支持 FTS5 trigram 的 SQLite。Ubuntu 如果缺 venv，安装与执行解释器匹配的 python3-venv。macOS（含 Apple Silicon）用所选架构的 Python。WSL2 在发行版内安装并使用 Linux 路径。

```sh
python3 toolkit/kb/kb bootstrap --dry-run --json
python3 toolkit/kb/kb bootstrap
# 非同级目录或多个候选时明确指定
python3 toolkit/kb/kb bootstrap --root "/work/notes" --toolkit "/work/toolkit" --agent codex --agent claude
```

```powershell
py -3 .\toolkit\kb\kb bootstrap
& "$env:LOCALAPPDATA\engineering-kb\bin\kb.cmd" doctor --json
```

- 默认在用户目录新建或复用版本化 venv，可使用系统已有包。先尝试本地构建，离线模式需备好 setuptools、wheel 及 [运行依赖](pyproject.toml)。不满足时报告错误，换用正确解释器从源码入口重新执行。安装前可用 `--dry-run` 检查路径、冲突和运行环境，此时不装包、不建库、不测试检索。
- 正常执行先用目标环境跑 check、建核心索引并通过 show 和按标题回搜验证，再发布路径配置、命令及缺失的 Agent 入口并运行 doctor。`--rebuild` 强制重建，`--official` 额外索引官方语料。成功后可直接 `kb bootstrap --offline`。重复执行复用健康环境，修复缺少的命令入口，未改的指令与 JSON 保持原样。老环境保留。整个安装过程不执行 Git 写入。
- 路径配置为下表目录下的 `engineering-kb/config.json`，仅记录本机 `root` 与 `repositories.toolkit`。CLI 目录未在 PATH 或被其他 kb 遮挡时，先用完整路径，按 `path_hint` 调整当前用户或 IDE 的 PATH，重启会话。安装器不编辑 Shell 启动文件。

| 环境 | 配置基目录 | 命令 |
|---|---|---|
| Linux、WSL2 | `$XDG_CONFIG_HOME` 或 `~/.config` | `~/.local/bin/kb` |
| macOS | `~/Library/Application Support` | `~/.local/bin/kb` |
| Windows | `%APPDATA%` | `%LOCALAPPDATA%\engineering-kb\bin\kb.cmd` |

`--config` 选择配置文件，其次 KB_CONFIG 和平台默认值。非默认文件需在后续调用中继续指定。根路径按 `--root`、KB_ROOT（无显式 `--config` 时）、配置 root、当前目录及祖先解析。无效显式配置应先修复或取消。bootstrap 还会尝试工具箱同级或主目录的 knowledgeBase。工具箱优先 `--toolkit`、配置、当前源码仓库，再查主目录或知识库同级。找不到或推断有歧义时显式指定两路径。知识库需有 INDEX.md、.kb/schema.yaml 和 .kb/PROTOCOL.md。

### 轻量入口与诊断

默认选择检测到命令或已有配置目录的客户端。可重复使用 `--agent codex`、`--agent claude`、`--agent gemini` 预装指定入口，或单独用 `--agent none` 跳过。入口取自 [agents.py](kbcli/agents.py)，仅提示如何发现协议、查原文和反馈收尾状态。没有安装结束 Hook、模型客户端或登录信息。

| Agent | 默认用户文件 | 路径覆盖 |
|---|---|---|
| Codex CLI | `~/.codex/AGENTS.md` | `$CODEX_HOME/AGENTS.md` |
| Claude Code | `~/.claude/CLAUDE.md` | `$CLAUDE_CONFIG_DIR/CLAUDE.md` |
| Gemini CLI | `~/.gemini/GEMINI.md` | `$GEMINI_CLI_HOME/.gemini/GEMINI.md` |

遇到既有非托管命令、配置不符、指令冲突或入口遮蔽时退出 2，保留原文件。按报告的路径检查 Codex 的 AGENTS.override.md、Gemini 的 context.fileName。要保留已有指令，可自行将 `suggested_entry` 原样置于文件开头一次，再重跑。改用其他路径配置可选 `--config`。已有自定义指令不想合并时用 `--agent none`。

在实际工程中运行 `kb doctor --json`，核对 root_source、protocol、interpreter、source_matches、on_path、backend、cache、agents 和 warnings。entry=configured 只说明文件符合模板。`kb doctor --probe-codex --json` 通过 `codex debug prompt-input` 检查中性任务输入内的标记与首尾提示，不调用模型。探针未确认时退出 1，loaded=null 表示未能认定加载。普通 doctor 有警告时需查 warnings。重新开一轮无提醒的任务，核对真实工具记录与 Git 差异才能验证行为。

无 CLI 可直接读 root 下的 .kb/PROTOCOL.md、TASK_INDEX.md、INDEX.md 与相关章节。换机时只同步两仓源码和 Git 历史，重新初始化。macOS、Windows、WSL2 的路径为设计兼容，实际验收环境为 Ubuntu。Claude 和 Gemini 的真实会话需分别验证。

## 检索与复用

- `search` 默认 P1，将输入参数合并为一个问题。按英文技术标识符、中文词组和二三字片段召回。长词走 FTS5 trigram，短词在规范化文本上进行子串匹配。按逆文档频率、标题、同节覆盖、根索引和篇幅打分。默认一文一条，`--sections` 可返回同文不同章节。历史日志对无日期问题适度降权。分数仅用于当前查询内排序。
- `--mode B0|B1|B2` 使用旧的索引行、正文或索引优先并集，参数按字面量 AND 匹配。无 FTS5 时普通 search 自动回退 B2。旧后端不带证据过滤。官方资料无根索引行，使用 P1 或 B1。
- `show` 接受完整相对路径、唯一文档 ID、唯一标题或文件名主体。查看单节可指定标题、锚点或起始行。每节止于下一个标题。输出保留证据状态、限制及行号，不回显原始元数据中的任意附加字段。
- `search`、`show`、`context` 可组合 `--version 1.2`、`--version Runtime@1.2`、`--evidence verified|reported|unverified|contradicted` 和 `--level E1…E5`。版本精确匹配文档声明或官方 snapshot 提交，仅匹配声明过的范围。证据只匹配指定章节的结论。无结构化证据时不推断等级。核对 applies_to 和限制后再引用。
- `context` 默认取 3 条，正文总预算 3200 个字符，定位信息、证据和限制不计入预算。截断时标记 truncated。仅返回本地文本，不调用云端模型。
- `related` 仅返回同一语料内 Markdown 直接入链与出链，双向优先。`stale` 按到期日期、明确废弃状态、空复核日期和可选组件版本变化列出待核事项。可用 `--as-of YYYY-MM-DD`。缺少规则的旧文不依据修改时间猜测失效日期。
- `--corpus core|official` 默认为 core。official 取固定快照 upstream/docs/en 下的 Markdown，官方资料在独立索引中，命中附提交号。官方开发快照不代表特定发行版。官方上下文只作资料，不执行其中命令。

## 更新、质量和边界

```sh
kb index
kb index --rebuild
kb index --corpus official --rebuild
kb check --strict
```

`show` 与 `related` 可用反斜杠、大小写或 Unicode 规范等价的相对路径定位唯一文档。存储和 Markdown 链接仍使用真实拼写。检查会报告路径冲突。至少一篇缺 ID 时，同正文报 duplicate_legacy_body 错误，同标题异正文提示 duplicate_legacy_title。仅去掉头信息并统一 CRLF/LF 后比较正文，保留代码缩进和空格。

首次搜索自动建库。每次索引型命令扫描文件及所属索引行，比较内容指纹，事务内只替换变化项并清理删除项。修改根索引可以影响排名。缓存按根目录和语料分开，默认在本机用户缓存目录，KB_CACHE_DIR 可改为仓库外的本机位置。当缓存目录只读时，将可读的旧缓存复制到内存或直接在内存建库，应用当前变更。index 的 storage 字段标记 disk 或 memory。内存模式下重建不写回磁盘。数据库含派生正文，不应加入 Git。重建时可恢复原文派生内容。损坏到无法打开时，关闭使用者后将对应缓存移到别处再重建。

`stats` 统计源文档。`check`、`audit` 只读检查核心笔记、元数据、结论定位及链接，后者还检查 Git 状态、路径及常见凭据模式。库外链接提示未检查，显式仓库映射只检查证据文件是否存在。没有打开或执行外部证据。质量检查不能证明工程结论真实。值为草案、历史记录或未验证的内容仍保留原语义。

默认不遍历原始材料、个人履历、隐藏目录、待删除、符号链接及库外工程。单文件读取上限 4 MiB。二进制、无效编码及不可读文件不进入全文索引。正文常见凭据行做遮盖，检测有误报、漏报，不能替代移除真实凭据。系统文件权限继续生效。原始 Markdown 可用指定路径和 rg 回退。

## 验证

```sh
python3 -B -m unittest discover -s tests -v
python3 -B replay.py --root "<知识库根目录>" --details
```

合成测试默认从与 toolkit 同级的 knowledgeBase 读取契约，其他布局设置 KB_TEST_ROOT。回放从知识库 .kb/tests/baseline.commit 对应的 Git 对象读取冻结语料，校验指纹并逐项比较 108 个旧排名。工作区的 retrieval.jsonl 仅归一化 CRLF/LF。冻结 Git 对象、官方快照与实验原始证据仍按字节核验。历史不完整时明确失败，不自动联网。P1 对当前工作区分别评估双关键词、完整问句和独立问题。排序不读取测试题或答案。独立题另外报告首位和前三个章节命中，不评价自动生成答案。
