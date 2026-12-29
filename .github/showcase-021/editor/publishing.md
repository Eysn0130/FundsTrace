# 循迹的分享配图与页面元数据

[八语短帖与替代文字](../share.md)按用途分组。选择一张图，连同对应语种的说明一起使用。介绍页有八种文字，软件录屏和样张采用中文。图片与影片均不表示有同名版本的安装包。

## 取景

| 用途 | 文件与规格 | 选择依据 |
| --- | --- | --- |
| GitHub 仓库预览 | [日光](../assets/card-day.jpg) 或 [夜光](../assets/card-night.jpg)，1280 × 640 | 只保留核准图标与字标 H。两种光线各是一张完整图片，预览端选择其中一张。 |
| 官网或一般介绍 | [浅底](../assets/share-day.jpg) 或 [深底](../assets/share-night.jpg)，1200 × 630 | 预览页目前采用浅底图。配同语种的短帖和字标替代文字。 |
| 介绍图谱与 Agent | [核对夜班运费](../assets/desk-agent.jpg)，1200 × 630 | 准备发帖时把「图谱与 Agent」一节中的合成账单和对话回放说明保留在图片旁。给读者[整窗原图](../assets/north.webp)或[三轮问答](../film.md#agent)以供放大复核。 |

**图谱与 Agent**　[实拍窗口](films.md)取自合成会话，按原比例置入三维场景。对比正面圆环、斜穿画面的宽带和上下弧面。第一轮的细带切过顶栏。第二轮把材料移到屏幕后方，斜带和弧面仍会与原生箭头争夺方向。取正面圆环，左侧冷光、右侧琥珀光，与片中纸带相呼应。装饰位于窗口外，图标、连线和回复均来自原始画面。分享图供预览，账单和原行请用原图及样张核对。

原图 3,632 × 2,168。把应用区域等比缩至 908 × 542，左边距 146 像素，上边距 44 像素。整窗、四个角、资金图和回答区各与原图的四倍缩小结果比较，在上下左右各两像素的搜索范围内，七个区域的最小平均绝对误差都在零偏移处。JPEG 有压缩，未用这张图替代原始记录。

## 元数据建议

以下值与未部署的本地 HTML 对应。每一种使用同一套标题与说明，避免分享摘要和页面各讲一件事。正文的短帖更适合人工转发。

| 页面 | Open Graph 语言 | title 与 og:title | description 与 og:description |
| --- | --- | --- | --- |
| [zh-CN](../site/index.html) | `zh_CN` | 循迹 FundsTrace · 资金追踪与案件分析 | 本机分析资金流水，沿账户关系逐笔核对原始记录。 |
| [en](../site/en.html) | `en_US` | 循迹 FundsTrace · Transaction tracing and case analysis | Analyze transactions locally and follow the connections between accounts back to the original records. |
| [ja](../site/ja.html) | `ja_JP` | 循迹 FundsTrace · 資金の追跡と案件の分析 | 手元のパソコンで取引を分析し、口座同士のつながりから元の明細までたどれます。 |
| [fr](../site/fr.html) | `fr_FR` | 循迹 FundsTrace · Suivi des flux et analyse des dossiers | Analysez les flux en local et remontez des liens entre comptes aux écritures d’origine. |
| [ru](../site/ru.html) | `ru_RU` | 循迹 FundsTrace · Отслеживание платежей и анализ дел | Анализируйте операции локально и переходите от связей между счетами к исходным записям. |
| [pt-BR](../site/pt-BR.html) | `pt_BR` | 循迹 FundsTrace · Rastreamento de transações e análise de casos | Analise as transferências no computador e siga as conexões entre contas até os registros originais. |
| [ko](../site/ko.html) | `ko_KR` | 循迹 FundsTrace · 자금 추적과 사건 분석 | 내 컴퓨터에서 자금 흐름을 분석하고 계좌 사이의 연결을 따라 원본 거래를 확인하세요. |
| [zh-TW](../site/zh-TW.html) | `zh_TW` | 循迹 FundsTrace · 資金追蹤與案件分析 | 在本機分析交易明細，沿帳戶關係逐筆查核原始紀錄。 |

- `og:type` 为 `website`，`twitter:card` 为 `summary_large_image`。Open Graph 图片按实际文件填入 JPEG 类型、宽高和对应的本地化替代文字。标志图和产品图使用不同的描述。
- 本地预览使用相对地址、`noindex,nofollow` 与八个语言入口。不要将仓库的 HTML 文件页当作已上线的官网。只有在网站另行确认可用路径与索引权限之后，才为各语种设置同语种的绝对规范地址、`og:url`、`og:image`、备用语言和默认语言。逐条确认返回类型、图片尺寸、无额外跳转以及未登录访问结果。
- 普通分享指向[官网](https://fundstrace.cn/)，上手练习指向[示例](https://fundstrace.cn/docs.html#examples)，安装说明指向[Windows 版本信息](https://fundstrace.cn/download.html)。预览中的实拍来自源码，安装版本由公开发布页决定。[替换清单](target.md)列出了哪些文件和陈述需要重验。
- 发图时保留合成说明，按[品牌](../../../docs/brand/README.md)、[许可原文](../../../LICENSE)和[第三方声明](../../../THIRD_PARTY_NOTICES.md)核实使用范围。链接不附追踪参数。
