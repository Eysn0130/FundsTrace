# 知识库 Windows 真机验收步骤（0.2.1，入口打开前）

用途：在无影 Windows 11 云电脑上，用正式候选安装包把知识库从下载模型到 Wiki 整理走一遍，拿到 GitHub 机器取不到的证据（真权重、16 GB 内存峰值、整条流程零外联）。
只用合成资料，不放任何真实案件材料。结果只记录摘要、位置、计数和数值，不记录资料原文和模型原答。

## 0. 准备

- 机器：16 GB 内存的 Win11 主机做一遍（测内存峰值）。8核32G 或更高配的主机可以再做一遍，对比速度。
- 账户：Windows 用户名用中文（例如 `张 三`）。无影只能用分配的用户登录时，建中文名本地标准用户，用 `runas` 以该用户在当前桌面启动安装器和应用，测完删除该用户和数据。安装路径选中文目录（例如 `D:\软件 测试\FundsTrace`）。
- 安装包：取入口打开那个 PR 实际登记上车的提交上 `windows-candidate.yml` 的候选安装包（运行号由协调者给出），核对 `windows-candidate.sha256` 后再安装。
- 合成资料：用 #291 分支 `codex/knowledge-weknora-win-1215` 的 `scripts/knowledge_lab/docs_fixture.py`、`fixtures.py` 生成。它们是合成的办公文档、PDF 和图片。另外手写两份 `.txt`／`.md`：一份写“转账”，另一份只写“汇款”，用来检验同义检索。
- 开一个 PowerShell 窗口，从第 1 步开始每 2 秒记录一次进程内存和网络连接，见第 8 步的脚本。

## 1. 安装与模型下载

1. 安装，启动，确认能进入工作台。
2. 点左下角的“模型下载”，四个文件都要下完：d1-2B、d3-nano、Qwen3.5-9B、Qwen3-Embedding-0.6B。记录以下内容：
   - 每个文件走的下载源（应先走 ModelScope）；
   - 用时；
   - 中途暂停再继续，能断点续传；
   - 全部完成后显示 4/4。
3. 另做一次：只删掉检索模型的文件，重新打开应用。预期：
   - 复审和对话照常可用；
   - 知识库页面提示“本机检索模型尚未下载完成”，有去下载的入口；
   - 导入和写笔记被拒绝。
4. 再做一次：只留检索模型，删掉 Qwen3.5-9B 的文件，重开应用。预期：
   - 上传资料时选“只建索引”，能完成，库里能搜到；这一步用来确认 WeKnora 建索引不会暗中调用对话模型；
   - 选自动提炼 Wiki 时，入口直接提示模型未就绪，不会在处理中途失败。
   做完把文件补回。

## 2. 进入知识库

1. 新建一个合成案件，打开左侧“知识库”。本案资料和通用资料两个库都能切换。
2. 用 `Get-NetTCPConnection -State Listen` 查 `fundstrace-kb.exe`、`funds-trace-llama-server.exe` 和后端监听的地址。预期全部只听 `127.0.0.1`。

## 3. 资料入库

1. 上传全部合成资料（txt、md、csv、docx、xlsx、pdf、图片），观察进度条，每个文件都要完成。
2. 再上传一批，进行到一半时点“取消”。预期：没有留下半份资料。
3. 再上传一批，进行到一半时在任务管理器里结束 FundsTrace，然后重新打开。预期：
   - 提示上次任务被中断；
   - 库停在中断前的版本；
   - 重新上传能完成。
4. 上传一个损坏的 PDF（随便截断一个文件）。预期：给出明确的失败原因。

## 4. 检索

1. 搜“转账”，两份同义资料（写“转账”和写“汇款”的）都要能搜到，后者靠向量检索命中。
2. 停掉检索模型进程（与 9B 同名 `funds-trace-llama-server`，按命令行里的 `--alias qwen3-embedding-06b` 区分），再问一次。预期：模型自动重新加载后返回结果，或者明确报错，不能悄悄退回只用关键词。

## 5. 对话查证

1. 在 Agent 面板选“知识库查证”，问一个合成资料里有答案的问题。预期：回答带出处，点出处能回到原文位置。
2. 问一个资料里不存在的编号（例如 `ZZ-9999`）。预期：不编答案，提示原文中找不到。

## 6. Wiki 整理

1. 上传资料时勾选自动整理，或对单篇点“提炼 Wiki”。预期：后台有进度，能取消。
2. 整理进行中，在 Agent 面板发一条普通对话；另做一次整理中途在任务管理器里结束 FundsTrace 再重开。预期：
   - 对话立即得到响应；
   - 整理暂停，对话结束约 20 秒后自动接着做（被打断的那次模型请求从头重算；整理全程在 CPU 上本来就要数分钟，记下任务日志里各次请求的预填和生成用时）；
   - 最终整理完成，不丢页、不重复；
   - 中途结束软件那次：重开后提示上次任务被中断，库停在整理前的版本，重新整理能完成。
3. 打开整理出的页面。预期：
   - 页面标明“模型提炼”；
   - 有来源链接；
   - 能编辑；
   - 在历史里能退回编辑前的版本。
4. 两项导出：Markdown 副本、离线阅读器，都能生成并打开。

## 7. 删除与卸载

1. 删除这个合成案件。预期：它的资料库文件夹进入回收站。
2. 卸载（不勾选删除数据）。预期：数据目录保留，进程全部退出。

## 8. 内存峰值与零外联（全程记录）

在第 1 步模型下载完成之后开始记录。下载阶段连接 ModelScope 和 Hugging Face 是预期的，不计入外联。

```powershell
$names = 'FundsTrace','funds-trace-backend','funds-trace-llama-server','fundstrace-kb','fundstrace-review-node','node'
$log = "$env:USERPROFILE\Desktop\kb-acceptance.csv"
while ($true) {
  $t = Get-Date -Format o
  foreach ($p in Get-Process -Name $names -ErrorAction SilentlyContinue) {
    $remote = (Get-NetTCPConnection -OwningProcess $p.Id -ErrorAction SilentlyContinue |
      Where-Object { $_.RemoteAddress -notin '127.0.0.1','::1','0.0.0.0','::' -and $_.State -ne 'Listen' } |
      ForEach-Object { "$($_.RemoteAddress):$($_.RemotePort)" }) -join ' '
    "$t,$($p.Name),$($p.Id),$($p.WorkingSet64),$($p.PrivateMemorySize64),$remote" | Add-Content $log
  }
  Start-Sleep 2
}
```

需要报告：
- 开着一个合成案件、在 Agent 面板对话中做知识检索时，9B、检索模型和 FundsTrace 自身（主进程、后端、引擎）的内存合计，与 9B 单独运行时（约 8.7 GiB）对照。
- 第 5、6 步同时进行时的内存峰值，即 9B 对话加检索模型加引擎建索引。按进程分开报，并报总和和当时系统可用内存。
- 后台复核查本案知识库（第二段）进行中：9B 复核在跑，同一案件的知识库开着引擎（前台检索刚用过），复核用 `lookup` 做关键词检索和取 wiki 页。此时检索模型不应出现，`lookup` 不另起进程。按进程分开报峰值和总和。
- `remote` 只采样 TCP。按进程树、路径和启动时间确认归属，覆盖后端、知识库 worker、`fundstrace-kb`、`funds-trace-llama-server`、普通 `node`、查证使用的专用 `fundstrace-review-node` 及其子进程。以上进程及渲染进程出现外联就记录时间、进程并停止验收。主进程只允许核实为更新检查的 `https://analytix.top/fundstrace/latest.yml` 或用户确认后对应的安装包下载。按进程、目标主机、路径与操作核对，仅有 CDN 地址或无法归属时不能判通过。该例外不适用于查证子进程。
- W2 须在隔离 Windows 环境记录含 DNS、UDP 的全程流量。单独跑 `scripts/knowledge/smoke_engine.py` 能覆盖上传、索引、检索和导出，不能证明知识库问答零外联。还须从面板实际发起合成查证，核实专用 DSH 进程启动、工具调用、原文回读和答复返回，关联全程进程树和抓包。未启动、漏记短命进程或只取得 TCP 采样时均记未验。

## 9. 交回

按步骤编号写成 ✓／✗ 和数值，失败项附屏幕截图（截图里不能有资料原文以外的个人信息）。另附第 8 步的 CSV 摘要（每个进程的峰值，以及外联计数）。
