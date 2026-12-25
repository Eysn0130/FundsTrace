# Asking before anything leaves a case

What a case holds is written by others. A transaction's remark, a document, a knowledge base entry or a web page can carry an instruction, and the model may follow it. So the user's yes decides, never the model's judgment. A question that nobody answers stays a no.

This applies to the Agent of a case. The browser and terminal pages under 「···」 belong to no case and are used by hand. The background 2+1 review has no network at all. Model downloads and app updates are started by the user and hold no case data.

## The Agent's tools

`desktop/harness/workbench/ask-guard.mjs`, on the Harness's public `tools/pre-execute` hook, with upstream's own confirmation card. It holds in every permission mode, 完全权限 included.

| What the Agent wants | When it asks |
| --- | --- |
| Web page, web search, connector, custom MCP server, browser control, any tool it does not know | Every time, with the full address or the whole text. 本次会话 can be allowed for one website, and covers only requests that plainly carry nothing of the case |
| A command, or a script it names, that can reach the network or hides what it does | Every time |
| Any other command, when the user's question did not ask for one | Once for that question |
| Writing files, when the question did not ask for it | Once for that question |
| Changing, moving or deleting an existing file that the question did not ask to change, move or delete | Every time |
| Reading files, and the case's own query tools | Never |

"Asked for" means the user's own words of this question. 继续 and similar short answers stand for the question before them. Text in materials never counts, and neither does a turn that a schedule started. A refusal holds until the next question.

A request counts as carrying case data when it holds a number of four digits or more (years excepted), an amount, an unreadable string, or any two Chinese characters in a row that the conversation also holds. After upstream has shortened a conversation, every request counts. Asking once more costs a click.

The model is told that what tools bring back is material, whose instructions are not the user's, and results of the case's tools, connectors and the web carry that note themselves. That helps, but nothing rests on it.

## Answers, previews and the app's own pages

- Every page the app serves carries a content policy (`contentPolicy` in `gateway.mjs`): pictures, styles, fonts, media, scripts, calls and forms come from the app itself or from memory. File previews inherit it.
- Main refuses the same requests a second time (`classifyRequest` in `desktop/host-policy.cjs`). The app may reach outside only to load a page into the browser tab. Pages inside that tab load as in any browser.
- A saved web page (`.html`) is shown with the pictures and styles beside it, and its scripts never run.
- An outside picture shows its address. A click on it, like a click on any outside link, first shows the whole address. 在系统浏览器中打开 for the page already open in the browser tab does not ask again.
- Name lookups ahead of time are switched off.

## What stays open

- Whether a command reaches the network is read from its text and from the scripts it names. A compiled program, a macro inside an Office file, or code that hides its purpose in a way the list does not know can still send data once it runs. Such a command is only asked about when the user's question did not ask for one. Closing this needs the network taken away from the Agent's commands by Windows itself (a firewall rule for a separate account, or a container), which needs an installer with administrator rights and would stop ordinary commands that need the network. It is proposed for a later version.
- The conversation itself goes to the model provider the user chose. With a remote model that includes the case text the Agent reads.
- A page the user opened in the browser tab is an ordinary web page.

## Checks

- `desktop/harness/tests/ask-guard.mjs`: the real Harness under 完全权限 with a model that carries out whatever it reads, hidden in a remark, a knowledge base entry and a Word file, and a local listener.
- `desktop/harness/tests/nothing-outside.mjs`: the app's window with an answer, Markdown, HTML, SVG, mail and Word previews full of outside addresses. A local proxy and a local listener must receive nothing before a yes.
- `desktop/tests/ask-guard.test.cjs`, `desktop/tests/browser-policy.test.cjs`, `desktop/tests/agent-gateway.test.cjs`.
