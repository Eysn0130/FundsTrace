# 循迹 FundsTrace 0.2.1 · 首页与多语传播套件

## 接续入口

每次压缩后先读本文件，核对 `git status -sb`、`git rev-parse HEAD`、`git log -3 --oneline` 和相对下列基准的全部路径，再从首个未完成关口继续。首次协调回执只交付本记录和[编辑手记](editorial.md)。同线程后续目标接管实施，勿重复初始化。每个里程碑及压缩前补记依据、假设、取舍、产物、受测修订、结果、限制和下一步。提交自身的身份以 Git 历史和远端核对回执为准，下次记录补入前次 SHA。

**目标**　交付可直接审阅的 GitHub 分支首页、完整多语营销素材和与 https://fundstrace.cn/ 呼应的独立静态活动预览。三秒内让读者看懂桌面工具解决的具体问题，能亲手从一笔合成流水查到原行并导出。交付范围止于发布前创意分支。

**候选**　Eysn0130/FundsTrace，第四独立主线程独占 `codex/cloud-021-showcase`。指定主线基准 `bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`。仅在本 Cloud VM、同一持久会话工作，遵守发起端指定的模型选择，不路由、不降级、不委派、不调用外部文本模型。内置 ImageGen 仅用于获准创意。不同于仓库常规独立终审安排，本任务明确禁止子代理，不声称完成独立审查。

**写区**　只可新增或修改 `.github/README.md` 和 `.github/showcase-021/**`。保留根 README、源码、工作流、原媒体与品牌、许可和部署。若重叠，将新增工作隔离到本子树。工具、研究副本、草图、缓存和大宗证据放临时目录。只做普通里程碑提交和本分支 HTTPS 快进推送。每次先查暂存及未跟踪文件，再以 `git diff --no-renames --name-status bdb6ea4567e3e54f00f3291c40e76a43e4cfded3 HEAD` 验全部路径，查远端未分叉后推送，用同一完整分支 ref 比对远端与 HEAD。异常时保留现场。禁止强推、重写、重置、跨分支取材、PR、合并、标签、打包、共享 CI、共享或公开部署、线上改动及外部发信。

只读获准公开资料及本候选。不得接触个人设备、win92、其他助手或开发工作区、仪表盘、账号元数据、业务实例、数据库、私有数据、密封集、未获准发行材料或真实服务凭据。演示限公开合成材料。官网仅查公开页面与链接。不得上传私有素材、安装全局工具或钩子、启用遥测或广告追踪。

## 验收顺序

1. **事实与旅程**　核对现有 README、官网首页、示例、指南、下载、公开发行与集成状态、本基准 0.2.1 可见操作和获准界面素材。建立独立的主张、来源、素材与修订对照表。分别记录源码、实际入口、安装包、发布证据。比对官网云杉与仓库 harbor-path 的逐笔身份、笔数、来源、币种和定点合计，只选一套。核实分流、共同收款方、原始行、导出内容和局限，不推断钱款同一性、用途或法律性质。
2. **研究与创意**　独立查看至少六个优质项目的 README 和桌面产品页（候选 Immich、Bruno、Penpot、Excalidraw、AppFlowy、DBeaver）。比较首屏之后的结构、实例、明暗移动阅读和下载步骤，不复制文字、界面或商标。按最新 GitHub Docs 核对 README 优先级、GFM 清洗和相对链接。应用下列指南，形成三套真正不同的首屏构图实样。Taste 分概念、首次实现、最终反向检查三轮，逐轮记证据和改动。
3. **编辑**　简中为主，完整英语及第三语种（暂选繁体中文，保留简中界面原词方便对照）。各语言互通，逐项本地化正文、替代文字、图注、操作和分享语。每个主要段落、标题、关键句、图注与行动链接写三案，从准确、亲切、节奏和理解成本比较，精简记录另存，读者只见定稿。以明确的 0.2.1 产品口吻写作。无开发提示、路线图填充、虚构指标、采用量、评价、安全或覆盖承诺。未证实功能另做完整但不对外链接的编辑备选，注明来源、验证门槛与替换位置。不暗示界面已翻译或安装包已发布，不依赖假设标签。
4. **制作**　沿用批准图标，保持比例、颜色和底色。用克制的玻璃质感、光线和清晰对比突出一个真实操作。合成数据实拍须标来源、版本与环境，概念图明标设计示意。ImageGen 有价值时仅做原创意象或背景，记录精确提示与逐张审核，禁止生成文字、账号路径、图表、界面或证据。不可用则记录原因并用原创矢量、排版和实拍。交付可维护的架构与交易流向图源文件、必要的明暗适配、压缩本地媒体、静态动效封面、社交图、分享文案及元数据建议。
5. **入口与归属**　GitHub 只用受支持标记，无脚本或 CSS 依赖。保留安装、操作、隐私限制、源码、文档、贡献和许可入口。静态活动页与首页双向导航，逐跳核对官网、可用示例、指南、实际下载和回程。以代码、通知和上游链接说明 DuckDB、DeepSeek Harness（DSH 插件、技能、MCP）、G6、llama.cpp、Electron、Rust 等实际职责，区分本地推理、选配联网与仅预览范围，不暗示背书。源码可见，中文 LICENSE 为准，保留历史 MIT、特别授权与第三方权利。
6. **交付检查**　尽可能检查非默认分支真实 GitHub 渲染，与忠实 GFM 对照。逐语言查看整页截图，覆盖手机、桌面、明暗、缩放、键盘与焦点、减弱动态、对比度、字体、图片体积、替代文字、溢出、CSP 安全格式及链接。复走示例和下载，修复后复验。最终在本线程交付精确路径、可查看的预览、测试、未验项、替换条件和远端 SHA。不得把模拟渲染记为线上实测。

## 依据与检查点

- 仓库依据见 [协作规则](../../AGENTS.md)、[贡献与验证](../../CONTRIBUTING.md)、[品牌](../../docs/brand/README.md)、[数据边界](../../docs/source-boundaries.md)、[中文许可](../../LICENSE)、[许可说明](../../docs/licensing.md)、[第三方通知](../../THIRD_PARTY_NOTICES.md)。改变 Web 行为前查 [Modern Web Guidance 1.0.2](https://github.com/GoogleChrome/modern-web-guidance/tree/2b4aa13a72dd47cd135b06ce5abfccd92e19b24f/skills/modern-web-guidance/guides)。
- 2026-12-29 UTC，初始检查。HTTPS 单分支无标签浅克隆，远端、HEAD 与指定基准一致，工作树干净，原先无 .github/README.md。保留原首页。已核对 [good-readme](https://github.com/evilmartians/agent-skills/blob/f86d39585f1c75dfffdcf7b6285263c7a8cb1e81/skills/good-readme/SKILL.md)、[design-taste-frontend](https://github.com/Leonxlnx/taste-skill/blob/7de35f0ae302b709f3d3e402d637288bd0298632/skills/taste-skill/SKILL.md) 与 [taste-copywriting](https://github.com/Leonxlnx/taste-skill/blob/7de35f0ae302b709f3d3e402d637288bd0298632/skills/taste-copywriting/SKILL.md) 的文本入口。Taste 最高稳定版本标签 v2.6.0 对应指定提交。临时获取，未启用其钩子或脚本，使用前逐项审计。内置 ImageGen 可调用，本次未生成图像。
- 初查 [示例](../../docs/examples/harbor-path/README.md) 与 CSV，Python csv + Decimal 复算见编辑手记。未验官网一致性、XLSX、实际导出、当前发行或界面。手记为概念筛选，三套实样和三轮视觉核验仍待完成。下一步从关口 1 对照官网示例与 CSV，先查共同收款方及原行，再锁定首屏。

### 实拍与三案 · 2026-12-29

同线程持续目标已接管，首次回执 adaa7c2b61ce45859b324050ce7fe61ad1577013 远端已核实。后续直接实施至终稿，勿等待协调交接。当前应用受测基准 bdb6ea4，首页仍保留原状。官网 /、/docs.html#examples、/download.html、/assets/fundstrace-synthetic.csv 均取得，示例 CSV 与仓库逐字节相同。GitHub latest 与 releases/latest 同指 v0.1.17，官网未提供 0.2.1 安装包。首要操作选回放与合成练习。

已完成 [六组对读](editor/references.md)、[实拍与概念轮](editor/art.md) 及 assets 内的候选截图和真实合成导出。临时构建初次漏带 contracts，补齐基准原件重建成功。新建云杉练习案，实测同额两笔分属第 9、10 行。python3 checks/check_case.py 通过。旧例和官网只列两张表，实导有六张，保留按追踪流水号查找的共同动作。ImageGen 光学图已审，待压缩排版。下一关完成三语文案比较、图解与正式首页和静态页，继续逐项补证。未测 Windows、发布包、真实服务，不接业务数据。
