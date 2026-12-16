# E 线探针（全部合成数据）

复现“账号/卡号被当成不同主体”的现状。基线 main 6f5956a。

用法：把脚本复制进仓库 `tests/`（文件名改成 `test_*.py`），运行
`.venv/bin/python scripts/test.py tests/test_xxx.py -q -s`，看打印的节点、连线和笔数；跑完删除，不入库。

- probe_identity.py：S1–S9（本方侧换卡、缺列、缺格、两份导出；对方侧同名）。
- probe_identity2.py：P1–P5（对方账号/卡号两列、带流水号的两份导出、对方两种写法、交错行）。
