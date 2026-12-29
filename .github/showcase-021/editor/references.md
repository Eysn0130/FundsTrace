# 取舍依据 · 2026-12-29

## 首页与产品页对读

从公开仓库首页实际渲染的 article 读到安装与贡献入口，对照同日产品页的首屏、实例和下一步。另将这六对页面的静态内容在 390 × 850 Chromium 中分别按明暗偏好排版。README 使用 GitHub Markdown CSS，产品页只加载能取得的样式，禁脚本、远程图片、登录与遥测。此轮可比较链接换行、文字密度和阅读次序。外部图片按替代文本占位，不能据此评定原图质量或网站实机配色。Penpot 产品页的静态重放为空，按取得的原始 HTML 阅读。以下是本项目采用的编辑决定。

| 对照 | 读者从哪里入手 | 在循迹的取舍 |
| --- | --- | --- |
| [Immich](https://github.com/immich-app/immich) · [产品](https://immich.app/) | 仓库把演示、安装要求和备份提醒前置。产品页让人先看相册或进入演示。 | 先给可重做的 CSV，备份说明紧跟导出。窄屏避免多行语言墙。 |
| [Bruno](https://github.com/usebruno/bruno) · [产品](https://www.usebruno.com/) | 用本地文件解释 Git 协作，产品页并列下载与文档，仓库才展开多种安装方式。 | 让人知道文件在哪，示例和 Windows 版本信息各走一步，命令收进折叠区。 |
| [Penpot](https://github.com/penpot/penpot) · [产品](https://penpot.app/) | 开头可展开演示，随后按设计、检查、集成讲工作，另有自托管入口。 | 真实图谱先给结果，技术图留给继续阅读的人，静态封面本身要能说清问题。 |
| [Excalidraw](https://github.com/excalidraw/excalidraw) · [产品](https://plus.excalidraw.com/) | 区分在线画板与嵌入包，产品页从画布到协作再到用例。 | 看网站回放与下载软件使用不同动词。把图谱放在功能清单之前。 |
| [AppFlowy](https://github.com/AppFlowy-IO/AppFlowy) · [产品](https://appflowy.com/) | 按看板、页面等任务展示，用户安装与开发步骤分开。产品页区分自托管和直接进入。 | 用同一文件串起各屏，保留复核动作。手机上一屏只读一个重点。 |
| [DBeaver](https://github.com/dbeaver/dbeaver) · [产品](https://dbeaver.io/) | 下载、运行、文档、架构顺序清楚。站点按版本与使用场景分流。 | 在 Windows 链接附近说明平台、签名与升级边界。避免把可读源码等同于商业授权。 |

## 规则如何落地

[GitHub README 文档](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-readmes) 明示查找顺序为 `.github`、根、`docs`，相对地址从该文件出发。分支树和文件页均须验证。中文以 `../docs/` 回根，译文再多退一级。按 [GFM](https://github.github.com/gfm/) 处理段落、标题、折叠区空行及 HTML 过滤，另核对 GitHub 清洗后的实际链接与图像。主题或媒体条件失效时仍有默认图和原生正文。

- [Evil Martians](https://github.com/evilmartians/agent-skills/blob/f86d39585f1c75dfffdcf7b6285263c7a8cb1e81/skills/good-readme/SKILL.md) 的小样例换成能对照输出的桌面流程，保留源码可见许可边界。先看共同收款方，再解释账户数、关系数和安装。
- [Taste 2.6.0](https://github.com/Leonxlnx/taste-skill/tree/7de35f0ae302b709f3d3e402d637288bd0298632/skills) 取单一视觉主体、三秒读题、直述动作与窄屏复核。按 data-picture 用直接标注的同币种金额和方向，线宽不编码金额。不安装钩子，不运行外来生成脚本，用本地 Chromium 做同尺度比较。
- [Modern Web Guidance 固定版](https://github.com/GoogleChrome/modern-web-guidance/tree/2b4aa13a72dd47cd135b06ce5abfccd92e19b24f/skills/modern-web-guidance/guides) 参阅 css/responsive-design、accessibility/accessibility、visual-design/dark-mode。保留语义结构、原生控件、图像比例、相对字号和系统配色。
