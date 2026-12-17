# verdict-v1 真机试跑材料（合成数据）

- `prompt.txt`：一道合成追踪题的完整复审提示（开场卷宗 trace-dossier-v1＋问题＋终答说明），不含任何真实数据。
- `schema.json`：同一次调用交给复审服务的终答 JSON Schema（answer、confidence、basis、excluded、comment）。

两份文件由 `tests/test_decisions_verdict.py::_trial` 从代码生成，用例保证与代码一致。

试跑要回答的问题：随包 llama.cpp 服务能否把这份模式编成约束语法并返回合乎模式的回答。重点关键字是 `uniqueItems`、封闭的记录号 `enum`、`excluded` 里的嵌套对象，以及 `minItems`、`maxLength`。不能编译的关键字从模式里拿掉，改由程序侧的 `investigate.read_verdict` 自洽检查把关。
