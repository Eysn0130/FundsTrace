# 知识库页面

`frontend/knowledge/` 是工作台「知识库」页面（`desk.js`）、离线只读快照阅读器（`reader.js`）和 Markdown 链接辅助脚本（`link-mask.mjs`）的源码。`static/index.html` 末尾以 defer 载入 `/api/knowledge/rail.js`（源码 `rail.mjs`，不含 React）：后端在其中填入新的窗口令牌，不改动已绑定的会话和运行中的任务；它只插入导航按钮、注册页面，工作台就绪后空闲时或首次打开页面、查证引文、设置页时再载入 `marked.umd.js` 与 `desk.js`。窗口令牌和会话只在页面真正绑定时才切换。

## 构建

依赖用前端包自己的 Vite：

```sh
npm --prefix frontend ci
npm --prefix frontend/knowledge ci
node frontend/knowledge/build.mjs static/knowledge
```

产物（`rail.js`、`desk.js`、`desk.css`、`reader.js`、`reader.css`、`inter.woff2`、`link-mask.mjs`、`THIRD_PARTY_NOTICES.txt`）写进 `static/knowledge/`，由该目录的 `.gitignore` 排除，不入库。构建只替换这些文件，目录里入库的 `marked.umd.js`（marked 18.4.2，按 SHA-256 固定）和 `MARKED-LICENSE` 保留。不带参数时输出到 `frontend/knowledge/dist/`，只用于自查。

没有挂载知识库（网页模式）、没有引擎或没有构建产物时，`/api/knowledge/rail.js` 返回空脚本，工作台照常工作，只是没有知识库入口。安装包由 `scripts/build-windows.ps1` 在打包后端前构建到 `static/knowledge/`，`scripts/build_desktop_backend.py` 把整个目录按清单带进后端资源。

## 桌面接线

- 后端：`desktop_backend.py` 用 `app/services/knowledge/desktop.py` 挂载 `/api/knowledge`。引擎文件夹和可执行文件摘要来自 Electron Main 的启动信息（`knowledgeEngine`）；摘要不符或没有引擎时页面照常打开，生成类操作报告不可用。问答复用后台复核已核对的 Harness 目录，未就绪时问答不可用。
- Agent 主页：`desktop/harness/knowledge/` 在案件 Host 启动时登记「知识库查证」模型与预设，只有用户在模型菜单里选中时才使用；普通对话不变。
- 案件包（`.fundcase`）不含知识库；导入的案件从空知识库开始。

## 读取原件

支持 `.docx`、`.xlsx`、`.pptx`、`.pdf`、`.txt`、`.md`、`.csv`、`.png`、`.jpg`。每段文字都带原件里的位置，读不出的内容按种类和位置列在导入清单的文件行和文件属性里（“未读出：图片 2 张（正文 第 4 段）”），不会悄悄丢掉。

- **Word**（`app/services/knowledge/office.py`）：正文、表格、内表、内容控件、文本框、页眉页脚、脚注、尾注、批注各为一段。正文读修订后的文字。删除、移走、带删除线的文字和待接受的插入另列在最后，只供翻阅原文，不进索引，也不用来证明或反驳任何说法。图片、图表、公式、没有保存结果的域、嵌入对象和自动编号只列为未读出。
- **Excel**（`sheets.py`）：按 Excel 的显示写出，显示没有写全时补上“存储值”，准确的存储值留在单元格数据里。公式取文件里保存的结果并标“公式结果”；没有保存结果、文件要求重新计算、或数字超过 15 位时，只把该单元格列为未读出。隐藏的工作表、行、列在位置里标明。
- **PowerPoint**：按放映顺序逐页读文字、表格、组合、SmartArt、备注、批注，以及版式和母版上的固定文字。
- **PDF**：文字层之外还读批注、文本框和表单。有文字层的页面，其中的图片、签名、删除线、隐藏的批注和表单项只列为未读出。
- **批注和隐藏的内容**（Word 隐藏文字，Excel 隐藏的工作表、行、列，隐藏的幻灯片）照常索引，可以反驳一个说法，但不能单独证明它。只有它们写到时，问答改为列出原句和位置。
- **文本**：UTF-8，或能严格解码的 GB18030，其余编码拒收。

每份资料记着导入时的读法代次（`materials.READER`）。改变已有文件的读出结果时要加一代，并保留旧读法，否则已发布版本的位置和引文对不上。

## 已知限制

- 对话里的查证按案件各自接上资料，与页面绑定无关，也不占住页面。同一时间只办一项任务，其余提问会提示稍后再问。
- 同一时间只有一个页面绑定知识库。页面离开时用 `leave` 放开，由下一页在后台接管。有处理资料的任务在跑时，只要原页面仍在跟进（每 0.5–1.7 秒查一次进度），别的窗口打开知识库会提示“另一个窗口正在处理知识库任务，完成后再打开。”；原页面关闭、刷新或切走超过 8 秒后，打开同一案件同一知识库的页面接手原会话，任务继续，打开其它案件或另一个知识库仍要等任务结束。
- 后端只认最近发出的 32 个窗口令牌（每次载入入口脚本发一个）。同一次运行里打开或刷新页面超过 32 次后，最早的页面绑定会被拒绝（“原页面已关闭。”），刷新该页面即可。
- 工作台缺少导航、页面容器或“分析”按钮时，入口脚本不添加知识库按钮和页面，其余功能不受影响。
