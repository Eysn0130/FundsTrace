# 展示素材来源

## 当前使用范围

[八语正文](../../README.md)和[独立站点](../site/index.html)共用同一套影片、读数与中文合成样张。原图、剧本、技术来源和正式发行材料各自核验。核对入口为[整窗版制片记录](wide.md)、[陈述与出处](claims.md)、[交付验收](checks.md)和[正式发行替换条件](target.md)。

| 用途 | 文件与依据 | 取景或证据范围 |
| --- | --- | --- |
| 首页 | [批准图标与字样 H](typography.md) · [首屏图谱](../assets/payments.webp) · [单次动画](../assets/payments-motion.webp) | 标志与字标独立成图。首屏是中文整窗，左边为资金往来，右边为原生组件中的脚本对话。 |
| 影片 | [《资金的去向》](../assets/panorama.mp4?raw=1) · [第一帧](../assets/opening.webp) · [海报](../assets/panorama.webp) · [分镜](../film.md#film) | 33 秒，1,920 × 1,080，30 fps。片头与落版为三维动画。进入应用后保持整窗。四份文件均已预制。 |
| 三轮问答 | [收付分析](../assets/analysis.mp4?raw=1) · [手选收款账户](../assets/recipients.webp) · [选取过程](../assets/recipients-motion.webp) | 54 秒，1,920 × 1,080，30 fps。右栏按合成流水回放问题和答复。不能证明模型输出、响应时间或资金同一性。 |
| 交易和统计 | [完整账单](../samples/S-1024.csv) · [两户摘录](../samples/selected.csv) · [时序笔记](../samples/chronology.md) · [介绍页图解](../site/index.html#sequence) | 1,202 笔与 23 笔来自同一来源。网页图解以第 443 行为界，后续 11 笔合计 522,597.86 元。 |
| 预制材料 | [专报](../samples/analysis.docx?raw=1) · [简报](../samples/concentration.pptx?raw=1) · [工作簿](../samples/transfers.xlsx?raw=1) · [白板](../samples/connections.canvas?raw=1) | [标签切换](../assets/work-motion.webp)录自同一窗口。另有[简报 10 页和三张高清预览](../assets/folio)。保留文件格式供复核。 |
| 知识库 | [只读笔记](../assets/timeline-note.webp) · [知识图谱](../assets/references.webp) · [引用过程](../assets/references-motion.webp) · [返回简报](../assets/reference-page.webp) | 人工整理的笔记通过三条引用回到第 8 页。此处为文献关系。 |
| 其他演示 | [七支短片](films.md) · [引用与账户依据](continuity.md) · [官网练习](journey.md) | 各自独立的材料和操作。旧版《第八行》及其字幕留在[历史剪辑表](motion.md)中，不参加现用网页和传播包。 |
| 图示 | [八语说明图](plates.md) · [账户关系](films.md#对照两个付款人的共同收款方) | 架构、支付、复审、引用，四类 SVG 均用浅深两种底色。文字和连线按实际边界制作。 |
| 分享 | [仓库配图](../assets/card-flow.jpg) · [社交配图](../assets/desk-flow.jpg) · [八语短帖](../share.md) · [页面元数据](publishing.md) | 两种画幅均保留完整软件窗口，交易带为设计背景。另有纯字标选项。 |
| 制作和归属 | [美术研究与提示](production.md) · [旗帜](../assets/flags/NOTICE.md) · [社区](community.md) | ImageGen 用于材质与概念研究，未生成软件证据、账户、图表或字标。社区数据保留实际观测日期与出处。 |

## 离线核对影片和预览包

在仓库根目录使用 Python 3.11 或更高版本。标准库可复查源表、四份文档、八语链接、当前影片的字幕和图解。加上 `--probe` 时调用本机的 `ffprobe` 读取声画轨与标签。下列命令均无需网络。

```sh
python3 -B .github/showcase-021/checks/verify_network.py
python3 -B .github/showcase-021/checks/verify_portfolio.py
python3 -B .github/showcase-021/checks/verify_media.py
python3 -B .github/showcase-021/checks/verify_media.py --only panorama --probe
python3 -B .github/showcase-021/checks/verify_media.py --archive FundsTrace-site.zip
```

最后一行在旁边已有配套静态包时使用。[媒体校验](../checks/verify_media.py)无需解压，按页面实际引用比对每个原件、旗帜通知、中文许可和第三方声明。包内的 `START.txt` 只核对清单所载摘要。应用安装文件与桌面功能需要独立验证。

## 本次独立交付的三个文件包

网站和影片采用修订 `47176acf08273d3b0090a208497c9d85075dd730`。主片在左栏选专报时轻推一次。[上一版的包和本机工具](https://github.com/Eysn0130/FundsTrace/blob/bead1b00a645ab76c67b09d1dae60ed8b02ef97b/.github/showcase-021/editor/assets.md)仍可核对。下表列出本次交付的校验值。压缩包和打印稿不放入仓库或发行列表。

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `FundsTrace-site.zip` | 57,000,132 | `ec626a9fd9b11ca1b2e07052283fda40e4a58f816865d55959ac2153beeaa40e` |
| `FundsTrace-press.zip` | 30,274,496 | `ba0d733fbf4b733107dc6a2d8dc35924ba2283aff53704907827babba8b66f58` |
| `FundsTrace-Materials.zip` | 4,705,655 | `6305739c972c7225fdd11f4fe6d3be6ecfec634af29ab7b2c2a8667ac0c6f0e3` |
| 其中的 `FundsTrace-Portfolio.pdf` | 1,759,226 | `c2c8692c80eff5756afb9f00810172d71095d7e96bcfdd5aa77b4a03b2d105e5` |

- **站点**　216 项。八种语言、九部无声影片、72 条外置字幕、13 幅文档原页、四份工作文件和两张 CSV，另有核查笔记、各类图像与说明。
- **传播**　47 项。八套可复制短稿、六张静态卡片、四对动静窗口、两幅影片封面、两部 1080p 成片及 16 条字幕。元数据里的文件名只在包内使用。
- **研判材料**　22 项。四种原件、两份 CSV、笔记和三张引用画面。100 页单独打印稿、白板整图与 26 页合订本供阅读。合订本按页插入专报、简报和六张工作表，另有带跳转目录的封面和白板页。打印稿来自独立排版，不能据此承诺应用内的自动生成或导出能力。

三包也可一次下载。外层 `FundsTrace-Complete.zip` 共 97,514,691 字节，SHA-256 为 `d16625daeff27aa36721d779d6d135ba042828ff1022f04120174d37dd095f56`。解压最外层后，保留站点 ZIP 与配套预览工具在同一目录。另给的 5.8 秒节选只用于比较运镜，取自主片 11.0 至 16.8 秒，未加入网站影片列表。

三包均附许可、第三方说明和文件摘要。读者可以用相同名称比对站点文件、传播素材和仓库原件。旗帜与嵌入字体按各自许可使用。

### 本机按分镜播放

把原始 `FundsTrace-site.zip` 和单独提供的[预览工具](../checks/preview.py)放在同一目录，在该目录运行以下命令。Windows 可用 `py -3 preview.py`。无需解压或额外的 Python 软件包。

```sh
python3 preview.py
```

浏览器打开终端显示的本机网址，展开「分镜文字说明」后点时间。按 Ctrl+C 停止。工具核对压缩包的字节数和 SHA-256，只把包内已选定的网页、图片、视频、字幕和样张提供给本机。支持按字节读取视频。原包重新压缩后摘要会变化，须使用原始交付件。

也可解压后打开 `FundsTrace/site/index.html`。部分受管浏览器会限制直接加载本地文件，字幕、下载和跳转还会受浏览器设置影响。遇到限制时使用上面的本机预览。官网、使用指南、项目地址、技术出处和正式下载链接需要网络。

<a name="本次独立交付的两个文件包"></a>

### 旧版两包记录

早期[交付记录](../DELIVERY-LOG.md)指向这一位置。该轮静态页和分享文件取自修订 `57299ecc222f7b618fe7f110dd2ec667aff47035`。旧包的长度、摘要与使用方法请查阅[当时的索引](https://github.com/Eysn0130/FundsTrace/blob/6aa4e478711a436bd73a3e023e6f32e6bfec8b98/.github/showcase-021/editor/assets.md#本次独立交付的两个文件包)。本轮预览工具只支持上方的新版包。

## 先前方案的溯源记录

以下记录保留早期素材和准确的生成提示。局部裁切、字段映射和第一套网页截图已退出读者路径。下列尺寸和窗口条件只适用于这一轮。


2026-12-29 · 0.2.1 源码基准 `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`。仅使用公开源码和中性合成输入。应用界面由 [合成预览入口](../../../scripts/preview_synthetic.py) 运行，Linux Chromium，简体中文，设备像素比 2。窗口尺寸按 CSS 像素列出。与 Windows 安装后界面、产品功能验收、发行状态分别取证。

### 早期实拍清单

- 新建独立工作区。用单个 CSV 导入中性合成记录，使用「流水全览」上图，在「视图」选资金流向分层、金额和全部标签。在画布选中连线，按 Enter，观察「资金流向」显示双方、总额与逐笔明细。点「追踪核对」后从「明细」读回文件名、行号、原列与金额。操作前后核对了同一付款方、收款方和原行。截图不包括真实账户、个人信息、运行地址或凭据。
- [工作台](../assets/workspace.webp) 为 2160 × 900 整窗。通过界面移出外围关系，平移、缩放画布给右侧面板留出空间。[横向近景](../assets/linked.webp) 为 3314 × 1310 像素，左上角 (1004,364)。[图谱](../assets/graph.webp) 取 (1043,431) 起 1716 × 1250，[关联流水](../assets/details.webp) 取 (2812,365) 起 1502 × 1226。两处等比缩到同宽、上下排列为[窄屏图](../assets/linked-mobile.webp)，属于同一帧的两个局部。
- [展开视图](../assets/widefull.webp) 为 2460 × 960 的较大追踪范围。[追踪分析](../assets/analytics.webp)、字段映射 和 [Excel 导出范围](../assets/export.webp) 来自 1550 × 960 窗口。后两幅分别取 (1180,377) 起 1680 × 528 和 (885,241) 起 1330 × 1438。导出窗口对应调整画布之前的范围。
- [原始记录](../assets/source.webp) 为 780 × 830 窗口，[来源近景](../assets/record.webp) 取 (51,329) 起 960 × 1090。只做裁切、等比缩放、压缩及图外排版。保留软件本身的标记、字段、数字与界面语言。下载、原件留存、授权和外部服务需分别满足产品条件。

### 早期设计资源

[图标](../assets/icon.png) 与[批准的 256 像素文件](../../../docs/brand/icons/icon-256.png) 逐字节相同，遵循[品牌规范](../../../docs/brand/README.md)。图标无重绘、描边、阴影或滤镜。架构和操作路径是自绘 SVG，按语种与配色分别维护。步骤取自上述实测，架构以应用宿主、接口和存储职责为准。图示不表示运行时遥测。

[光学玻璃插图](../assets/lens.webp) 来自 ImageGen，原图 1774 × 887，保留比例转 WebP。已检查整幅图，右侧为单枚透镜，背景有蓝灰折射光与少量金色高光。未见人物、文字、标志、数据路径、图表或控件。仅用作设计背景，图上不承载产品证据。

原始生成提示（英文）

> Create a wide landscape 2:1 photographic background plate for a premium Swiss optical instrument campaign. A single substantial physical optical glass loupe, an elegant low solid cylinder with a softly convex top, beautifully polished beveled rim, subtle pale blue edge tint, resting directly on a cool white matte surface. Seen from a near-overhead oblique angle, a narrow diagonal beam of afternoon light through the lens throws a precise luminous caustic, a soft indigo shadow and a tiny hint of spectral gold toward lower center. The lens occupies the far right third, very close and tactile, cropped slightly by the right edge. Entire left half empty, pale cloud white, visually quiet. Studio macro product photography, controlled sophisticated contrast, true refraction, spare and calm, beautifully imperfect real light, no decoration. Absolutely no writing, numbers, diagram, lines representing data, screens, UI, logos, mark, people, metal, handle or other objects.
