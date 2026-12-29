# 商宣制作札记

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
