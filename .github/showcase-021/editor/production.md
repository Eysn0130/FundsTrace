# 商宣制作札记

下文按制作时间记录美术研究、生成提示、材质尝试与早期影片。现用[整窗主片](wide.md)保留原始交易带与字标，软件段用同一份合成源表重拍。旧版光学透镜、纸页和费用主题均留在制片史中。

## 工具与判断

[GPT-6.3 指引](https://developers.openai.com/api/docs/guides/latest-model#code-driven-animation)把 Blender 和 WebGL 作为例子。动线、物理关系、完整构图和对相邻帧的检查直接影响成片。OpenAI 的[场景实录](https://developers.openai.com/blog/architectural-visualization-with-astra)描述了如何先用 Blender 的 `bpy` 搭建可编辑物体，再对照材料近景，检查法线、倒角和相机运动，最后用 Cycles 输出 30 秒、900 帧并直接合成。[另一例](https://developers.openai.com/blog/building-afterlight-with-astra)让光照和反射随画面重算。这些是方法参考，不代表对循迹或本片的推荐。

[Strata](https://developers.openai.com/showcase/strata)用始终可认出的芯片连接不同空间。[Silk](https://developers.openai.com/showcase/silk)让前一次变化造成下一次变化。循迹的处理是沿一条细金边找回账面上的一行。早期三层底座没有这样的作用，弃用。同样舍去上一轮的转盘和霓虹光轨。另见[参考影片逐镜分析](films.md)。

[MCP](https://learn.chatgpt.com/docs/extend/mcp)让客户端调用已连接工具。[发布说明](https://openai.com/index/introducing-gpt-6-3-astra/)也明确举出编写专用渲染器、反复调光的路径。本次使用隔离云机现有工具，不接第三方生成服务。视觉分析、概念图和逐帧渲染分别核验。未使用已[停用](https://help.openai.com/en/articles/20001152-what-to-know-about-the-sora-discontinuation)的 Sora 服务。

## 材质草图

内置 ImageGen 的一次全新生成。没有上传品牌、项目界面或账单。PNG 为 1672 × 941。整幅检查有一条弯曲的透光带、磨砂面、暖色细边和纸上聚光。未发现文字、数据、图表、人物、商标或界面。只作为布光、景深与用色参照，画面不变形、不移植到动画中。原始提示如下。

> Create a cinematic, landscape 16:9 material study for an original high-end optical-glass and fine stationery film. Extreme close macro photograph, shot very low with a 90mm cine macro lens, beautifully restrained composition. A single exceptionally clear, thick, supple ribbon of optical crystal glass is lifting and undulating gracefully above heavy ivory cotton paper in one elegant sculptural S-wave. It has a broad silky satin-frosted center and perfectly glossy transparent, carefully polished rounded edges. One impossibly fine hairline of warm champagne gold leaf runs just inside one clear edge, catching sunlight. We see right through the material to the subtle grain of the paper and its displaced reflection. At left foreground we are intimately close to the glinting bevel. The ribbon lifts towards the center and curves away into soft focus at rear right. Natural angled sunlight from a very tall studio window, deep petrol and midnight navy out-of-focus shadows in the upper background, a warm cream pool of sunlight and sharp, almost liquid refractive light on the paper beneath, a faint spectral glint where the crystal turns. Rich blacks alongside luminous soft whites. Focus on one razor-sharp, immaculate, dimensional polished edge catching light. The lighting tells the story. Real physical materials shot on a soundstage by a master product cinematographer. Large, bold, minimal, tactile, quiet. No typography, no numbers, absolutely no writing on the paper, no logo, no text, no UI, no charts or diagrams or data, no layered bars, no rectangular plinths, no platforms, no panels, no neon, no sparkles, no hands, no people.

## 独立制作

片头的玻璃带按曲线切线建立局部坐标系，截面有抛光圆边、内侧窄金线和雾面中心。相机、光源与表面分别运动。沿入射角计算反射、透射和全反射，折射光按色散参数投到纸面。材料微结构、纸纤维、窗口光源和虚焦均在渲染时重算。临时工具包括 Blender 4.3.2、[Intel Embree](https://www.embree.org/) 4 的射线求交和 [FFmpeg](https://ffmpeg.org/)。工具、库和缓存不随传播文件分发。图标和字体另见[排印记录](typography.md)。

## 试映与工艺检查

[商宣日光封面](../assets/daybreak.webp)由同一场景单独曝光，1920 × 1080，96 个采样，按快门分为三个时点。WebP 120,842 字节，SHA-256 为 `bf93b06c32b8bbe44c92f0430ddd496ab52bdddd022a9c8e1acde32c03d2aee5`。第一次运动测试只有光点在走。第二次增加抬起和沿曲线转动，输出 69 个真实画面，928 × 522，24 帧／秒。临时试映片全部解码，未把它用作完整版。

给玻璃带排印的金额取自[实拍所用的北仓运费表](films.md)。按合成 CSV 原顺序排列，以含表头的原行号计数。用浏览器排版 22 份字模，检查每行的字面边界和各栏间距。重点记录为第 8 行、2026-05-07 17:34:31、CNY 12,430.86。造型和空间关系仅为概念演绎。时间和编号用 [Manrope](https://github.com/google/fonts/tree/b31870aff700ab7a1d74fa0c6887d95beb9e0037/ofl/manrope)，数字用 [Newsreader](https://github.com/google/fonts/tree/d50d12f162efc7bde4ce60f64b03949c56c9f317/ofl/newsreader)。保留渲染结果，不分发字体。

## 档页与斜光

第二张材质参考同样由内置 ImageGen 全新生成，PNG 1672 × 941。可见空白悬纸、窗、金边、台面和斜光，不含标志、账户、文字、图表或人物。图上方有悬线，正式场景舍去。它只用于研究透光顺序与景别。实际空间中每张纸有独立曲率、厚度、位置与两面，边缘按几何截面密合，投影随遮挡和光照变化。

> Landscape 16:9 product cinematography study. Stage an extraordinary real kinetic paper sculpture in a lofty, dim, hushed design atelier at sunrise. A hovering, voluminous open spiral of many separate, perfectly clean warm white cotton stationery leaves, fine tracing paper and a few optically clear glass leaves. The delicate sheets are suspended in an exquisite radial fan around a hollow center, like an impossibly fanned open book curving into a single sculptural vortex. From the camera we see into its center. We can see that they are individual sheets with gentle organic bends. The sheets turn at successive angles from facing the camera to almost invisible edge on. A single clear beveled optical glass leaf catches the morning sun with an exquisitely thin warm gold leaf edge. One natural window light pours diagonally down from the back right through the translucent pages, backlighting their fibers and casting a stunning pattern of long radiating shadows onto the warm ivory limestone table underneath. Cool inky petrol blue walls, a soft out-of-focus architectural mullion in the background to left, hazy silver sunbeam in air. Enveloping atmospheric luminosity. Frame the sculpture 3/4 from slightly above, 65mm cinema glass, airy off-center Swiss art direction. Bold, spare, tactile and restrained, an ultra high-end luxury technology art film photographed on a real set. Awe and quiet. No letters, no words, no lines of text, no prints or drawings on the sheets, no numbers, no graphics, no financial charts, no interfaces or devices, no brand marks, no human figures. No literal flower, no sphere, no metal stand, no neon lighting or sparkles.

演示仅借用同一批合成素材中的计数和排印内容。每一页代表一条记录。旋转所用的空间关系没有业务含义，不能读作节点距离、账户排序或资金路径。

## 从玻璃到纸页

第一次切换时，两道金线在画面中央相差约 14°。调整玻璃的取景和相机倾角，切点前后为 20.8° 与 20.5°。三次离散曝光使移动中的数字出现重边。后续快镜改在一次快门周期里逐条采样光线，每条都根据瞬时视点和几何求交。运动模糊在渲染时产生。转回纸面的金边按斜线方向相接，叶片边缘为 119.1°，纸面金线约为 −61°。

岩面第一次出现杂斑，投影与右上的光束不一致。比较四处入射位置后，把台面主影移向左下，保留后方窗户提供的冷色环境光。镜头给下方的影子留出余量。纸面仍留在空中，能看见厚度和叶片之间的透光。

[纸页静帧](../assets/folio.webp)按同一场景单独曝光，1920 × 1080，每像素 89 个采样，WebP 87,010 字节。SHA-256 为 `4bd49ba066ef4aaaf97e6cd8c079775e62d669c3932e4ee1c4b5d9480283225d`。

## 纸面上的透镜

第三张参考图由内置 ImageGen 独立生成，PNG 1672 × 941。检查原图，画面只有一枚无框透镜、纸、布面边角、一条金线与日照。没有文字、数据、图标、人物或控件。只提取了窗框倒影、纤维的尺度与着地感等观察。未将图片作为贴图、影片底片或变形素材。

> Wide cinema frame, 16:9. Original art direction material test for an artisanal optical studio. A breathtakingly tactile still life shot on a macro lens from a gently tilted 45 degree overhead angle, late afternoon light. One single lens on a blank ivory cotton rag paper folio. The lens is a perfectly clear, thick circular optical-grade glass reading stone, very shallow convex upper surface, transparent flat polished bottom, a gently radiused rim. No frame. Its beautiful and precise lens edge reveals several tiny prismatic reflections of the windows. On the surface of the paper a single hair-fine metallic gold foil line runs diagonally, arching softly from left to right, sharply visible through the glass and subtly refracted surrounding the magnified center. One soft angular shadow across the paper and a shimmering elongated caustic concentrates a sliver of sun in a golden crescent. A small corner of midnight petrol blue linen binding visible. Blank unprinted ivory paper, quiet generous space, no props in the foreground. Deep calm, delicate details, tangible vellum fibers, real gravity, precise cool white window reflection, warm sunbeam, atmospheric falloff into darkness. Very restrained contemporary art direction. It feels like high-end analog photography, a frame from a watchmaker's advertisement. No fake rainbow halo, no chrome, no blue LED, no futuristic elements. No writing, no glyphs, no numbers, no lettering, no maps, no charts, no logos, no screens, no user interface, no watermark, no humans. Glass and paper only.

实际镜头用球面顶、环形抛光边和磨平的底面围成单个光学实体，分别计算向外的反射和透过透镜的光。把日光经透镜投向纸面，按波长取不同折射率，叠加窄弧形补光。薄金线与油墨分开着色。排版沿用玻璃带的两种字形。对照了只印金额、带流水号和带日期时间三版。时间可以在独立操作片中核对，流水号重复视觉信息且难在窄屏中记住。

六组字模从合成原件读取。行号包括表头，故数组第 7 笔为第 8 行。排字程序将宽度或高度越界视为失败。第一遍日期重复包含时间，校验拦下后拆开两项重算。行号、金额、币种、流水号、日期和时间检查通过，临时字模 SHA-256 为 `f93b010df385d63225196bf7c4b93e6ae7a1ed830e6c57b159825a97126532c7`。末镜不放原表、交易清单或界面。

## 初剪中的接点

下表保留第一支完整样片的分镜与验证结果。正式剪辑按[镜头复盘](motion.md)修订了对话、笔记和资金图。回到付款方、右键菜单和原始记录表单已退出商宣。

第一支纯材质片用同一条金边贯穿玻璃和纸页。它没有回答为什么这项工作需要循迹。现在让动作从产品里发生。片名《第八行》，对应实际账单中的行号。制作时先用隔离窗口拍完整工作区，再把完整的原生画面安装到透视正确的三维显示面上。使用原创 C++ 场景、[Embree](https://www.embree.org/) 的加速结构、沿光线采样的镜头快门和 FFmpeg。镜头近距离看一项细节时，画面之外仍保留桌面其余部分。没有让生成模型重画节点、票据、数字、回答或图标。也没有用三维画面冒充独立操作录屏。

| 镜头 | 接点 | 复核及修正 |
| --- | --- | --- |
| 从单笔到图谱 | 在 1,202 个交易位置中先读出一笔 361,279.92 元，转到千户网络上同一笔。 | 镜头沿真实坐标切换到收付两端。此处是另一份合成材料，见[工作区边界](continuity.md)。 |
| 从图谱到问题 | 切到北仓，左侧两笔金额，右侧三轮历史。 | 对白先测试长短两种问句。保留短句和计算，去掉移镜间空白。 |
| 从回复到文件 | 相机对准侧栏里的复核意见。纸页抬起，同一金额进入白板和汇报。 | 以两套文件实拍与排版结果对照。第一版纸后露出半个窗口，移走后调整切点。修正汇报大字左缘被切的首位数字。 |
| 从笔记到图谱 | 同额接到笔记正文。在编辑器输入双链，再看三步引用路径。 | 读取已保存的文本，比对链接。人工记录和测试宿主的工作范围见[编辑器实验](continuity.md)。 |
| 从引文回画布 | 跟住蓝绿色的复核条目，切到付款方，连续切换中心账户。 | 真实 G6 依次是 16/17、6/5、4/3、4/3、5/4、6/5（账户/有向关系）。图谱只显示接邻关系。最后回到原来的付款方。 |
| 回原行 | 14,291.65 元的连线打开「去向」。取出 12,430.86 元所在的原行，金边接到纸页与透镜。 | 黄点与核对列表的操作过程留在独立影片，不认定后续支出。保留文件名、时间、金额和原行号。 |
| 收尾 | 08 与片名相合。 | 字样 H 与原图标单独呈现，无版本和副标。 |

比较了数据带特写、六种视角的千户圆环与单条玻璃记录。缩到 320 像素后，圆环只剩细点。选择[片中 12,430.86 元](../assets/premiere.webp)作海报。源自三维剖面与铜金切边的第 197 帧，画面可读 CNY，金额与上下两行有明暗差。1920 × 1080，126,146 字节，SHA-256 为 `5f8b0ceafe8dd701ec0c83370bb8df049aeacc60a296f8ea870e1dcc3d5a3936`。

首支完整工作样片为 864 × 486，无声，1,008 帧，全部回解，校核近景数字、出画与入画方向。SHA-256 为 `4c83990c344a25b65a9d238b631b1621e09c286c60078c4fd1e5ff66604c6f1a`。此为试映记录。对外片需另以母版与成片核查。
