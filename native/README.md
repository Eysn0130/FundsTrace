# Rust 模块

`native/` 编译成一个 Python 扩展 `app/_native`，供 `app/` 里的热点代码调用：

- `src/staged.rs`：导入暂存的编码、解码和压缩，对应 `app/import_staging.py`。
- `src/sheet.rs`：读取 XLSX 的单元格和共享字符串，对应 `app/xlsx_cells.py`。只办结文本、空格和不带日期格式的普通数字；日期、公式、错误值、布尔和带格式的文本把原 XML 交给 openpyxl 解析。工作簿结构、样式和行以外的内容始终由 openpyxl 读。注释、CDATA、非 UTF-8、行列次序颠倒等少见写法，以及单行、单条字符串或表头表尾超过 16 MB 的，整张表改由 openpyxl 重读。

- `src/analysis/`、`balances/`、`physical.rs`、`mirror.rs`、`coincidences.rs` 和 `trace_windows/` 负责资金分组、路径、账本、同笔候选和追踪窗口。
- `bank/`、`ledger_index.rs`、`audit.rs` 与 `identity.rs` 读取来源证据、压缩同一事务内的重复内容，并按原口径生成审核摘要。
- `payment.rs`、`chronology.rs`、`evidence/` 和 `budget.rs` 分别负责支付判断、精确次序、模型取证及资源分配。契约和测试见[大案计算说明](../docs/rust-compute.md)。

安装版要求计算内核可用。导入暂存与工作簿解码保留原来的 `Declined` 路径。精算、原始字段校验、事务、回滚、竞争范围和标定口径均须与既有业务契约一致。源码可以用独立的 Python 和 SQL 读法作差分对照。

已知差异：

- 内存耗尽到连几十字节的小块都申请不到时，Rust 会直接结束进程，Python 则报内存不足。随数据增长的缓冲都先试着申请，不会走到这一步，剩下的是对象构造中的零星小块。
- 内存紧张时，Rust 版可能比 Python 版早一点报错，两边都不写入数据。
- 一个工作簿同时有两处问题，例如第一张表超列、后面的表又损坏时，两种实现都拒绝，但先报的那一处可能不同：openpyxl 打开文件就查各表的范围，Rust 读到那张表才查。读行出错时会补查各表的范围，用 Rust 不会因此让多文件导入多停。超行、超列先报时不补查，失败类别仍可能不同：Rust 报文件问题，openpyxl 可能报原因不明。

## 编译

装好 [rustup](https://rustup.rs) 后运行，工具链版本由 `rust-toolchain.toml` 指定并自动下载，依赖按 `Cargo.lock` 的摘要核对：

```sh
.venv/bin/python scripts/build_native.py
```

源码可以不编译，用来运行独立的 Python 参照读法。改过 `native/` 或拉了新代码要重新编译：源码运行时模块与 `native/` 的摘要不符按缺模块处理，设为 `1` 时不启动。桌面打包（`scripts/build_desktop_backend.py`）会自动编译，包里缺模块则构建失败。

## 开关

环境变量 `FUNDS_TRACE_NATIVE` 在启动时读一次。

| 值 | 源码 | 已打包桌面 |
| --- | --- | --- |
| `1` | 要求匹配源码摘要的 Rust 模块 | 要求 Rust 模块 |
| `0` | 运行 Python 参照读法 | 暂存与工作簿解码可用 Python，计算内核仍要求 Rust |
| 不设 | 优先加载匹配的 Rust 模块，缺少时用 Python | 计算内核仍要求 Rust |

2026-12-24 改为开：Windows 验收机上用安装包以 `1` 和 `0` 各导入一遍合成材料，查回的流水逐笔比，不同 0 条；上面的已知差异裁定可以接受。改动两种实现的任何一边后重做这一对照。读取 XLSX 还要在存有真件的授权主机上逐格比过，零差异才算通过，输出只有计数、位置和类型，不含文件名和内容。交回 openpyxl 的工作表和字符串表另有计数，不为零说明这些没有真正比到 Rust：

```sh
.venv/bin/python scripts/compare_workbooks.py 目录或文件 ...
```

开满一个发行版且没有切回的理由后，删掉开关和对应的 Python 实现。

## 增加一个函数

1. 先有 Python 版和它的用例，再写 Rust 版，接口接收和返回 Python 对象，不设中间表示。
2. 与 Python 版不能保证一致的输入抛 `Declined`。
3. 在 `tests/test_native_*.py` 里对拍：正常值、边界值、损坏输入，比较类型、键序、正负零和报错。
4. 量完整的用户操作，不只量函数本身，结果写进[性能记录](../docs/performance.md)。
5. 新增依赖写进 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)。

[Rust module 工作流](../.github/workflows/native.yml)在 Windows、macOS、Linux 上编译并对拍，再在 Windows 和 macOS 上打包后端、启动一次。它不在 `PR required` 里，合并前单独看结果。
