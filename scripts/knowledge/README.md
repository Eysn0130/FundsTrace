# 知识库引擎构建

`build_engine.py` 按 `upstream.json` 锁定的 WeKnora Lite 提交构建知识库引擎，由 `.github/workflows/knowledge-engine.yml` 在 GitHub 托管的 Windows 机器上运行（不进 `PR required`）。

- 源码用 git 按提交号取，模块按 `go.sum` 核对（`-mod=readonly`），Windows 上的 Go 与 GCC 按 SHA-256 下载核对。
- 上游源码目录不改。`overlay/` 下的文件经 Go 官方 `-overlay` 参数替换对应上游文件，原文件与替换文件都按摘要核对。
- 现有一处替换：`internal/agent/tools/data_analysis_xls.go`。原文件只在上游 Agent 的数据分析工具里把旧版 `.xls` 转成 `.xlsx`，为此链接 GPL-3.0 的 `github.com/shakinm/xlsReader`。替换后**该 GPL 组件未编入、未分发**，引擎内的旧版 `.xls` 转换不可用；知识库不调用这个工具，Office 文件由 FundsTrace 自己在本机解析，知识库导入不接受 `.xls`。构建按模块清单和二进制符号双重断言它不在引擎里。
- 许可：每个链接进来的 Go 模块按其许可文件分类，GPL/AGPL/LGPL、未知或缺许可文件即失败。唯一例外 `github.com/asg017/sqlite-vec-go-bindings v0.1.6`（模块不带许可文件），按上游 sqlite-vec v0.1.6 的 MIT/Apache-2.0 双许可推定，例外精确到版本与 `go.sum` 摘要，随包附两份许可全文；发布复核时作为已知事项列出。
- `--twice` 用新缓存再编一次比对摘要；不一致时以首次摘要为候选并给出警告。
- 产物：`fundstrace-kb.exe`、jieba 词典、`config/`、`migrations/`、`licenses/`（WeKnora 许可与通知、每个 Go 模块的许可原文）和 `receipt.json`（各文件大小与 SHA-256、模块与许可清单）。

本机检查：`python scripts/knowledge/build_engine.py build --work <空目录> --out <不存在的目录>`（非 Windows 只用于自查，不能用于打包）。
