# 展示素材来源

## 当前使用范围

读者主图为[带三轮回复的原生工作台](../assets/north.webp)。工作样张和实拍的最新口径分别见[连续性与文件校验](continuity.md)、[七支独立演示](films.md)、[金额与技术出处](claims.md)和[发行替换清单](target.md)。商业片的近景属于艺术取景，独立实拍中的完整窗口单独检查。对话为合成回放，不展示实时模型服务。

| 材料 | 复查入口 | 用途 |
| --- | --- | --- |
| 原图标、透明字、社交图 | [字形 H 与批准图标](typography.md)、[分享资料](../share.md) | 图标沿用批准文件。透明字由字体轮廓制作。日夜两套社交图不承载软件功能证据。 |
| [图谱与 Agent 的分享图](../assets/desk-agent.jpg) | [原窗](../assets/north.webp)、[构图、文案与元数据](publishing.md) | 全窗实拍置于三维场景，合成账单和脚本回放。装饰只在窗口外。 |
| 账单与核对材料 | [样张](continuity.md#对外样张与复算)、[练习账单](journey.md) | 北仓演示与官网练习分别计数。 |
| 八语示意图 | [排版审查](plates.md)、[两组付款](films.md#对照两个付款人的共同收款方) | 复审、引用、架构和分支四类，分别提供两种配色。 |
| [《第八行》](../assets/fundstrace.mp4?raw=1)与[八语分镜](../film.md#film) | [合成来源](continuity.md)、[镜头与字幕](motion.md)、[海报](../assets/premiere.webp) | 42 秒无声品牌片，1920 × 1080，每秒 30 帧。原始窗口放入三维场景，近景只用于本片。Word、Canvas、PPT 预先编制。 |
| 三维造型与镜头 | [原始提示与材质](production.md)、[机位](motion.md) | ImageGen 只供概念和材质参考。图谱、文字、账户与产品窗口直接取自相应实物、排印或界面。 |
| 社区与语言 | [观测点与归属](community.md) | 不代入虚构的排行榜名次、推荐或贡献者账号。 |

## 离线核对影片和预览包

在仓库根目录用 Python 3.11 或更新版本运行 [媒体校验](../checks/verify_media.py)。它只读取本地文件。先核对八语介绍、分镜文字和网站的影片入口，再比对封面、逐句时间、字幕内容和 Windows 下载去向。下载页上当前提供的版本需另行查证。

```sh
python3 .github/showcase-021/checks/verify_media.py
python3 .github/showcase-021/checks/verify_media.py --only fundstrace --probe
python3 .github/showcase-021/checks/verify_media.py --archive FundsTrace-site.zip
```

第二行只复核品牌短片，另需可用的 `ffprobe` 来查验时长、画面、声轨和标签。主片还检查正方形像素、逐行扫描、亮度范围、色彩矩阵、原色和传递特性。第三行用于同一修订的离线包，无需解压。程序逐项比较八个页面、所用素材、中文许可、第三方声明和旗帜说明，检查条目范围与校验清单。包内的 `START.txt` 只核对清单所载摘要。

## 本次独立交付的两个文件包

网页和媒体取自修订 `57299ecc222f7b618fe7f110dd2ec667aff47035`。下列两包与分支配套交付，不是软件安装文件，未写入 GitHub Releases。

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `FundsTrace-site.zip` | 49,564,195 | `9273dd71f7dc2edf4d844e2d0b84610c9a55f76199193c44157129222418d85e` |
| `FundsTrace-press.zip` | 1,051,441 | `8df33c074111f57edad92b742205ade4b90ac6b6fc3e4c727c0c9524da1a0fb6` |

静态包内有八种语言的页面，八部无声影片、64 条外置字幕、四份合成样张和相应的图片与声明。解压后从 `FundsTrace/site/index.html` 开始。官网、指南、GitHub 和技术项目链接需要网络。传播包按语种拆分[短帖、产品简介和图片说明](../share.md)，另含五张社交配图、整窗原图及[元数据](publishing.md)选项。两包均有中文许可、第三方声明和包内文件散列清单。

### 本机按分镜播放

部分浏览器限制直接打开本地页面。还有些静态服务器会忽略视频的字节范围请求。实测用 Python 默认静态服务器时，选第 38 秒会从头开始播放。需要逐段跳转时，将另附的[预览工具](../checks/preview.py)与原始 `FundsTrace-site.zip` 放在同一目录，用 Python 3.11 或更高版本执行下列命令。Windows 也可用 `py -3 preview.py`。

```sh
python3 preview.py
```

浏览器打开终端显示的本机网址，展开「分镜文字说明」，点时间进入该段。按 Ctrl+C 停止。工具只接受上表所列的静态包，先核对整个 ZIP 的 SHA-256，再从内存提供包内的网页、图片、影片、样张和字幕。只绑定本机回环地址，不列目录，不从工作目录提供其他文件。包内文件即使相同，重新压缩也可能改变摘要。更换内容时按[替换清单](target.md)复核。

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
