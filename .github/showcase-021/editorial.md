# 首页与影片的编辑底稿

本目录供编辑复核。读者从[简体中文首页](../README.md)或[独立站](site/index.html)进入。此页、[本轮逐句对照表](editor/edition.tsv)和制片札记均不放在首页的阅读路径中。它们随本分支一起公开，不含内部资料。

## 资金数据分析与流向追踪

从左边的连线看资金流向，从右边的回答知道还要核对什么。观众第一次看到产品，就能同时看见账户、交易方向和 Agent 的回答。字标独立成图。屏幕以外只补问题、依据、操作与边界。

- 主片《资金的去向》只用[一份合成流水](samples/S-1024.csv)。从 1,024 个账户找到亭岫联运，再沿它的一笔付款看到霜亭仓储。问题从「哪些账户收得多」变成「按笔和按户，答案为什么不同」。
- 9 户收了 11 笔，重复出现的两个收款人提供了核对的理由。照岛运输单笔最高，柘台包装两笔合计第一。划分时段要先于合并同户。第 432 行早于第 443 行。
- [Word、简报、工作簿和白板](editor/wide.md)各答一件事。专报交代范围与待核凭证，简报比较两种口径，工作簿复算，白板连起账户与依据。读者可以只看大图，也可以下载原件。
- 保留七段独立操作演示和[官网练习](editor/journey.md)。前一版的费用核对只在独立练习和[制片记录](editor/films.md)中解释。该组人名、金额和行号均不进入新主线。

## 三次同尺度比较

| 关口 | 观察 | 本轮改动 |
| --- | --- | --- |
| 构图 | 横向比较工作台全景、并置局部、透明字。字标内塞入其他小字会挤压产品，移动端局部特写又让图和回答分离。 | 保留[字样 H](editor/typography.md)，下方单独放整窗。首屏左图右答。四种文件利用同一左栏，静态原页可点开。 |
| 实现 | 旧片每回拉近、移向下一项再退开，即使机位平顺也迫使观众重找方向。剪到不同的账单，还会消解前面的提问。 | [复查镜头](editor/wide.md)后只保留两处运动。片头从流水抵达全图，选专报时轻轻推近。选中一笔，沿用它的对手账户、日期与金额。演示按模块拆开，Agent 的三轮回复独立保留阅读时间。 |
| 实页 | 在 GitHub 真实样式下，文件名和单位散落在相邻两行。网页端的整窗看得全，小屏读图表吃力。第一轮图解样式还误伤了操作标题。 | 比较三组短链接的实际占宽。逐页提供 10 幅可放大的简报。按笔展开的图解可核到秒和原行。隔离两种控件的样式，再查窄屏、深浅主题、键盘和无脚本阅读。 |

## 文案怎样取舍

对照表按中文母稿逐条保留选稿、两份替代稿与理由。相同文案复用同一行。镜头短句和文字说明分行，共用一次判断。表中的候选稿供审校，有些故意保留了被否决的省略与歧义，不能当作产品声明。花括号代表已链接的技术名，波浪号代表行内代码。影片按文件名和片内起点索引。时间码按秒截取，播放器按字幕的毫秒数定位。

1. 先核对主语、金额、方向和能力范围。删去无据的绝对用词。把「试试看」换成可执行的具体动作。
2. 用问句邀请查证，术语只在能与界面核对时保留。短句读得完，长句允许在画面外补足出处。把合成来源放在证据相邻位置。
3. 八语按相同事实分别重写。中文保留屏幕上的文件名和账户名称。其他语言可用同一账号定位，保留原币种，排印按当地数字习惯。同步检查正文、替代文字、操作入口、字幕和分享文案。语言标签是介绍页的选择，无法据此推断软件界面语言。中文许可原文始终可达。
4. [当前录屏和样张](editor/wide.md)里的名字是虚构的。官网项目、128 户、1,024 户和北仓各有独立口径。任何替换都要同步检查截图、账单、转账方向、字幕和文案，不能只改一个数字。

## 怎样用参考资料

[横向对读](editor/references.md)和[实页研究](editor/visual-study.md)记录了各项目的入口、示例和下载路径。借鉴 Evil Martians 的 good-readme，把可运行的小例子改成能自己加总、比对的桌面文件。按 Taste 2.6.0 的 [design-taste-frontend](https://github.com/Leonxlnx/taste-skill/blob/7de35f0ae302b709f3d3e402d637288bd0298632/skills/taste-skill/SKILL.md)、[taste-copywriting](https://github.com/Leonxlnx/taste-skill/blob/7de35f0ae302b709f3d3e402d637288bd0298632/skills/taste-copywriting/SKILL.md) 与 [data-picture](https://github.com/Leonxlnx/taste-skill/blob/7de35f0ae302b709f3d3e402d637288bd0298632/skills/taste-skill/subskills/data-picture/SKILL.md) 逐轮检查焦点、句子、动作和图示。站点遵循仓库固定的 Modern Web Guidance，保留无需脚本的正文和原生播放器。各项比较为编辑判断，未进行用户样本研究。

[逐项核对产品陈述](editor/claims.md) · [发行材料的替换条件](editor/target.md) · [整窗主片与问答](editor/wide.md)

[本轮镜头、文案与交互](editor/edition.tsv) · [既有练习与字幕断行](editor/subtitles.md) · [早期稿件](editor/lines.tsv)

## 现用字幕与早期校读

[《资金的去向》与三轮问答](film.md)的两组新字幕共 23 段，对应八种语言。每段都有简短字幕和逐镜说明。先查数字、账户、方向，再在播放器里检查换行与切点。从简报第 7 页的排名对照到第 8 页的累计图，金额与先后顺序始终以合成源表为准。

### 《第八行》存档

以下仅对应[上一版影片与文字稿](https://github.com/Eysn0130/FundsTrace/blob/6aa4e478711a436bd73a3e023e6f32e6bfec8b98/.github/showcase-021/film.md#film)。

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
