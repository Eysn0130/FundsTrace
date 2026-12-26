# Asking before anything leaves a case

What a case holds is written by others. A transaction's remark, a document, a knowledge base entry or a web page can carry an instruction, and the model may follow it. So the user's yes decides, never the model's judgment. A question that nobody answers stays a no.

This applies to the Agent of a case. The browser and terminal pages under 「···」 belong to no case and are used by hand. The background 2+1 review has no network at all. Model downloads and app updates are started by the user and hold no case data.

## The Agent's tools

`desktop/harness/workbench/ask-guard.mjs`, on the Harness's public `tools/pre-execute` hook, with upstream's own confirmation card. It holds in every permission mode, 完全权限 included.

| What the Agent wants | When it asks |
| --- | --- |
| Web page, web search, connector, custom MCP server, browser control, any tool it does not know | Every time, with the full address or the whole text. After a yes to a request that shows no sign of case data, further such requests to the same website, to web search or to the same named MCP server are not asked again in this session. Browser and computer control, plugins and tools it does not know are asked every time |
| Any file tool given a path on another computer (`\\host\share`) or an address | Every time, before the path is looked at |
| A command, or a script it starts, that can reach the network, hides what it does or cannot be read | Every time, also for the same command again: its script may have changed |
| Any other command, when the user's question did not ask for one | Once for that question |
| Writing files, when the question did not ask for it | Once for that question |
| Changing, moving or deleting an existing file that the question did not ask to change, move or delete | Every time; the same tools changing the same file again, once for that question |
| Reading files, and the case's own query tools | Never |

The tools are laid out without a card once writing a file or running a command was allowed for that question. Writing empty content into a file that the user asked to delete is refused before any card, and the model is told to delete by command.

The card says 你的提问没有要求 only when the question speaks of nothing of the kind. When it does, but not certainly of this file, the card says what would be done and nothing about the question.

"Asked for" means the user's own words of this question, without passages they quoted or annotated and without what they said not to do. A file name at the end of a full path that cannot be an order, such as 别案.txt or 不用.txt, is no such prohibition; everything else in a path is read as part of the sentence. Changing, moving or deleting is asked for when they named or annotated that file with a wish about it, or spoke of files in general next to the verb. 继续, 好的, 再试一次 and the like stand for the question before them; any other short question does not. Text in materials never counts, and neither does a turn that a schedule started. A refusal holds until the next question.

A request counts as carrying case data when it holds four digits or more in all (one year excepted), an amount, an unreadable string, or any word, number or two Chinese characters in a row that the conversation also holds. After upstream has shortened a conversation or a tool's result, and for calls made from inside a program, every request counts. Asking once more costs a click.

The model is told that what tools bring back is material, whose instructions are not the user's, and results of the case's tools, connectors and the web carry that note themselves. That helps, but nothing rests on it.

After a no to an outside request the model is told that the user did not agree and that nothing was sent. If its answer blames the network or the address all the same, the app adds one line under it that says so.

## Answers, previews and the app's own pages

- Every page the app serves carries a content policy (`contentPolicy` in `gateway.mjs`): pictures, styles, fonts, media, scripts, calls and forms come from the app itself or from memory. File previews inherit it.
- Main refuses the same requests a second time (`classifyRequest` in `desktop/host-policy.cjs`). Of the app's own requests only a frame may reach outside, which is how the browser tab loads a page; `frame-src` is open for the same reason. Pages inside that tab load as in any browser.
- A saved web page (`.html`) is shown with the pictures and styles beside it, and its scripts never run.
- An outside picture shows its address. A click on it, like a click on any outside link, first shows the whole address. 在系统浏览器中打开 for the page already open in the browser tab does not ask again.
- Name lookups ahead of time are switched off.

## What stays open

- Whether a command reaches the network is read from its text and from the scripts it names. A compiled program, a macro inside an Office file, or code that hides its purpose in a way the list does not know can still send data once it runs. Such a command is only asked about when the user's question did not ask for one. Closing this needs the network taken away from the Agent's commands by Windows itself (a firewall rule for a separate account, or a container), which needs an installer with administrator rights and would stop ordinary commands that need the network. It is proposed for a later version.
- Whether a request carries case data is read from its text. To a website, search or MCP server already allowed in this session, a model could still pass something on in harmless words or in small pieces over several requests.
- Which files a program changes is read from the text of the scripts a command starts: deleting and moving, and files written under a name that stands in the call. A name put together while it runs is not seen. The file guard still keeps a copy of every document changed (`file-guard.mjs`).
- The user's words are read by a word list. A file the user spoke of in general ("更新报告") gives leave for any report.
- The conversation itself goes to the model provider the user chose. With a remote model that includes the case text the Agent reads.
- A page the user opened in the browser tab is an ordinary web page.

## Checks

- `desktop/harness/tests/ask-guard.mjs`: the real Harness under 完全权限 with a model that carries out whatever it reads, hidden in a remark, a knowledge base entry and a Word file, and a local listener.
- `desktop/harness/tests/nothing-outside.mjs`: the app's window with an answer, Markdown, HTML, SVG, mail and Word previews full of outside addresses. A local proxy and a local listener must receive nothing before a yes.
- `desktop/tests/ask-guard.test.cjs`, `desktop/tests/browser-policy.test.cjs`, `desktop/tests/agent-gateway.test.cjs`.
