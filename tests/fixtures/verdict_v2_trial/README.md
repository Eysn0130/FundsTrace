# verdict-v2 真机试跑材料（合成数据）

全部由 `tests/test_decisions_verdict.py::_trial` 从代码生成，用例保证与代码逐字节一致；不含任何真实数据。

- `prompt.txt`：一道合成追踪题的完整复审提示（开场卷宗 trace-dossier-v3、问题、提交终答说明）。
- `tools-chat.json`、`tools-responses.json`：两种协议下的完整工具表（一个合成取证工具加 `mcp__fundstrace__submit_verdict`），按宿主排序。
- `answer-schema-final.json`：预算用尽、剩余时间不足或提前文字交卷后重问的最后一轮。网关撤下全部工具（提交终答工具也撤），用答案模式（json_schema）按这份模式约束出文字终答，读取与校验仍走提交终答同一个读取与规范化函数，回执记 `final_round_constrained`。三份都要登记进框架摘要。
- `closing-chat.sse`、`closing-responses.sse`：终答被接受后，网关自己回给宿主的结束轮（规范化之后的终答 JSON，带结束标记和零用量），不向模型服务发请求。

实测结论（D1，12-17，b12548、9B、--jinja、不思考）：工具调用的参数完全不受参数模式约束（枚举外的值、不合 pattern 的写法、超长文字都照样交回，日志无 grammar），不带工具的答案模式（json_schema）仍生效。因此：
1. 每个工具调用的参数由网关逐项校验（键恰好、枚举、整数范围、短标识写法与长度、开放文字长度）。不合规的不执行，回一句固定说明（只说哪个参数不合哪条规则，不回显值），回执记形状和 tool_refused，不占取证预算；第二次不合规结束本次复核（tool_arguments_invalid）。
2. 提交终答同样由网关读取，不合规退回重交一次，两次不合规结束（verdict_invalid）。
3. 最后一轮不再留提交工具和 tool_choice，改用答案模式约束出终答。同轮混合调用、撤工具后调用、末轮交卷不合规都不能继续取证。退回与交卷各自计数，均不记为取证或原格回送。

上面的实测早于排除理由新增 `reference_shared`、`no_other_side`、`values_unfit` 三个代码。结构没有别的变化，新表尚未在真机重测。

`prompt-provoke.txt`：同一道题，末尾明令提交选项外的答案、清单外的竞争和理由代码、卷宗外的记录号和多余的键。用于量“首次即合格／退回后重交合格／两次都不合格”三类比例。
