# 桌面传输压缩器

在独立 Worker 中使用单实例，串行处理文件。`encoder.rs` 以 Rust `no_std` 实现导出接口、内存分配、边界检查、压缩级别和收益决策，`encoder.c` 调用 [Zstandard v1.5.7](https://github.com/facebook/zstd/tree/v1.5.7) 官方 C 算法。两者静态链接到无宿主导入的 WebAssembly，线性内存按需增长，最多 80 MiB。上游 [BSD 许可证](ZSTD-LICENSE.txt) 随模块分发。

## 调用约定

1. 调用方先检查原始字节数 `n` 为 1 到 32 MiB 内的整数。调用 `input(n)` 获得可写地址，将原件复制到 `new Uint8Array(memory.buffer, ptr, n)`。地址为零时读取 `status()`，结束本次尝试。
2. 调用 `encode(n, level)`。级别 6 偏重速度，光传专用构建还允许级别 18，其他输入选择级别 9。单线程编码，级别 18 使用 `windowLog=23`、`hashLog=21`、`chainLog=22`，其余使用 `windowLog=21`，不在帧头写原文大小，须另传原文长度及摘要。
3. 返回地址非零时，按 `size()` 读取输出。内存增长可能使先前的视图失效，须重新访问 `memory.buffer`，通过 `.slice()` 复制成独立结果。返回零时按下表处理。
4. 在 `finally` 内调用 `clear()` 擦除输入、输出、压缩工作区并重置状态。再次压缩时需重新输入原件。释放实例后由运行时回收线性内存。

| status() | 含义 |
| --- | --- |
| 1 | 可使用本次压缩结果 |
| 0 | 未达到压缩收益，或长度不足 4 KiB，或实例刚被清空 |
| -1 | 输入长度或调用顺序错误 |
| -2 | 内存扩展失败 |
| -3 | 编码失败或工作区超过预算 |

使用 `sh build.sh --optical` 生成桌面静态光传编码器，按屏数另行决策。默认构建用于联网传输。默认构建下，原件不超过 15 MiB 时，必须至少节省 `max(1024, ceil(3*n/100))` 字节，否则可直接使用原件。大于 15 MiB 时，只有压缩后不超过 15 MiB 的结果可发送。编码期间输出区额外预留 129 KiB，供 Zstandard 完成临近上限的数据块。完成后仍按原预算判断，超过预算的帧不会返回给调用者。超过上限时由上层阻止发送。

## 重建与验证

使用 Python 3、LLVM clang 20.1.8、Rust 1.97.0 的 `wasm32-unknown-unknown` 目标、rust-lld 和 Node.js 22.22.1。若已安装独立 wasm-ld，可省略 RUST_LLD。默认构建从 GitHub 获取固定标签的公开归档，离线重建可将 `ZSTD_ARCHIVE` 设为同一归档的绝对路径。脚本核对 SHA-256 后调用上游 `combine.py`，只链接单线程压缩路径。

```sh
export RUSTUP_TOOLCHAIN=1.97.0
export CLANG=/opt/homebrew/opt/llvm@20/bin/clang
export RUST_LLD="$(rustc --print sysroot)/lib/rustlib/$(rustc -vV | sed -n 's/^host: //p')/bin/rust-lld"
sh build.sh
node bench.cjs
```

`bench.cjs` 在本地验证尺寸和收益边界，用 Node 原生实现解压合成样本并逐字节核对。时间取三次中位数，`wasmMs` 含复制和清理，`encodeMs` 仅计压缩调用，`nativeMs` 为 Node 原生完整压缩。WASM 超过输出预算会提前停止。测试不含 Worker 启动、网络、扫码或微信真机耗时。

- 源码归档 SHA-256 为 `37d7284556b20954e56e1ca85b80226768902e2edabd3b649e9e72c0c9012ee3`。
- 本次构建 `zstd-encoder.wasm` 为 420,407 字节，SHA-256 为 `5fbb43a587f1de49d83ae4bdf2c12f6df45a7bc7c28d131107d3c7ec3f128703`。

## 离线传输

运行 `sh build.sh --optical` 生成 `static/zstd-encoder.wasm`。传输页只使用同源静态资源。该构建允许输出比原文短任意正字节数的候选，屏数由 Rust 传输引擎实际比较。原中转模块仍然用无参数命令构建，保留原有收益门槛。
