# 循迹的分享配图与页面元数据

[八语短帖与替代文字](../share.md)按用途分组。选择一张图，连同对应语种的说明一起使用。介绍页有八种文字，软件录屏和样张采用中文。图片与影片均不表示有同名版本的安装包。

## 取景

| 用途 | 文件与规格 | 选择依据 |
| --- | --- | --- |
| GitHub 仓库预览 | [资金图与回答](../assets/card-flow.jpg)，1,280 × 640 | 原生窗口在前，交易带在后。画面中为合成资料及脚本回放。另备只含核准图标与字标 H 的[日光](../assets/card-day.jpg)和[夜光](../assets/card-night.jpg)两种光线。只提供素材，未更改任何仓库设置。 |
| 静态预览与产品介绍 | [资金分析](../assets/desk-flow.jpg)，1,200 × 630 | 八份静态网页的预览均用这张图。搭配[图谱与 Agent 一节](../share.md#zh-cn)的同语种说明及图片替代文字。[原窗](../assets/payments.webp)可放大，[三轮问答](../film.md#analysis)可逐段查看。 |
| 纯字标 | [日光](../assets/share-day.jpg)与[夜光](../assets/share-night.jpg)，1,200 × 630 | 适合介绍品牌、官网和入门指南。标题和说明保留在图片之外。 |
| 品牌短片 | [应用海报](../assets/panorama.webp)，1,920 × 1,080 | 用于分镜页。网页播放器与 GitHub 影片入口使用[影片第一帧](../assets/opening.webp)。 |

产品构图取材于 3,616 × 2,034 的[软件实拍](../assets/payments.webp)。比较 16 个取景方案，选用侧转的海报和正视的分享图。两幅正视图分别按目标比例调整窗口以外的背景。应用窗口完整保留四角和原比例。三张设计配图共核对 21 处投影。详见[取景与复核](wide.md)。画面中的金额、账户和图形均有[独立源表](../samples/S-1024.csv)可核。

## 元数据建议

以下值与未部署的本地 HTML 对应。每一种使用同一套标题与说明，避免分享摘要和页面各讲一件事。正文的短帖更适合人工转发。

| 页面 | Open Graph 语言 | title 与 og:title | description 与 og:description |
| --- | --- | --- | --- |
| [zh-CN](../site/index.html) | `zh_CN` | 循迹 FundsTrace · 资金数据分析与流向追踪 | 在本机把多份流水汇成一张资金图。向 Agent 提问，沿连线逐笔核对原始记录。 |
| [en](../site/en.html) | `en_US` | 循迹 FundsTrace · Analyze transactions and trace the flow of funds | Combine bank statements in one graph on your PC. Ask Agent about a payment, then follow the link back to the original transactions. |
| [ja](../site/ja.html) | `ja_JP` | 循迹 FundsTrace · 取引データの分析と資金の追跡 | 複数の明細を手元の PC で一つの図に。Agent に質問し、矢印をたどって一件ずつ元の記録を確かめられます。 |
| [fr](../site/fr.html) | `fr_FR` | 循迹 FundsTrace · Analyse des transactions et suivi des flux financiers | Sur votre PC, regroupez vos relevés sur un même graphe. Interrogez l’Agent et remontez aux opérations d’origine en suivant les liens. |
| [ru](../site/ru.html) | `ru_RU` | 循迹 FundsTrace · Анализ операций и отслеживание движения средств | Соберите выписки в один граф на своём компьютере. Задайте вопрос в панели Agent и по связям найдите исходные записи. |
| [pt-BR](../site/pt-BR.html) | `pt_BR` | 循迹 FundsTrace · Análise de transações e rastreamento do fluxo financeiro | Reúna extratos de várias fontes em um único grafo no seu PC. Pergunte ao Agent e siga as conexões até os lançamentos originais. |
| [ko](../site/ko.html) | `ko_KR` | 循迹 FundsTrace · 거래 데이터 분석과 자금 흐름 추적 | 여러 거래 내역을 내 PC에서 하나의 그래프로 연결하세요. Agent에 질문하고 연결선을 따라 원본 거래를 한 건씩 확인할 수 있습니다. |
| [zh-TW](../site/zh-TW.html) | `zh_TW` | 循迹 FundsTrace · 資金資料分析與流向追蹤 | 在本機將多份交易明細匯成一張資金圖。向 Agent 提問，再沿著連線逐筆核對原始紀錄。 |

- `og:type` 为 `website`，`twitter:card` 为 `summary_large_image`。Open Graph 图片按实际文件填入 JPEG 类型、宽高和对应的本地化替代文字。标志图和产品图使用不同的描述。
- 本地预览使用相对地址、`noindex,nofollow` 与八个语言入口。不要将仓库的 HTML 文件页当作已上线的官网。只有在网站另行确认可用路径与索引权限之后，才为各语种设置同语种的绝对规范地址、`og:url`、`og:image`、备用语言和默认语言。逐条确认返回类型、图片尺寸、无额外跳转以及未登录访问结果。
- 普通分享指向[官网](https://fundstrace.cn/)，上手练习指向[示例](https://fundstrace.cn/docs.html#examples)，安装说明指向[Windows 版本信息](https://fundstrace.cn/download.html)。预览中的实拍来自源码，安装版本由公开发布页决定。[替换清单](target.md)列出了哪些文件和陈述需要重验。
- 发图时保留合成说明，按[品牌](../../../docs/brand/README.md)、[许可原文](../../../LICENSE)和[第三方声明](../../../THIRD_PARTY_NOTICES.md)核实使用范围。链接不附追踪参数。
