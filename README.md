# toolkit

用过的工具的归档目录。目的是把散落在各个项目里的脚本集中起来，方便以后查找和复用。

## 约定

每个工具一个独立文件夹，文件夹内包含：

- 工具本体（脚本 / 程序）
- `README.md` 使用说明，至少说明 **用途** 和 **局限**

从其他项目归档的工具，其原始文件仍留在各自的项目里；改 bug 请改源仓库再同步过来。直接在本目录创建的工具以本目录为维护位置。

## 常用工具

| 工具 | 用途 | 来源 |
| --- | --- | --- |
| [kb](kb/) | 五类笔记与官方资料的离线章节检索、上下文、关联、复核与质量检查 | 本目录维护，配套知识库 .kb/README.md |
| [onnxops](onnxops/) | 静态统计 ONNX 节点，附 Ubuntu 安装教程及独立验收脚本 | 本机 onnxops 移植，本目录维护 |
| [camera_capture](camera_capture/) | 用 OpenCV 从摄像头拍一张照片，或按指定帧率拍摄指定张数 | 本目录新建 |
| [git_repos](git_repos/) | 跨平台扫描目录中的 Git 仓库并汇总未提交与未跟踪内容 | 本目录新建 |
| [disk_cache_audit](disk_cache_audit/) | 只读统计 Linux 用户目录和常见缓存，标记清理风险 | 本目录新建 |
| [disk_usage](disk_usage/) | 查询文件系统容量和指定目录下最大的文件、子目录 | 本目录新建 |
| [bmp_to_png](bmp_to_png/) | 将 24/32 位 BMP 截图转换为 PNG | Azul_SDL2 |

## 历史归档

以下脚本针对 Google C++ Style Guide 中文版的特定 PDF 或 RST 文件清单，保留供原任务复现，不作为通用转换入口。当前环境缺少其 Python 依赖，未重新完成端到端转换。

| 工具 | 原任务 | 主要限制 |
| --- | --- | --- |
| [pdf_to_md](archive/pdf_to_md/) | 从指定中文 PDF 恢复章节 Markdown | 字体 CID 映射、版式阈值和章节映射写死 |
| [rst_to_md](archive/rst_to_md/) | 转换指定 Sphinx RST 文件集 | 文件清单、输出名和引用解析规则写死 |
