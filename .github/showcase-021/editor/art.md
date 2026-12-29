> 已退役 · 仅作内部 QA。全部三案与主线均已撤下。

# 三次读图 · 第一轮

[三路汇入](archive/graph.webp) · [两笔同额](archive/pair.webp) · [从导出倒查](archive/export.webp)

左为 1280 CSS 像素，右为 390。均为静态构图试排，按钮是候选文案。素材来自本次 0.2.1 合成预览。按 [研究记录](references.md) 评阅。

1. 深色全图和问句能一次交代查询目的。缩到 390 时仍看得出分流与汇入，读不清账户名。**采用问题与图谱的结构**，改问「三家公司都给谁转了账？」。手机改用三条汇入边的局部，金额与答案另写正文，保留完整工作台入口。
2. 两张原行卡能引发好奇，放在一起却需要放大才能读。把它们移到第二个问题，网站让读者原位切换日期，保持原始字段位置不动。README 给一张关键近景和两份完整记录。
3. 先看导出适合已有目标的复核人。窗口标题只说明怎么导出，没有直接给出答案，而且读者可能误认 Excel 行号与 CSV 行号一致。将此场景放在结尾，用流水号跨文件核验。

## 采集记录

指定基准中的 app、static、frontend、contracts 与官方 preview_synthetic.py 在临时目录构建，Python 3.11，Node 24.22.3，Chromium，Linux。使用脚本的一次性合成环境，不访问业务实例。先用空白练习案试走，另在「案件与导入」新建「云杉项目 · 合成示例」复走并采图。仅选择官网 CSV 一次，10 个字段识别，12 行导入。流水全览全部上图，资金流向分层，金额、全部标签。双击日期对应行，在追踪核对的「本笔」点「明细」，分别查得原行 9、10。由「常用」的导出窗口下载 Excel。各图均为浏览器中的真实合成界面，不代表安装版验收。

| 原始视口，设备像素比 2 | 文件（assets 下） | 原图像素裁取，左上为原点 |
| --- | --- | --- |
| 1480 × 960 | workspace.webp | 整窗 |
| 同上 | graph.webp、recipient.webp | 2020 × 1110 @ 923,536 及 700 × 1060 @ 1814,556 |
| 同上 | import.webp、export.webp | 导入完成与 Excel 选择，分别为 1650 × 1280 @ 1110,372、1340 × 1440 @ 810,240 |
| 776 × 820 | row09.webp、row10.webp | 同一工作台缩窄，原始记录整窗 |

不重画文字、金额、节点、连线或导航。WebP 用于压缩。Excel 原样保存，检查见 [check_case.py](../checks/check_case.py)。表内统计包含多段流水，不能把加总值解释成预付款本金。

## 光学玻璃 · ImageGen 原始提示

> Create a wide landscape 2:1 photographic background plate for a premium Swiss optical instrument campaign. A single substantial physical optical glass loupe, an elegant low solid cylinder with a softly convex top, beautifully polished beveled rim, subtle pale blue edge tint, resting directly on a cool white matte surface. Seen from a near-overhead oblique angle, a narrow diagonal beam of afternoon light through the lens throws a precise luminous caustic, a soft indigo shadow and a tiny hint of spectral gold toward lower center. The lens occupies the far right third, very close and tactile, cropped slightly by the right edge. Entire left half empty, pale cloud white, visually quiet. Studio macro product photography, controlled sophisticated contrast, true refraction, spare and calm, beautifully imperfect real light, no decoration. Absolutely no writing, numbers, diagram, lines representing data, screens, UI, logos, mark, people, metal, handle or other objects.

首张输出为横向浅背景，右侧透镜、蓝灰折射与一道暖光。逐区检查未见文字、人物、图标、交易路径、数字或界面。它只承担背景光线，不参与事实表达。左下阴影跨过中线，文字须避让并核对对比度。图标单独取自仓库。
