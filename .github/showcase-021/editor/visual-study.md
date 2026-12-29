# 仓库首页的字标、实拍和阅读次序

2026-12-29 UTC · 视觉研究 · 只记录对照与设计依据。以下均为独立项目，未引入其素材、代码或产品文案。

## 先看循迹

用相同的 GitHub 分支树布局，对照[基准根首页](https://github.com/Eysn0130/FundsTrace/tree/bdb6ea4567e3e54f00f3291c40e76a43e4cfded3)与[操作型版样](https://github.com/Eysn0130/FundsTrace/tree/1c9f84f24c1e960766e064b6ae1e2837058b75f0)。以下距离均以 README 正文顶部为零点，单位为 CSS 像素。

| 画面 | 1440 宽浅色 | 390 宽深色 | 读者能看到什么 |
| --- | --- | --- | --- |
| 基准版，减弱动态 | 启动静帧从 357 开始，838 × 575 | 从 383 开始，324 × 222 | 图标与窗口轮廓清楚。启动层盖住工作区，产品名在窗口内外出现两遍。平台、许可和版本徽章在手机上分行。 |
| 1c9f84f | 图表从 291 开始，838 × 331 | 从 291 开始，324 × 500 | 入口更早，但局部关系与表单连续出现。看不出工具栏、全局导航和完整窗口的关系。助手和知识库缺独立画面，架构默认折叠。 |

建议把首屏的三个任务拆开。产品名承担识别，一行短定位说明用途，完整应用窗口展示工作情境。去掉重复标题与装饰性徽章。截图之外的文字负责解释关键关系，小屏读者不必放大表格才能理解这款软件。

## 字标与中文排版

表中的尺寸为实页渲染框，可能含图内留白。区分图中排字、网页原生文字和可点击链接。

| 参照与实物 | 实际画面、图注与点击顺序 | 取舍 |
| --- | --- | --- |
| [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss) · [浅](https://raw.githubusercontent.com/tailwindlabs/tailwindcss/HEAD/.github/logo-light.svg) / [深](https://raw.githubusercontent.com/tailwindlabs/tailwindcss/HEAD/.github/logo-dark.svg) | 水平字标居中，桌面 350 × 70、手机 324 × 70。下一行是可选中的一句产品定义，再是徽章、文档和社区。深色字面换白。 | 用统一字标建立识别，说明留给正文。定位句和链接保留为正文。 |
| [tldraw](https://github.com/tldraw/tldraw) · [浅](https://github.com/tldraw/tldraw/raw/main/assets/github-hero-light.png) / [深](https://github.com/tldraw/tldraw/raw/main/assets/github-hero-dark.png) | 838 × 419 缩至 324 × 162。黑白主字与较小的产品类别字紧密组合，四周大面积空白。徽章之后一句用途，再列文档、实例、入门包。 | 学习字重和留白。把版本号放在次要位置，避免高度过大的空白挤走窗口。 |
| [Sentry](https://github.com/getsentry/sentry) · [浅底字标](https://sentry-brand.storage.googleapis.com/sentry-wordmark-dark-280x84.png) | 字标宽 280，下面一句小字。说明标题之后是多张功能图。窄屏改成单列，九张图离开各自的任务名后难以区分。 | 采用主次层级。每个产品画面单独命名，避免平铺图库。 |
| [Vite](https://github.com/vitejs/vite) · [字标](https://vite.dev/vite-dark.svg) | 近乎满宽的粗黑字在手机深色下变白，图形与字面同高。标识之后是徽章和再次出现的名称，闪电在正文充当节奏符号。 | 看重手机上的宽笔画和对比。名称只读一次，笔画内部的亮边不能切断轮廓。 |
| [Supabase](https://github.com/supabase/supabase) · [浅色横图](https://user-images.githubusercontent.com/8291514/213727234-cda046d6-28c6-491a-b284-b86c5cede25d.png) | 居中的品牌与小字左右相邻，整幅 838 × 329 缩为 324 × 127。手机上主标仍能认，副句很难读，图后再给产品定义和分项文档。 | 定位语保留独立字号，避免与桌面横图同比缩到手机。 |
| [DataEase](https://github.com/dataease/dataease) · [字标](https://dataease.oss-cn-hangzhou.aliyuncs.com/img/dataease-logo.png) | 约 300 像素的英文标识与短中文品类说明分层，手机上两行分别成立。徽章和语言链接占据了第二段空间。 | 借鉴中英文信息的层级，缩短语言导航。 |
| [思绪思维导图](https://github.com/wanglin2/mind-map) · [微信 Markdown 编辑器](https://github.com/doocs/md) | 前者双语原生标题在 324 宽时分行，分隔符留在上行末尾。后者的混排标题把最后一个汉字挤到第二行。 | 中文、拉丁字和版本分别量字面高度和占宽。整组缩放有下限，避免自动断开名称。 |
| [WeKnora 中文](https://github.com/Tencent/WeKnora/blob/main/README_CN.md) · [中文横图](https://github.com/Tencent/WeKnora/raw/main/docs/images/readme/hero-cn-light.svg) | 汉字大标题、金色重音、右侧功能表、底部特点并排。桌面文件页 1012 × 444，手机 324 × 142，右侧小字明显丢失。 | 中国读者能先读大字。细节退出封面，改由下方独立章节说明。 |
| [AFFiNE](https://github.com/toeverything/AFFiNE) · [横幅](https://cdn.affine.pro/Github_hero_image2.png) | 居中名称和动词标题后是浅底品牌横幅，图内又列平台和蓝色动作。横幅从 838 × 279 变为 324 × 108。图外入口从主页、社区、演示到博客、文档。 | 图内按钮缩得太小，也不会产生多个独立目标。入口只用真实链接，行动优先于社区。 |

## 产品与技术图像

| 参照与实物 | 实际画面和文字次序 | 取舍 |
| --- | --- | --- |
| [Zed](https://github.com/zed-industries/zed) · [编辑器](https://github.com/zed-industries/zed/raw/main/assets/readme/screenshot.png) | 名称、短介绍、一张整窗、安装。多栏编辑区、图线、终端、文件树和状态栏同时可见，无箭头批注。桌面图从 149 开始，手机从 197 开始，324 × 203。 | 首个实拍用一张完整工作台。远看分区，点击原分辨率看字段。 |
| [Cherry Studio](https://github.com/CherryHQ/cherry-studio) · [Agent](https://github.com/CherryHQ/cherry-studio/raw/main/.github/images/readme/agent-light-en.webp) / [知识库](https://github.com/CherryHQ/cherry-studio/raw/main/.github/images/readme/knowledge-light-en.webp) | 先下载、入门，再社群与截图。每张 2208 宽的窗口前有一行说明，助手展示请求、结果与交付物，知识库展示目录和来源状态。首张从 799 变为手机的 1241，图宽变为 324。 | 一句说清图中可查的动作。助手与资料检索分章。不借结果截图暗示未经验证的能力。 |
| [DBeaver](https://github.com/dbeaver/dbeaver) · [查询](https://dbeaver.io/product/dbeaver-sql-editor.png) / [关系](https://dbeaver.io/product/dbeaver-erd.png) | 查询、表格、关系、地图四张完整窗口位于简介和下载之间，桌面双列每图 400 × 262，手机单列每图 324 × 212。四图无独立说明。 | 保留窗口完整边界与呼吸空间。循迹的图、表、面板需要整行宽度和一句外置图注。 |
| [Immich](https://github.com/immich-app/immich) · [产品组合](https://github.com/immich-app/immich/raw/main/design/immich-screenshots.png) | 标识、品类、没有单独图注的多端拼图、语言、备份提醒。叠放的相册与地图靠色块辨认，竖屏小图在手机上缩成数列。 | 只取醒目的内容重心，保持单窗闭合。备份警示靠近安装与迁移。 |
| [Dify](https://github.com/langgenius/dify) · [品牌横图](https://github.com/langgenius/dify/raw/main/images/GitHub_README_if.png) / [工作流](https://github.com/langgenius/dify/raw/main/web/public/screenshots/light/Workflow@2x.png) | 先讲任务，接云端、自托管、文档，随后才有品牌图。工作流、助手、知识管道各用动词标题、短说明、深浅主题图，图上面板有重叠。 | 学习分章和前置动作。解释性插图与真实窗口各自成幅，避免拼接界面。 |
| [Excalidraw](https://github.com/excalidraw/excalidraw) · [浅底封面](https://github.com/excalidraw/excalidraw/raw/master/.github/assets/banner-light.png) | 手绘字与画布以同一图形语言表达用途，后接编辑器、文档、包、博客与服务。正文列表每项有图形符号。 | 插图用来解释能力。金融场景的功能名靠文字区分，避免用图标代替类别或证据。 |
| [思源](https://github.com/siyuan-note/siyuan) · [架构](https://github.com/siyuan-note/siyuan/raw/master/screenshots/SiYuan_Arch.svg) / [RAGFlow](https://github.com/infiniflow/ragflow) · [架构](https://raw.githubusercontent.com/infiniflow/ragflow-docs/main/images/structure.jpg) | 前者将本机分层和外部服务并列，后者用不同线型连接查询与数据入口。两张图都在标题后直接展开。缩到 324 宽分别只有 186、188 高，图例和小标签难读。 | 主图只保留能读清的组件与边界。模型复审另画一条有条件的路径，在正文保留等价说明。 |

## 编辑分镜建议

1. **识别。** 以中英文名称为唯一主体，版本保留一眼可读的次级字重。浅底深字和深底浅字分别核验。微弱的磨砂明暗限于字面内部。亮边破坏笔画、颜色过浅或版本小到难认时，优先保留字形。
2. **定位和入口。** 简中、英文和繁中共享一个产品名。下方用单行原生文字交代分析、关系探索、智能辅助三项工作。网站、Windows 版本页和指南各自是链接。语种切换独立成行。版本链接只表明目的地，安装包的可用版本以该页为准。
3. **产品揭示。** 首张实拍直接交代这是一款桌面案件分析软件。窗口中应能同时看到导航、工具、完整关系画布、对应流水和状态区。图外写明合成数据和所选关系，附原尺寸入口。所有语种和尺寸保持原始比例、四边和四角，周围留出空白。
4. **画布。** 用方向和时序解释如何读图，金额只在可查证的实际界面中出现。独立业务流程图交代导入、核对、分析、原始记录和导出之间的关系。逐步操作交给指南。
5. **助手与知识。** 助手重点说明问题、授权范围与查证工具。知识库独立说明从资料、Wiki 引文返回来源。无法实证的界面流程只以标明用途的原理图解释，不展示未经实证的模型回复。
6. **架构与复核。** 画面直接展开。先讲本机数据与可选联网服务的边界，再用独立图说明规则、本机独立判断、条件复审与程序核证，写清未决项交由人工处理。技术归属以源码和第三方声明为准。
7. **决定下一步。** 依次给出 Windows 获取、升级备份、隐私与分享范围、中文许可、贡献入口。正文的导出说明须显式区分图谱可见范围和整张画布的追踪流水。

### 标签和符号

Cherry Studio 的樱桃承担品牌识别，手机符号提示另一种平台。Vite 的闪电与品牌关联，Excalidraw 的画笔、图表和键盘服务于长功能清单。Immich 把警示留给备份，直接说明风险。循迹建议在封面、主标题、章节标题和主链接均不放 emoji。只在确有误用风险时使用原生文字提示，具体说明要备份什么、哪些内容可能外发。真实截图写明画面来源与合成性质，概念图标出解释对象。数据流向与权限条件始终有文字说明，不依赖颜色、箭头或替代文字单独传达。

## 观察条件与局限

- 直接读取公开 GitHub 页面和实际图片。Linux Chromium 无登录、禁脚本、减弱动态，加载 GitHub 样式、字体及图像，采集正文与图像尺寸。筛看 53 个外部项目首页和 5 个中文文件页。每页检查桌面浅色和窄屏深色，23 个外部页面追加反向配色，另查循迹基准与分支各四种组合。共 170 份视口记录。上表只选最有解释力的实物。外部图片、页面和临时地址不入库。
- 以实际渲染和图片解码判断图像。只在外链明确且可直接访问时列出素材直链。查看首屏、主要图组和指定架构段落，最长页面仅采前 9700 像素。个别状态徽章加载失败，未据此判断项目状态。未测登录态、原生移动客户端、视频播放或转化率。
- 仓库树页实测 1440、1280、1024、900、820、768、600、430、390、375、360、320 的正文宽度分别为 838、838、582、538、458、406、502、364、324、309、294、254。桌面独立 Markdown 文件页可达 1012。侧栏收合会改变可用宽度，不能只按设备宽度换算。
- 在同一环境仅量字，不据此确定字体。100 像素粗体下，Noto Sans CJK SC 的中文名可见高约 98 像素，Liberation Sans 的英文名约 74，DejaVu Sans 约 78。应按实际字面、重心和字距配平，再按 254、324、406、838 和 1012 的实宽检验。定位句以原生字号估宽后仍要在系统字体和放大模式下复核。
