# 循迹知识库 · Windows 独立试用

这是 FundsTrace 的独立开发候选。通过原有 Electron 工作台、设置、通知和主页 Agent 验证知识库。只面向指定的 Windows 11 x64、8 个逻辑处理器、32 GiB 内存、本地合成样本。规格检查不能识别具体云机，真实案卷不得进入此演示。正常安装、发布、CI、0.2.1 交付和三域后台模型入口均不引用本目录。

## 从首页到核对原文

1. 在已准备好的目录双击 `launcher.cmd`。启动器打开合成演示，优先采用 `testdesk`，未预置时用空库 `test2`。点左侧书本。左上库名可切换「本案知识库」和「通用知识库」。两库分别保存原件、知识页、索引、整理信息和历史。只有指定的合成案可以访问这两个演示库。
2. 从库名菜单导入，也可按 Ctrl O、拖入或点「原始文档」列表上方的加号。预检会标明原文位置数、分段数、识别页及文件问题。可单独取消勾选。列表顶部加号在文档列表用于导入，其余列表用于写笔记。混合批次只处理确认过的合格文件。全部选中文件通过检查才切换当前版本。
3. **自动提炼 Wiki** 会建立索引并生成知识页和关联。**先建索引** 只在本机分块和向量化，可立即用于检索和主页查证。之后进入「原始文档」，选择目标，点「提炼 Wiki」。这一步复用原登记，避免重复导入。CPU 上长文自动提炼可能需要几十分钟。任务期间可在同案浏览，切案、刷新或关闭进程会中断未完成的操作。
4. 查看知识页，点出处并排对照，或左侧「原始文档」将来源放在中央。PDF 可放大原页，Word 按段落、表格行回查，Excel 显示工作表、行号、列号和格号。扫描页可「图文对照」，保留原始识别间距。阅读和检索时只收紧汉字之间的空格，编号、数字、换行和原件字节不变。识别文字仅辅助检索，须对照原图。知识文档独立于流水数据。
5. **在循迹主页问答**。打开原有 Agent 的模型菜单，显式选择查询范围和本机 9B 或 4B。已安装 9B 时优先本案 9B。资料页当前打开的库和问答所选范围各自独立。每题写清完整问题，例如“QH-RX-739 退款金额，是否到账，补件代码。请列出来源。”通用规则只作参考。点击底部引文打开对应库中的原文。完整编号在所读片段和原文能够唯一定位时显示对应位置，可「查看全文」。有同名或歧义时核对完整来源，旧版本链接会提示重新查证。
6. 「待核对」先显示原文摘录。点「对照草稿与原文」查看生成草稿和风险提示。可定位已识别的疑点并查看草稿源码。可摘录到笔记、只保留原文、放回待核对。已处理的决定只对该页该修订和原文范围生效。识别稿、模型输出及人工笔记不能据以推断已到账、已获批或存放地点。校验针对有限的已知问题，生成内容仍需核实。
7. 知识图谱以正文出链和反链为主，另列同源虚线。可按类型过滤、按节点定位、看一度或二度关联、拖动和缩放。双击节点阅读，Home 复位。「查关联」在当前可见范围内沿正文引用找最少步数，可逆向浏览，箭头保留真实引用方向。相同来源不等于互相引用，图谱不认定交易、身份或收付。
8. 收件箱列待整理条目。「全部条目」排除归档。Ctrl 点选、Shift 连选、列表内 Ctrl A 全选。收藏、标签、自定义属性和已存搜索用于个人整理。归档不改变原文、查证和导出范围。
9. Ctrl K 打开操作或条目，Ctrl F 查当前页或图谱，Ctrl Shift F 搜全库，Alt 左右键前进后退。Ctrl 1、2、3 分别切换导航、列表和属性。省略号菜单可用上下键、Home 和 End 定位，Esc 返回按钮。拖动分隔线，聚焦后用方向键、Home 或 End 调整，双击复位。右上角收放属性。左下齿轮中的「知识库」统一调整字号、加宽、紧凑列表、栏宽和下一批提炼模型。配色和通知沿用循迹。
10. 「页面历史」按行对比修改，恢复人工笔记会再写一版。库名菜单的「整库历史」会一起切换原件、笔记、索引、Wiki 和图谱。可多步撤回、逐次恢复。撤回后提交新修改，旧路线可在「保留的历史」切回。存储摘要按不同快照计量，排除模型和独立导出。个人整理信息、既有问答和导出不会随内容撤回。

## 两种本机导出

- 「导出知识库」可选择 Markdown 目录。每种实际使用的分类生成一个 [Tolaria 类型定义](https://github.com/refactoringhq/tolaria/blob/v2026-12-04/site/guides/create-types.md)。清单分别记录正文、类型文件和双链。不含附件、数据库和未采用的生成草稿。尚未提炼的原文不会自动变成 Markdown。若在 `desktop-reference/tolaria.exe` 预置了与 `upstream.json` 匹配的官方程序，可直接用它打开独立副本。Ctrl 加单击打开双链，副本不会写回循迹。
- 选择离线 HTML 生成自包含的只读文件。含当前所有文档文字、已发布知识页、归档内容、标签和识别稿。附上 PDF 原页和图片预览需要主动勾选。预览可能包含所有可见内容。预览编码合计上限 30 MiB，快照 JSON 上限 48 MiB。副本需按原件同样保管。使用支持原生弹出菜单的现代浏览器，本地文件禁用连接和外部脚本。离线收藏和阅读设置仅本次生效。产品导出只含当前版本，交付的五个历史切片仅使用已知合成样本单独封装。

## 中央阅读与编辑

- 创建个人笔记后默认就地编辑。输入 `/` 插入标题、引用、列表、清单、表格、分隔线或代码。可拖动块手柄，或按 Ctrl Shift 加上下键移动。选中文本后可用浮动工具栏。Ctrl Shift M 高亮，Ctrl T 切换核对项。输入 `[[` 或 `@` 从当前版本选择页面，Ctrl 加单击打开双链。按 Ctrl 加反斜杠在富文本和源码间切换，眼睛按钮预览，Ctrl S 发布笔记修订。
- 新表格首行作为标题，旧表格保留原来的空表头。编辑器保留可在 Markdown 中表达的结构。按纯文本粘贴，未引入远程图片、任意 HTML、嵌入或附件写入。富文本库对 Markdown 的转换[可能有损](https://www.blocknotejs.org/docs/features/export/markdown)。先对照来回转换的结构，有差异的文本留在源码编辑。保留的是内容语义，编辑后列表符号、空行和表格间距可能规范化。
- 行内代码、围栏代码、缩进代码和转义示例里的双括号保持原样。界面和本机适配器共用 CodeMirror 已带的 Lezer Markdown 解析器。仅含代码或转义候选的正文会额外启动固定 Node 来判断哪些位置属于链接，输入走标准输入，只返回位置标记。后续批次若会改变已签收人工笔记的链接目标，保留旧批次。
- 在原文中选取能在该物理段唯一定位的一段文字，点「引用选段」可建立带字位的笔记。选段横跨多个引擎摘要时保留相关双链。未选取时引号按钮引用整段或表格整行。超过单篇容量的内容需要缩短，不自动截去结尾。
- 同一完整编号的大小写只有在库内登记拼写唯一、工具实收片段含原拼写时才可在答复中校正。问句不充当肯定的办理依据。没有对应原件的显式文件名不列为正式引文。
- 草稿只在本机暂存，不算入图谱或正式修订。每个库当前修订保留一份未完成草稿。问答取证不采用人工笔记里的断言。仅大小写不同的唯一链接按引擎出链在当前版本中解析，存在同名歧义时拒绝保存。不去前导零，不更改原始快照。

## 接入方式与范围

- `desktop.py` 只在独立的合成源码副本接入 sidecar、左栏与知识界面、Electron 主进程、Agent 工作台 Host、隔离设置和引文跳转。按原始副本和唯一锚点改写，匹配失败就停下检查。主 checkout、默认 Provider、安装版、CI 与 0.2.1 交付线没有引入这些入口。
- [WeKnora Lite](https://github.com/Tencent/WeKnora/tree/v0.9.1) 原样编译，提供文档、检索、Wiki、修订、双链以及 [MCP](https://github.com/Tencent/WeKnora/blob/v0.9.1/website-docs/03-features/08-mcp.md)。SQLite FTS5 与本地向量索引不要求 Docker、外部数据库或 Neo4j。实验在本机解析表格并保留原始位置，设置 `DUCKDB_SKIP_EXTENSION_LOAD=1` 关闭无关扩展加载。
- [DeepSeek Harness](https://github.com/deepseek-ai/DeepSeek-Harness) 沿用 FundsTrace 固定的 0.2.3-alpha.4、Node 24.22.3、锁文件及库存校验。前台沿用现有合成工作台，按案加载公开的模型适配器与 preset。每个问题在独立的 DSH headless 配置中，只开放 `search_knowledge`、`read_document`、`wiki_search` 和 `wiki_read_page`。旧对话、运行通知、其他 Agent 工具不转发给这条本地证据查询。会话可以换模型，当前只按最近一条 1 至 600 字的真实用户文本查证，不保证省略主语的追问。通用 Agent 的正式模型目录和安装包没有改动。
- 桌面界面以 [Tolaria](https://github.com/refactoringhq/tolaria/tree/v2026-12-04) 为参照，用 React 叠加项目固定的 TypeScript 和 Vite，采用 Phosphor 图标、与参考版本对应的 BlockNote 0.46.2、CodeMirror 6、D3 力导向布局及 Marked 分词。只渲染受支持的元素和文本，不把文件作为 HTML 执行，不加载 Markdown 远程图片。Tolaria 桌面端独立更新。交互适配和导出格式由本项目维护，未内嵌其 Tauri 应用。
- 单篇笔记标题最多 100 字，正文 24,000 字，别名最多 12 个。文档每批 1 至 12 份，单份最多 12 MiB，合计 32 MiB。提取预算约 60,000 字，包含每个物理位置的标签和边界，最多 36 个引擎片段。长页保留段内字符范围，补零编号不转数字。以上为拒收边界，不能据此保证极限样本的耗时或成功率。
- 文本、Markdown 和 CSV 采用 UTF-8。PDF 最多 60 页，文字层缺失或不可用的页及单张 PNG/JPEG 走本机 Windows OCR。单图最多 2500 万像素。Word 读取正文段落与表格。Excel 至多 12 张表，每表 500 行、100 列。接受文本、受限常规整数、补零整数、不会舍入原值的简单小数和指定年月日及秒级格式。公式、宏、会隐藏精度的格式和复杂排版需先另存核实过的副本。Office 压缩包展开上限 12 MiB、512 项。
- 各版本的 `originals` 保留原始字节，按 SHA-256 核验。新批次在新目录处理，等待引擎完成入库与最终整理，必要时调用公开的 `wiki/rebuild-links` 核对反向链接。重开后核对原件、内容、图谱、原文分块，最后原子替换 `current.json`。上游统计可能早于最终整理，`library.pending` 另外只读 SQLite 的 `task_pending_ops`。该兼容点在上游更新时必须复验。
- 版本保留会占用磁盘。写入前检查复制空间和日志余量。桌面进程在工作进程退出、下次独占打开时，仅回收双重登记、仍在相同基线且从未被任何历史引用的临时副本。无法确认的目录、历史、独立导出和诊断保留。撤回不能取消已完成的模型请求。尚未开展生产权限、业务精度、真实断电、配额与历史保留策略、正式签名安装和升级验收。

## 准备冻结输入

在能读取固定提交的 FundsTrace 源码根目录使用 Python 3.11。命令只从 Git 对象抽取清单范围的冻结输入，读取当前独立适配代码和官方归档。默认初次会访问 GitHub，亦可用 `--weknora-zip` 指定已核验的原始 commit ZIP。

```sh
python3 scripts/knowledge_lab/sources.py /path/to/new-lab.zip
```

另可传入 `--dsh-zip /path/to/dsh.zip` 指定锁定提交的官方 GitHub 源码归档。工具编译原生菜单时只取相同版本所需的 UI 文件。跨版本试验同时传入 `--previous-zip /path/to/previous.zip`。旧 ZIP 来自 [腾讯官方 v0.9.0 提交归档](https://codeload.github.com/Tencent/WeKnora/zip/f17ee8a8da901bd658a4cb25f40b5fd41adbfdd7)。当前归档与旧归档都对照 `upstream.json` 的提交、ZIP、选中源文件数和排序内容哈希。整包哈希可能随重新压缩改变，变化时应重新审阅选中的文件，不得放宽校验。

在专用 Windows 机器的空目录解开，使用短英文路径且不含空格。全新安装至少预留 30 GiB。已预置并通过哈希核验的所需模型字节可计入该预算，仍须至少空余 21 GiB。另需中文字体、受支持的 VC++ 运行库，以及下载外部依赖的网络连接。使用系统 `tar.exe`、`curl.exe` 和 Windows PowerShell。第三方二进制和依赖使用固定摘要或锁清单检查，组件放在当前验证目录。准备阶段联网。若在准备依赖时中断，保留日志，在新空目录重建。

```bat
setup.cmd --9b
launcher.cmd
```

可省略 `--9b`。初次构建会检查 TypeScript、第三方声明、编辑转换与离线边界。初始合成库为空。在 `samples` 依次加入退款办理指引、青禾补充登记、review.pdf、最后同批加入 register.docx 和 sheet.xlsx。文件摘要、编号和物理坐标依据 `fixtures.py`、`docs_fixture.py` 及独立断言。每次均须等前一批结束。重复生成的文字、节点和链接数量可能变化，不能仅据页数判对错。

## 有针对性的检查

退出桌面验证窗口后在同一目录串行执行。本节均使用独立的本地合成库。`--roundtrip` 会真实撤回并恢复试验库，最后保留原内容，修订序号单调增加。证据放在 `logs`。请勿将 `private.json`、`binding.json`、数据库、工作目录、调试日志或运行身份复制到仓库。

```bat
node-v22.22.1-win-x64\node.exe lab\web\check-editor.mjs
node-v22.22.1-win-x64\node.exe lab\web\check-library.mjs
node-v22.22.1-win-x64\node.exe lab\web\check-saving.mjs
py\python.exe -u lab\check_staging.py
py\python.exe -u lab\check_transactions.py
py\python.exe -u lab\check_intake.py
py\python.exe -u lab\check_scopes.py --ask
py\python.exe -u lab\check_index_first.py
py\python.exe -u lab\check_long_document.py
py\python.exe -u lab\upstream.py --latest
py\python.exe -u lab\rebuild.py
py\python.exe -u lab\checks.py
py\python.exe -u lab\check_workspace.py test2
py\python.exe -u lab\check_notes.py test2
py\python.exe -u lab\check_notes.py test2 --masked
py\python.exe -u lab\check_notes.py test2 --examples
py\python.exe -u lab\check_links.py test2
py\python.exe -u lab\verify_editions.py --roundtrip --no-extensions
py\python.exe -u lab\questions.py --two refund
py\python.exe -u lab\questions.py --two 9b refund
py\python.exe -u lab\questions.py 9b pdf word sheet missing inference
py\python.exe -u lab\storage.py
```

`check_scopes.py --ask` 会让本机 9B 实答两个库中同名同编号、内容相反的问题。`check_index_first.py` 首次建立索引，再以打印出的 `testindex…` 作唯一参数执行同一脚本，验证单文档后续提炼。`check_long_document.py` 依赖 `check_intake.py` 生成的样本。其完成后用 `py\python.exe -u lab\check_segments.py testlong…` 验证分段双链和恢复。`check_review.py test2` 验证有待核页的样本库内决定、历史分支与拒绝损坏快照。涉及 `test2` 的已入库检查要求先按前述顺序导入文档。

`check_notes.py` 和 `check_links.py` 使用全新副本。`--examples` 针对已经完成 4 批导入且保留 `000872` 目标的合成库，同时覆盖真正的页面链接、已有目标的代码示例、未知目标的代码示例、原生回链和导出。要验证笔记保留和追加查询，在前一个笔记检查通过后运行 `py\python.exe -u lab\check_append.py testnotesXXXXXX`，用脚本实际给出的目录名替换示例。`--expect-draft-risk` 仅用于已观察到特定摘要扩写的冻结版本，要求复现上游草稿并证实其被过滤。冷开及检索均等待真实服务，未发出工具调用、缺失原件和仅命中查询回显不视作有据。现有校验只认受控题目的完整编号、显式金额和有限措辞，不能估计真实案件准确率。

## 维护上游与退回

1. `upstream.py --latest` 只读取官方 GitHub 发布信息和 npm 公开版本，不自动下载切换，不改 FundsTrace 的 DSH 锁。DSH 的 npm 发布通道与项目锁定版本可以不同。
2. 可用 `py\python.exe lab\style_audit.py 当前发行版归档.zip 对照提交归档.zip` 对照桌面样式、组件和设计文件，首份必须是与当前锁一致的官方提交归档。上游变更需重验文件类型、中文标签、双链和样式。
3. 在隔离候选锁定新提交和发布物，核校授权、第三方说明、依赖变化和迁移。检查引擎 REST、只读 MCP 工具、任务表的最后写入、分词词典、Windows 编译参数、模型兼容性和宿主插入点。任何上游源码、锁或 profile 摘要变化都需人工确认差异。
4. 用以下命令演练已有的真实版本对。先在独立目录编译旧程序并生成旧库。停服后只迁移副本，在新库核对原件、分块、关键词/语义/混合查询、Wiki 和图谱，增加第二份材料并撤回。最后用原程序和升级前库重新打开。不要拿旧引擎直接读取升级过的文件。
5. 只有完成相同业务入口和回退验证的版本才是可以评审的候选。工件构建与应用正式发布仍是独立决定。

```bat
lab\build.cmd previous
py\python.exe -u lab\upgrade.py
```

## 可选的 DeepSeek API 验证

只有确认允许将两份脚本内置合成文本及其衍生内容发送给 DeepSeek 并承担按量费用时，才运行下面的独立命令。密钥从本机控制台无回显输入，仅供当前进程连接官方 HTTPS 端点，进程结束后不再持有密钥。服务端密钥有效期由提供方管理。不会读取桌面库，也不使用真实案件文件。向量化继续在本地完成。命令只接受内置题目。仅当第二份来源确已命中但答复被拦时，另开一次限制为逐项短引文的会话。失败返回非零，保留首轮与后续回执。请核对 [API 官方说明](https://api-docs.deepseek.com/zh-cn/)与[当前价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing)。

```bat
py\python.exe -u lab\cloud_session.py --prompt
```

本验证的源码和样例仅供本地评审。分发须另外核对 FundsTrace 许可、WeKnora 第三方通知、Marked 许可、模型与各运行组件的再分发条件。
