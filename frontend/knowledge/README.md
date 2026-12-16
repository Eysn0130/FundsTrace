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
