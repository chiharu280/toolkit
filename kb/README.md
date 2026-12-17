# kb · 离线工程知识检索

Markdown 与 Git 保存原文和历史。kb 从五类目录发现 Markdown，按 CommonMark 标题建立本机 SQLite FTS5 索引，另提供独立的官方资料语料。工具由本仓库维护，无网络请求、模型下载、向量服务或常驻进程。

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

需要 Python 3.10+、带 trigram 的 SQLite FTS5 以及 [pyproject.toml](pyproject.toml) 列出的依赖。已有依赖时可运行 `python3 -B kb`。建议在独立环境中从本目录安装，依赖与构建工具已在环境中时可离线执行下列命令。

```sh
python -m pip install --no-index --no-build-isolation --no-deps .
```

把虚拟环境中的 kb 入口加入当前用户 PATH。Windows 使用对应的 Scripts 入口。无需修改系统 Python。配置文件可放在 Linux 的 `$XDG_CONFIG_HOME/engineering-kb/config.json`（默认 `~/.config`）、macOS 的 `~/Library/Application Support/engineering-kb/config.json` 或 Windows 的 `%APPDATA%/engineering-kb/config.json`。也可指定 `--config` 或 KB_CONFIG。只需填写本机路径。

```json
{
  "root": "/local/path/knowledgeBase",
  "repositories": {"toolkit": "/local/path/toolkit"}
}
```

根目录优先采用 `--root`，其次显式配置、KB_ROOT、默认配置和当前目录。根目录需有 INDEX.md 及 .kb/schema.yaml。普通 Markdown 可不含 YAML，access.classification 只描述资料性质。无需文档清单。版本变更不影响检索。可用 `kb doctor` 检查实际根、工具箱和 SQLite 支持。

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

首次搜索自动建库。每次索引型命令扫描文件及所属索引行，比较内容指纹，事务内只替换变化项并清理删除项。修改根索引可以影响排名。缓存按根目录和语料分开，默认在本机用户缓存目录，KB_CACHE_DIR 可改为仓库外的本机位置。当缓存目录只读时，将可读的旧缓存复制到内存或直接在内存建库，应用当前变更。index 的 storage 字段标记 disk 或 memory。内存模式下重建不写回磁盘。数据库含派生正文，不应加入 Git。重建时可恢复原文派生内容。损坏到无法打开时，关闭使用者后将对应缓存移到别处再重建。

`stats` 统计源文档。`check`、`audit` 只读检查核心笔记、元数据、结论定位及链接，后者还检查 Git 状态、路径及常见凭据模式。库外链接提示未检查，显式仓库映射只检查证据文件是否存在。没有打开或执行外部证据。质量检查不能证明工程结论真实。值为草案、历史记录或未验证的内容仍保留原语义。

默认不遍历原始材料、个人履历、隐藏目录、待删除、符号链接及库外工程。单文件读取上限 4 MiB。二进制、无效编码及不可读文件不进入全文索引。正文常见凭据行做遮盖，检测有误报、漏报，不能替代移除真实凭据。系统文件权限继续生效。原始 Markdown 可用指定路径和 rg 回退。

## 验证

```sh
python3 -B -m unittest discover -s tests -v
python3 -B replay.py --root "<知识库根目录>" --details
```

合成测试默认从与 toolkit 同级的 knowledgeBase 读取契约，其他布局设置 KB_TEST_ROOT。回放从知识库 .kb/tests/baseline.commit 对应的 Git 对象读取冻结语料，校验指纹并逐项比较 108 个旧排名。历史不完整时明确失败，不自动联网。P1 对当前工作区分别评估双关键词、完整问句和独立问题。排序不读取测试题或答案。独立题另外报告首位和前三个章节命中，不评价自动生成答案。
