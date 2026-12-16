# WIP：区间闭合与余额精算重述（未合并，勿合入 main）

三个补丁依次对应本地分支 local/evidence-closure 的提交 e9141ab5、6ae067e5、74953dbc，基点 05bdbfe1＝main 423738b3 与 #208 头 11b0b52 的无冲突合并。
应用：`git checkout -b closure 11b0b52 && git merge <main 423738b3> && git am wip-evidence-closure/000*.patch`。
74953dbc 曾过 Fable 复审，但前提是 #208 v20 的判法；#208 已重做（v21，闭合口径 12-11 03:48Z 终裁），须改为直接调用同笔追踪线 v21 的共用闭合判定（带 C1–C6 原因码）后重审，旧审结论不能沿用。
另：与 main 上 #254 的 evidence_trace.py（按到账原件所写日期计窗）和两份测试冲突，接手时须合并。
