# 封面排印与光学检查

[日光](../assets/title.webp)和[夜光](../assets/title-dark.webp)使用同一套 H 字形和同一图标，只在玻璃、照明及背景上区分主题。封面只放「循迹 FundsTrace」与批准图标。封面之外的说明、语言和导航使用可选取的正文。

## 排印

在相同字高和灰度下比较 16 组中西文字形。无衬线方案的粗斜笔与高光重叠，小尺寸下易显粗糙。窄字面宋体会使「循」的细横相连。H 的楷意笔端、开阔字腔与拉丁字的耳部和收笔能在小尺寸保留区分度。按可见字高对齐，中文为西文的 1.033 倍。中文跟踪量 0.006 em，西文 −0.017 em。两段文字留出 0.373 个拉丁字高。

- [Noto Serif SC](https://github.com/google/fonts/tree/d50d12f162efc7bde4ce60f64b03949c56c9f317/ofl/notoserifsc) 495。Copyright 2012 Google Inc. All Rights Reserved.
- [Newsreader](https://github.com/google/fonts/tree/d50d12f162efc7bde4ce60f64b03949c56c9f317/ofl/newsreader) 518，光学尺寸 36。Copyright 2020 The Newsreader Project Authors.
- 两款字体按各自目录中的 SIL Open Font License 1.1 使用。仅交付排印成品，无字库分发。HarfBuzz 塑形，取字体外轮廓建模。

## 光学

研看 [DeerFlow 首页](https://github.com/bytedance/deer-flow)的[短片](https://github.com/user-attachments/assets/a8bcadc4-e040-4cf2-8fda-dd768b999c18)。开篇透明材质有明亮边缘和可见侧壁，约 12 秒处有柔焦和清晰轮廓并置。仅取光学观察。未复用该作品的字形、模型、图像、音视频或界面。

Blender 4.3.2 Cycles。字面、倒角、侧面和背面均有实体几何。玻璃折射率 1.506，覆以低粗糙度的散射，冷暖反射板分置两侧。三次试光对照柔和日光、透明直射和夜间侧光。直射光透过笔画中心，损失了「循」的横笔。日光版收低折射背景亮度，夜光版保留深蓝暗部。两版在 2520 × 756 渲染，检查 838、324、254 像素正文宽度。

[品牌目录](../../../docs/brand/README.md)中的批准 PNG 只按比例放入预留位置。图标保持原有正方形、底色、透明边界和色彩，不参与折射、阴影、倒角或重绘。[站点图标](../assets/icon.png)与[原文件](../../../docs/brand/icons/icon-256.png)逐字节一致。
