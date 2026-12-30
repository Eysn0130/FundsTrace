# 首页与影片的编辑底稿

本目录供编辑复核。读者从[简体中文首页](../README.md)或[独立站](site/index.html)进入。此页、[逐句对照表](editor/lines.tsv)和制片札记均不放在首页的阅读路径中。它们随本分支一起公开，不含内部资料。

## 先让人看懂一个问题

一张图能让人知道哪两笔钱进了账，却不能替人判断运价。桌面左边留着方向、账号和金额，右边让 Agent 报出第 8 行和第 11 行。读者还能去计价附件核对夜间是否已含装卸费。账单、两张派车单和初稿各自只回答一部分。由此决定写作顺序。

- 先问 320 元差在哪。两笔实付相加是 14,291.65 元。只有把含装卸的夜班单价对回两张派车单，才知道初稿为什么多列了两次 160 元。手工整理的样张与预写问答都标在对应画面旁。
- 再看两条付款线在哪里汇合。汐桥和泊川都给谁付过钱？双击从两边查到同一收款方，再查回来源。不能把点击顺序说成资金回流。
- 需要上手时，四份[中文合成样张](editor/continuity.md)就在主题附近。另有[官网练习](editor/journey.md)。两套数字分别计算。安装、数据迁移、许可和技术出处可由标题导航直接找到。
- 只在正文必要处说明版本。镜头使用中文源码预览。下载入口面向已发布版本。保留模型、连网与权限的具体限制。

## 三次同尺度比较

| 关口 | 对照与可见问题 | 采用的处理 |
| --- | --- | --- |
| 构图 | [全景](assets/workspace.webp)看得见完整工作台，手机上难辨明细。[并置近景](assets/linked-mobile.webp)把两处信息放大，却抹去二者的位置关系。[左图右答](assets/north-desktop.webp)同时保留问题、两笔钱和整窗。 | 首屏用左图右答。另给无边框的原窗入口和可复制的答案。首屏退出导入回执、批量流水、空画布和纯权限菜单。 |
| 第一版 | [字形与照明](editor/typography.md)中的窄字口被高光切开。三层玻璃底座比字更抢眼。最初一段合辑只有动作，没有时间读下一句。 | 选 H 的开阔字腔和两侧反光。字标只放「循迹 FundsTrace」和原图标。商宣以一行金额串起镜头，七个独立操作各自保留停顿。 |
| 实页复核 | 对照 GitHub 实页，先介绍产品会把问题压到大图以下。先给宽泛的“查清来去”又越过了证据边界。320 像素视口正文约 254 像素，过长的导航和图注会挤掉最后一项。 | 把问题和具体用途放在同一阅读区，动作链接用短词隔开，答案用正文。三种首屏在 390 与 1440 像素分别复看。日文、俄文入口缩短。八语逐镜文字拆页，避免 320 视口里一篇 42,330 像素长的通稿。 |

横幅、桌面整窗与影片海报各自承担一个任务。玻璃适合表现折射，真实金额要从来源核对。图谱留原生节点。技术图不把字压在反光上，金额、箭头与账号分别可辨。比较细节见[四图](editor/plates.md)、[影片取舍](editor/films.md)和[布光与镜头](editor/production.md)。

## 文案怎样取舍

对照表按中文母稿逐条保留选稿、两份替代稿与理由。相同文案复用同一行。镜头短句和文字说明分行，共用一次判断。表中的候选稿供审校，有些故意保留了被否决的省略与歧义，不能当作产品声明。花括号代表已链接的技术名，波浪号代表行内代码。影片按文件名和片内起点索引。时间码按秒截取，播放器按字幕的毫秒数定位。

1. 先核对主语、金额、方向和能力范围。删去无据的绝对用词。把「试试看」换成可执行的具体动作。
2. 用问句邀请查证，术语只在能与界面核对时保留。短句读得完，长句允许在画面外补足出处。把合成来源放在证据相邻位置。
3. 八语按相同事实分别重写。中文保留屏幕上的文件名和账户名称。其他语言可用同一账号定位，保留原币种，排印按当地数字习惯。同步检查正文、替代文字、操作入口、字幕和分享文案。语言标签是介绍页的选择，无法据此推断软件界面语言。中文许可原文始终可达。
4. [录屏和样张](editor/continuity.md)里的名字是虚构的。官网项目、128 户、1,024 户和北仓各有独立口径。任何替换都要同步检查截图、账单、转账方向、字幕和文案，不能只改一个数字。

## 怎样用参考资料

[横向对读](editor/references.md)和[实页研究](editor/visual-study.md)记录了各项目的入口、示例和下载路径。借鉴 Evil Martians 的 good-readme，把可运行的小例子改成能自己加总、比对的桌面文件。按 Taste 2.6.0 的 [design-taste-frontend](https://github.com/Leonxlnx/taste-skill/blob/7de35f0ae302b709f3d3e402d637288bd0298632/skills/taste-skill/SKILL.md)、[taste-copywriting](https://github.com/Leonxlnx/taste-skill/blob/7de35f0ae302b709f3d3e402d637288bd0298632/skills/taste-copywriting/SKILL.md) 与 [data-picture](https://github.com/Leonxlnx/taste-skill/blob/7de35f0ae302b709f3d3e402d637288bd0298632/skills/taste-skill/subskills/data-picture/SKILL.md) 逐轮检查焦点、句子、动作和图示。站点遵循仓库固定的 Modern Web Guidance，保留无需脚本的正文和原生播放器。各项比较为编辑判断，未进行用户样本研究。

[逐项核对产品陈述](editor/claims.md) · [发行材料的替换条件](editor/target.md) · [商宣镜头复盘](editor/motion.md)

[八语字幕断行与译文取舍](editor/subtitles.md)

## 主片的八语字幕校读

主表按同一镜头记一次取舍。下表只记译稿再改的 25 处，不将翻译重复计入主表。先看动作和金额，再按每条字幕实际可读的时间缩句。原账单和答复为中文，译文沿用相同的账号、币种与原行。问答是脚本回放，Word、Canvas 和 PPT 均为预先编制的样张。下列比较用的句子只供编辑判断。

| 语种与时间 | 选用 | 对照一 | 对照二 | 理由 |
| --- | --- | --- | --- | --- |
| en 00:17 | The sample Word memo explains why. | A prepared Word memo explains the difference. | A memo lays out the calculation. | 标明样张，缩短到一个停顿。 |
| en 00:19 | Canvas links figures to records. | Sources on Canvas. | The figures on a whiteboard. | 让读者知道连线两端各是什么。 |
| en 00:25 | A Wiki link for next-day sign-offs. | A Wiki link explains overnight trips. | Wiki notes on checking delivery times. | 跨日的是签收，发车日期决定运价。 |
| en 00:30 | Double-click account FT-3917. | Double-click FT-3917 to see direct transfers. | FT-3917 and its direct transfers. | 两秒内只给一个动作和一个账号。 |
| ja 00:09 | 会話の再生。夜間運賃は荷役料込み。 | 会話の再生。夜間運賃には荷役料も含まれます。 | 夜間の運賃には荷役料が含まれます。 | 保留回放标签，腾出时间看回复。 |
| ja 00:17 | 差額を記した Word の資料例。 | 差額を記した Word の報告書。 | Word で差額を照合。 | 保留预先准备的样张性质。 |
| fr 00:09 | Réponse simulée. Manutention incluse. | Scénario. Manutention incluse la nuit. | Le tarif de nuit comprend la manutention. | 先交代预写回答，再讲装卸费。 |
| fr 00:17 | La note Word détaille l’écart. | Une note Word préparée à l’avance détaille l’écart. | Le calcul dans un document Word. | 短句说清用途，预制条件保留在长说明中。 |
| fr 00:19 | Canvas relie les montants aux pièces. | Les pièces dans Canvas. | Les chiffres sur le tableau Canvas. | 白板里连起来的是金额与依据。 |
| fr 00:25 | Wiki. Réception signée le lendemain. | Un lien Wiki sur les livraisons à J+1. | Livraison de nuit dans le wiki. | 跨日指签收日期。 |
| fr 00:30 | FT-3917 et ses virements directs. | Qui a échangé avec FT-3917 ? | Les comptes liés à FT-3917. | 点明转账，避免把关系泛化为联系。 |
| ru 00:06 | Другой пример. За что ещё 320 юаней? | Другой счёт. Откуда лишние 320 юаней? | Лишние 320 юаней за перевозку? | 俄语的账单和账号可以同形，明确换例。 |
| ru 00:09 | Повтор. Погрузка и разгрузка включены. | По сценарию. Разгрузка включена. | Полная цена ночного рейса. | 装卸费中的装与卸都计入运价。 |
| ru 00:17 | Разница видна в отчёте Word. | В готовой записке Word объясняется расхождение. | Расчёт в документе Word. | 停留两秒多，保留差额和格式。 |
| ru 00:25 | В Wiki добавляют ссылку на сверку дат. | В Wiki заносят ссылку на правило сверки. | Запись в Wiki о ночной доставке. | 突出保存的链接与跨日核对。 |
| pt-BR 00:09 | Simulação. Carga e descarga incluídas. | Diálogo escrito. A taxa já estava inclusa. | Diálogo simulado. Frete noturno. | 原来只说费用，补明装卸两项。 |
| pt-BR 00:17 | O parecer em Word explica a diferença. | O parecer preparado no Word explica a diferença. | O cálculo no arquivo do Word. | 保留复核意见，预制条件见长说明。 |
| pt-BR 00:19 | O Canvas liga valores a documentos. | As fontes no Canvas. | As contas no quadro Canvas. | 给白板上的连线一个具体用途。 |
| pt-BR 00:25 | Na Wiki, a confirmação no dia seguinte. | Na Wiki, entregas no dia seguinte. | Na Wiki, como conferir as viagens. | 避免把次日签收写成次日运输。 |
| pt-BR 00:30 | Transferências de e para FT-3917. | Quem negociou com FT-3917? | Contas ligadas a FT-3917. | 明确收付两向，不能据此断言有交易合同。 |
| ko 00:00 | 가상 거래 1,202건이 FundsTrace로 모입니다. | 가상 거래 1,202건이 모입니다. | 가상 거래 1,202건으로 시작합니다. | 节奏允许，写出产品名。 |
| ko 00:09 | 대화 재생. 야간 운임은 상하차비 포함. | 대화 재생. 야간 요금은 상하차비 포함입니다. | 야간 운임에 상하차비가 포함됩니다. | 保留回放标签，采用物流词汇。 |
| ko 00:17 | Word 예시 문서에 차액을 적었습니다. | 미리 작성한 Word 검토서에 차액이 나옵니다. | 검토서에 담긴 차액을 확인합니다. | 让样张标注和数字同镜。 |
| ko 00:30 | FT-3917과 거래한 계좌입니다. | FT-3917과 직접 거래한 상대를 봅니다. | FT-3917의 입출금 내역입니다. | 画面给出相邻账号，避免将图说成清单。 |
| zh-TW 00:03 | 匯出、入帳都是人民幣 361,279.92 元。 | 匯款與入帳金額都是 361,279.92 元。 | 款項從一端轉到另一端。 | 第一次出现金额时明确人民币。 |
