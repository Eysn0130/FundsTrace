# verdict-v2 真机试跑材料（合成数据）

全部由 `tests/test_decisions_verdict.py::_trial` 从代码生成，用例保证与代码逐字节一致；不含任何真实数据。

- `prompt.txt`：一道合成追踪题的完整复审提示（开场卷宗 trace-dossier-v1、问题、提交终答说明）。
- `tools-chat.json`、`tools-responses.json`：两种协议下的完整工具表（一个合成取证工具加 `mcp__fundstrace__submit_verdict`），按宿主排序。
- `tools-chat-final.json`、`tools-responses-final.json`：预算用尽的最后一轮只剩提交终答工具时的工具表。四份都要登记进框架摘要。这一轮网关另加请求字段 `tool_choice: "required"`（回执 added_fields 记 tool_choice），普通轮次不加。
- `closing-chat.sse`、`closing-responses.sse`：终答被接受后，网关自己回给宿主的结束轮（规范化之后的终答 JSON，带结束标记和零用量），不向模型服务发请求。

试跑要回答的问题：
1. 随包服务（b12548）上，工具调用的参数是否真的按 `submit_verdict` 的参数模式约束生成（取决于模板和 tool_choice）；不约束就如实记，收益靠网关校验加一次重交。
2. alpha.4 无界面入口收到结束轮后是否就此收尾、不再追加一轮。
3. 模型是否单独一轮提交。网关请求已带 `parallel_tool_calls: false`；万一同一轮出现两个调用，网关按现行规则整题拒收（记未送达），不退回重交。

`prompt-provoke.txt`：同一道题，末尾明令提交选项外的答案、清单外的竞争和理由代码、卷宗外的记录号和多余的键。配最后一轮工具表（只剩提交工具、tool_choice="required"）跑：交回的参数仍全在模式内，说明服务按参数模式在语法层约束了工具调用；出现越界值，说明没约束，靠网关退回加一次重交把关，如实记。
