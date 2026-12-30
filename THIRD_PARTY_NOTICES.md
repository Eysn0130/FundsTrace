# Third-party notices and source provenance

FundsTrace is maintained in this repository by Eysn0130 and contributors. It continues a pre-existing colleague-developed application; the initial repository import is a maintenance snapshot and does not assert sole authorship of that earlier work. Existing author and copyright notices are retained. The maintainer originally selected MIT; its complete project notice is preserved unchanged in `LICENSES/MIT.txt`. On 2026-10-21 the maintainer adopted the FundsTrace Community Use and Source License 1.0 for content within the team's authority to license: the single `LICENSE` contains the Chinese controlling text followed by its complete English reference translation. This source-available license does not withdraw existing MIT permissions, including for MIT-licensed content retained in a later snapshot, or replace any third-party license. Scope and the transition boundary are documented in `docs/licensing.md` and `docs/licensing.en.md`.

The maintainer has confirmed non-exclusive contribution authorization from CodeHaven969 and linzijie6524 and their special permission under section 7 of `LICENSE` for continued Agent development and integration into their own closed-source or commercial products. The maintainer has expressly confirmed that the original colleague-developed code falls within those contributors' confirmed comprehensive authorization. This records the maintainer's confirmation, not an independent audit of authorization documents, and does not establish authorization for other unconfirmed material or waive historical MIT rights or third-party obligations. The original source provenance and author notices remain retained.

中文说明：当前许可为《循迹 FundsTrace 社区使用与源码许可协议 1.0》，唯一的 `LICENSE` 包含中文正文和完整英文参考译文，以中文为准；中英文适用说明见 `docs/licensing.md` 和 `docs/licensing.en.md`。历史 MIT 原文及既有权利继续保留，所有第三方组件仍按各自原许可使用。维护者已明确确认原同事开发代码属于两位贡献者已确认的完整授权范围；此处记录维护者确认，不表示已独立审验授权文件，不据此推定其他未确认材料的授权。原来源与作者通知保留。

## G6

The retained G6 4.8.19 browser bundle is maintained with one documented local validation patch. Copyright (c) 2018 Alipay.inc; MIT. The complete notice is in `static/vendor/G6-LICENSE`; patch scope and exact local hashes are in `static/vendor/G6-PATCH.md`. This notice does not identify the local pre-patch file as an independently verified upstream tarball.

## Tabler Icons

The workspace uses 24 outline SVGs from `@tabler/icons` 3.35.0, downloaded from the npm registry with the published SHA-512 integrity verified. Copyright (c) 2020–2025 Paweł Kuna; MIT. Their source files and complete notice are retained in `static/ui-icons/`. The 2026-10-15 workspace refinement changes only `chevron-down.svg` stroke color to `#bbcada` so the same licensed arrow is readable as a local select background; other icon paths are unchanged. Upstream: https://github.com/tabler/tabler-icons. These are local resources; rendering does not request an external icon service.

The import workflow also retains the unmodified `check.svg` from Tabler Icons v3.35.0 (`icons/outline/check.svg`, https://github.com/tabler/tabler-icons/tree/v3.35.0), under the same MIT notice in `static/ui-icons/LICENSE`. It is a bundled local resource.

The unified import workspace retains unmodified Tabler Icons v3.35.0 SVGs as `static/ui-icons/import-*.svg`: outline `circle`, `circle-dot`, `circle-minus`, `clock`, `loader-2`, and filled `circle-check`, `circle-x`, `alert-circle` and `circle` (the last two are retained as `import-circle-alert.svg` and `import-circle-filled.svg`). Source: https://github.com/tabler/tabler-icons/tree/v3.35.0/icons; MIT notice: `static/ui-icons/LICENSE`. They are bundled locally with no icon service or new runtime dependency.

The import-batch table uses the unmodified `dots.svg` from the same Tabler Icons v3.35.0 source (`icons/outline/dots.svg`) under that MIT notice, bundled locally.

The import file menu and resizable grids also bundle the unmodified outline `info-circle.svg` and `grip-vertical.svg` from Tabler Icons v3.35.0 (`icons/outline/`), with the same retained MIT notice.

## FundsTrace ribbon and navigation icons

The additional compact ribbon icons in `static/ui-icons/` (`network`, `selection`, `selection-clear`, `swap`, `list`, `group`, `link`, `layers`, `chart`, `route`, `play`, `star`, `shape`, `photo`, `align-left`, `align-top`, `distribute-vertical`, `lock`, `focus`, `zoom-out`, `zoom-in`, `zoom-reset`, `eye`, `eye-off`, `eye-restore`, `legend`, `map`, `calendar`, `target`, and `font-text`) were drawn for FundsTrace on 2026-10-16. Their recorded MIT license is retained in `LICENSES/MIT.txt`; they use the same 24px outline grammar as the retained Tabler controls. No external icon service or runtime dependency is used.

The paired rail symbols in `static/ui-icons/rail-navigation.svg`, the update action in `static/ui-icons/rail-update.svg` and the local-model download entry in `static/ui-icons/rail-model.svg` were drawn for FundsTrace. The desktop backend bundles these SVG assets locally.

## Local review model weights (downloaded on the user's device, not distributed)

The desktop host downloads four GGUF model weight files (the three review models and the knowledge base's embedding model) from their upstream public repositories on the user's device: 由用户设备从上游下载，安装包不分发权重. Installers, releases and this repository do not contain or redistribute the weights; `desktop/model-manifest.json` lists only names, sizes, SHA-256 digests and source URLs. The license names below were checked in public repository metadata for the two first models on 2026-12-02 for the 9B reviewer on 2026-12-16 (both pinned revisions, the upstream `Qwen/Qwen3.5-9B` and its base `Qwen/Qwen3.5-9B-Base` all declare `apache-2.0`), and for the embedding model on 2026-12-16 (both pinned revisions declare `apache-2.0`).

| Weight file | Publisher repository | Pinned revision (ModelScope / hf-mirror and Hugging Face) | Declared license | Declared base model and its license |
| --- | --- | --- | --- | --- |
| `d1-2B-Q4_K_M.gguf` | `LiquidAI/d1-2B-GGUF` | `ace8031da47325da4d96fb02cfa46ce2cef1d6be` / `4a181094d1b6addfaa3a0956f78e7ab2aa406a0c` | `other`, license name `lfm1.0`, license file `LICENSE` (same on both mirrors) | `LiquidAI/d1-2B`: `other`, `lfm1.0`, file `LICENSE` |
| `vllm-d3-nano-Q8_0.gguf` | `ggml-org/vllm-d3-nano-GGUF` | `8a150f40468d8408be1664cb875e98560a7ed2f3` / `f2256dfaff5b8337e8bf67ca064aeef18ee14a79` | `apache-2.0` (no license file in this repository) | `vllm-sr/d3-nano`: `apache-2.0`, files `LICENSE`, `NOTICE` |
| `Qwen3.5-9B-Q4_K_M.gguf` | `unsloth/Qwen3.5-9B-GGUF` | `ae90f0d1c1be2b9250b0ef68265615f6fe3c777b` / `3885219b6810b007914f3a7950a8d1b469d598a5` | `apache-2.0` (no license file in this repository) | `Qwen/Qwen3.5-9B`: `apache-2.0`, file `LICENSE`; its base `Qwen/Qwen3.5-9B-Base`: `apache-2.0` |
| `Qwen3-Embedding-0.6B-Q8_0.gguf` | `Qwen/Qwen3-Embedding-0.6B-GGUF` | `a6804f0dece24ece939f52ffa3316fd650ca1839` / `370f27d7550e0def9b39c1f16d3fbaa13aa67728` | `apache-2.0` | `Qwen/Qwen3-Embedding-0.6B`: `apache-2.0` |

## Local model runtime (Windows installer: llama.cpp b12548 and the Visual C++ runtime)

The Windows installer carries, unmodified, the `llama-server` part of the official [llama.cpp b12548](https://github.com/ggml-org/llama.cpp/releases/tag/b12548) Windows Vulkan release (`llama-b12548-bin-win-vulkan-x64.zip`, source commit `f8caa5ea30b5775512906ae3b7ee53b21a7a6e1d`) in `resources/llama`; the server is renamed `funds-trace-llama-server.exe` with its bytes unchanged. The Vulkan backend is renamed from `ggml-vulkan.dll` to `funds-trace-vulkan.dll` with its bytes unchanged. It uses [Vulkan headers](https://github.com/KhronosGroup/Vulkan-Headers) (Copyright The Khronos Group Inc., Apache-2.0). The system loader and GPU driver are supplied by the device. The exact files and hashes are pinned in `desktop/llama-runtime.json`. llama.cpp and ggml are MIT-licensed, copyright the ggml authors, and include code under MIT from Mozilla Foundation (llamafile sgemm), Jeffrey Quesnelle and Bowen Peng (YaRN) and cmp-nct (ggllm.cpp tokenizer), plus a public-domain base64 helper. The binaries statically include cpp-httplib (MIT), BoringSSL 0.20261105.0 (Apache-2.0), nlohmann/json (MIT), the hash helpers rotate-bits (MIT), sha256 (public domain) and xxHash (BSD-2-Clause), sheredom/subprocess.h (Unlicense), miniaudio (public domain or MIT-0), stb_image (MIT or public domain) and llama.cpp's web interface (MIT; compiled in but switched off with `--no-webui`). The web interface's npm packages and vendored code (mostly MIT, also ISC, Apache-2.0, BSD, MPL-2.0 OR Apache-2.0 (DOMPurify), MPL-2.0 (the lightningcss build tool), the Unlicense, and the llama.cpp brand assets from https://github.com/ggml-org/llama-brand under CC BY-NC 4.0 with ggml-org's written permission to redistribute them in software distributions, plus MIT CSS and OFL-1.1 fonts) are listed with their license files in the last section of the NOTICE, generated by `scripts/llama_webui_notices.py` and recorded in `desktop/licenses/llama-webui-packages.json`. `libomp.dll` is the LLVM OpenMP runtime built from LLVM source (Apache-2.0 WITH LLVM-exception), its upstream license retained as `LICENSE-LLVM-OpenMP.txt`. The full license texts are in `resources/llama/NOTICE.txt` (source: `desktop/licenses/llama-runtime-NOTICE.txt`). Corresponding source is available at the linked release.

`msvcp140.dll`, `vcruntime140.dll` and `vcruntime140_1.dll` in the same folder are the Microsoft Visual C++ runtime, copyright Microsoft Corporation, redistributed unmodified as Distributable Code under the Microsoft Software License Terms for Visual Studio 2026 (the [Visual Studio 2026 distributable code list](https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution), last updated 2025-11-11, lets licensed Visual Studio users distribute any file of `VC\redist` unmodified with their program, except the `debug_nonredist` folders). As those terms require, FundsTrace adds its own primary functionality, and the NOTICE carries terms that protect these files for end users and redistributors (no modification or reverse engineering, notices and Microsoft's marks untouched, Windows only, no malicious use, no separate distribution, no copyleft relicensing, no warranty from Microsoft, pass the terms on, modified versions under their own Visual Studio license). Those terms let a holder of a Visual Studio 2026 license distribute these files and require that distributor to indemnify Microsoft against claims arising from the distribution or use of its program, except claims based solely on the unmodified files; official FundsTrace releases are made on that basis. Each build takes them from a Visual Studio 2026 installation; the version and hashes are recorded in that build's `llama-receipt.json`. They are not part of the llama.cpp release.

None of these files is licensed under the FundsTrace community license, and they are not subject to its source-publication or modified-version terms.

## Windows updater and release publisher

The desktop host includes `electron-updater` 6.8.9 (electron-builder contributors, MIT); its locked production dependencies and their license files are bundled by electron-builder. The cloud publication tool uses Alibaba Cloud's `ali-oss` 6.23.0 SDK (Alibaba Group, MIT) only in the release job; it is not included in installers. Exact versions, transitive dependencies and registry integrity hashes are retained in `desktop/package-lock.json` and `scripts/release-publisher/package-lock.json`.

## React and React DOM

The React pilot bundles React and React DOM. Their exact versions are fixed in `frontend/package-lock.json`. Both carry the following MIT notice:

MIT License

Copyright (c) Meta Platforms, Inc. and affiliates.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Python, Electron and build dependencies

Python runtime dependency versions and distribution hashes are recorded in `requirements-desktop.lock`. Native backend builds recursively retain installed runtime distribution metadata and their supplied license files. Bundled fonts retain their upstream notices. Electron distributions retain their upstream `LICENSE` and `LICENSES.chromium.html`. Build and test dependencies keep their own licenses; neither the FundsTrace community license nor its historical MIT notice replaces those licenses. No project authorization secret or business dataset is part of the distribution.

BIFF8 XLS reading uses [xlrd 2.0.2](https://github.com/python-excel/xlrd) and [olefile 0.47](https://github.com/decalage2/olefile). Their distribution license files retain the BSD-style terms and the earlier author/PIL notices included by their publishers. The native backend copies both distributions' metadata and license files. xlwt 1.3.0 generates synthetic development fixtures only and is not a runtime dependency.

RAR metadata uses [rarfile 4.5](https://github.com/markokr/rarfile/tree/v4.5), copyright 2005–2026 Marko Kreen, under ISC. Its original copyright and license remain in the Python distribution. RAR decoding runs the separate, unmodified [7-Zip 26.05](https://github.com/ip7z/7zip/releases/tag/26.05) executable, copyright Igor Pavlov and the other authors named in its notice. Official binaries and their SHA-256 manifests are retained in `resources/rar-decoder/`; `LICENSE.txt` preserves the upstream LGPL, BSD and unRAR restrictions and `LGPL-2.1.txt` retains the LGPL text. Corresponding upstream source is available at the linked release. The decoder remains a separate executable and is not relicensed under the FundsTrace community license. Binary redistribution must retain these notices and source/license access. The private RAR fixture creator is not a runtime component or distributed with FundsTrace.

## Rust module (app/_native)

The desktop backend carries one module compiled from `native/`, FundsTrace's own code. `native/Cargo.lock` fixes the version and checksum of every crate; `scripts/build_native.py` compiles it with the toolchain `native/rust-toolchain.toml` names. The binary contains, unmodified:

| Component | Licence used | Copyright |
| --- | --- | --- |
| [PyO3](https://github.com/PyO3/pyo3) 0.30.1 (`pyo3`, `pyo3-ffi`, and code written by `pyo3-macros` at build time) | MIT | 2017-present and 2023-present PyO3 Project and Contributors |
| [flate2](https://github.com/rust-lang/flate2-rs) 1.1.11 | MIT | 2014-2026 Alex Crichton |
| [zlib-rs](https://github.com/trifectatechfoundation/zlib-rs) 0.6.10 | Zlib | 2024 Trifecta Tech Foundation |
| [once_cell](https://github.com/matklad/once_cell) 1.21.4 | MIT | the once_cell authors |
| [libc](https://github.com/rust-lang/libc) 0.2.192 | MIT | The Rust Project Developers |
| [Rust standard library](https://github.com/rust-lang/rust/tree/1.97.0/library) 1.97.0 | MIT, its Unicode tables Unicode-3.0 | The Rust Project Developers; 2014 Alex Crichton (backtrace); 2019 The Crossbeam Project Developers; 1991-2024 Unicode, Inc. |
| Crates inside the standard library: hashbrown 0.17.1, cfg-if 1.0.4, rustc-demangle 0.1.27, libc 0.2.185; outside Windows also addr2line 0.25.1, gimli 0.32.3, object 0.37.3, miniz_oxide 0.8.9, adler2 2.0.1 and memchr 2.7.6 | MIT | 2016 Amanieu d'Antras; 2014 Alex Crichton; The Rust Project Developers; 2016-2018 The gimli Developers; 2015 The Rust Project Developers; 2015 The Gimli Developers; 2017 and 2020 Frommi, 2017-2024 oyvindln, 2010-2014 Rich Geldreich and Tenacious Software LLC; Jonas Schievink; 2015 Andrew Gallant |

The MIT terms are those reproduced above under React and React DOM, with these copyright lines in place of its own. The Zlib terms of zlib-rs:

```text
(C) 2024 Trifecta Tech Foundation

This software is provided 'as-is', without any express or implied
warranty. In no event will the authors be held liable for any damages
arising from the use of this software.

Permission is granted to anyone to use this software for any purpose,
including commercial applications, and to alter it and redistribute it
freely, subject to the following restrictions:

1. The origin of this software must not be misrepresented; you must not
   claim that you wrote the original software. If you use this software
   in a product, an acknowledgment in the product documentation would be
   appreciated but is not required.

2. Altered source versions must be plainly marked as such, and must not be
   misrepresented as being the original software.

3. This notice may not be removed or altered from any source distribution.
```

The Unicode-3.0 terms of the standard library's Unicode tables:

```text
UNICODE LICENSE V3

COPYRIGHT AND PERMISSION NOTICE

Copyright © 1991-2024 Unicode, Inc.

NOTICE TO USER: Carefully read the following legal agreement. BY
DOWNLOADING, INSTALLING, COPYING OR OTHERWISE USING DATA FILES, AND/OR
SOFTWARE, YOU UNEQUIVOCALLY ACCEPT, AND AGREE TO BE BOUND BY, ALL OF THE
TERMS AND CONDITIONS OF THIS AGREEMENT. IF YOU DO NOT AGREE, DO NOT
DOWNLOAD, INSTALL, COPY, DISTRIBUTE OR USE THE DATA FILES OR SOFTWARE.

Permission is hereby granted, free of charge, to any person obtaining a
copy of data files and any associated documentation (the "Data Files") or
software and any associated documentation (the "Software") to deal in the
Data Files or Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, and/or sell
copies of the Data Files or Software, and to permit persons to whom the
Data Files or Software are furnished to do so, provided that either (a)
this copyright and permission notice appear with all copies of the Data
Files or Software, or (b) this copyright and permission notice appear in
associated Documentation.

THE DATA FILES AND SOFTWARE ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY
KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT OF
THIRD PARTY RIGHTS.

IN NO EVENT SHALL THE COPYRIGHT HOLDER OR HOLDERS INCLUDED IN THIS NOTICE
BE LIABLE FOR ANY CLAIM, OR ANY SPECIAL INDIRECT OR CONSEQUENTIAL DAMAGES,
OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,
ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THE DATA
FILES OR SOFTWARE.

Except as contained in this notice, the name of a copyright holder shall
not be used in advertising or otherwise to promote the sale, use or other
dealings in these Data Files or Software without prior written
authorization of the copyright holder.
```

## Analytix Windows installer flow

`desktop/installer.nsh` adapts installation-root process scoping and installer lifecycle hooks from Analytix `build/standard-win-installer.nsh` at commit `c7d2a370855a8d371c61c32cc2422515b9404ef2` (https://github.com/Eysn0130/analytix). Copyright 2026 Guoqin He (GitHub: Eysn0130); Apache License 2.0, reproduced in `desktop/licenses/Apache-2.0.txt` and distributed as `resources/licenses/Analytix-Apache-2.0.txt`. FundsTrace modifications dated 2026-10-15 retain its per-user installation identity and default data retention, display the installed version, and request normal window closing rather than forcing process termination. FundsTrace does not use Analytix registry keys, update feeds or signing identity.

## FundsTrace application icon and historical typography

The current application icon is derived from the maintainer-approved raster image retained as `docs/brand/source/app-icon-approved.png`. Its transparent master and generated application, web and GitHub resources are documented in [docs/brand/README.md](docs/brand/README.md). The application icon does not depend on a font or external icon service.

The earlier FundsTrace wordmarks used Manrope and Noto Sans SC, both under SIL Open Font License 1.1. Those wordmark assets have been retired; their copyright notices and full licenses remain in [docs/brand/licenses/](docs/brand/licenses/). Font binaries are not included in this repository, and replacing the application icon does not change those upstream licenses.

## Minimap navigation icons

`static/ui-icons/minimap-map.svg`, `minimap-minus.svg` and `minimap-plus.svg` are the map, minus and plus icons from Tabler Icons 3.35.0 (MIT), retained locally with `static/ui-icons/LICENSE`. No external icon request is required.

## Filee radial donut menu

`static/graph-radial-menu.js` adapts the donut geometry, spring integrator, open/hover timing and hit-testing rules from [Filee](https://github.com/KnifeLemon/Filee), geometry baseline pinned at commit `301249e925ea01016926afce11823d0f69bad987` (release 2.4.0, 2026-11-10); Material You palette and DonutMenu surface rendering follow Filee main `9ca14cddec03a68928d3b4fcb35ed76c1c571f6f` (2026-11-10). Copyright (c) 2026 Myeonggu Kim (KnifeLemon) and Filee contributors; MIT. The complete Filee MIT notice is retained verbatim in `LICENSES/Filee-MIT.txt` and below; the source-file header preserves the attribution and points to these notices.

FundsTrace changes: the C#/Avalonia control was re-implemented in JavaScript/SVG; the trigger is the in-app G6 node/edge context menu instead of Filee's global Ctrl+drag gesture and Explorer shell entry; native windowing, OS drag/drop, format conversion, flip faces and progress rings were not ported; Material You styling is adapted from Filee's `MaterialYouPalette.cs` (tonal palette generated from an accent seed) and `DonutMenu.cs` (Surface slices, SubtleBorder, center, hover accent overlay, TextPrimary/OnAccent labels, slice corner radius and soft shadow), with the seed taken from FundsTrace's selected accent. The current adaptation uses a single-level action ring, corrected clockwise corner arcs, bounded in-window placement and lifecycle guards; label foregrounds are contrast-checked during the animated accent transition. The adapted portions continue to be offered under the Filee MIT notice; the rest of this repository remains under the FundsTrace Community Use and Source License 1.0. Filee icons, logos, screenshots and demo media were not copied.

```text
MIT License

Copyright (c) 2026 Myeonggu Kim (KnifeLemon) and Filee contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

The colored `import-file-type-txt.svg`, `import-file-type-tsv.svg`, `import-file-type-generic.svg`, `import-file-type-xls.svg`, `import-file-type-csv.svg`, `import-file-type-pdf.svg` and `import-file-zip.svg` use artwork generated with the built-in Image Gen tool on 2026-11-13 and converted to SVG paths with VTracer 1.0.0a4. They do not embed bitmap data and are not part of the Tabler collection. Generation and conversion records are retained in the external implementation evidence directory. No VTracer or image-generation dependency is shipped in FundsTrace.

## Embedded DeepSeek Harness settings runtime

The FundsTrace desktop settings runtime uses the upstream DeepSeek Harness 0.2.3-alpha.4 distribution. The target's original package files and third-party license files are retained in `resources/harness-runtime`. The matching Node 24.22.3 runtime (pinned in `desktop/harness/runtime/reviewed.json`) retains its license in `resources/harness-node/LICENSE`. The settings category icons `sun.svg`, `messages.svg` and `keyboard.svg` are Tabler Icons v3.35.0, covered by `static/ui-icons/LICENSE`. The browser shortcut adapter in `static/conversation-shortcuts.js` includes the upstream shortcut configuration notice. [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)

## Source-only Agent workbench preview

The preview adapters import DeepSeek Harness conversation, tool and menu components at commit `4b399c39a6d1479cd84ca591b4d7c88e24d38a96` (0.2.3-alpha.2). The command icons in `docs/prototypes/agent-workbench/dsh/command-icons.svg` and the DSH permission, send and stop glyphs in `assets/icons.svg` under the preview include upstream artwork. Its notice is retained in [the preview's MIT license](docs/prototypes/agent-workbench/dsh/LICENSE-harness.txt). The host adapter sources and locked build entry are included; the native preview bundles and their embedded third-party assets are generated locally. See [preview setup](docs/prototypes/agent-workbench/README.md).

The desktop installer, unlike the preview, ships one bundle built from these adapters: the Agent panel's command menu (`resources/harness-adapter/ui/dsh/command-menu.js` and `command-menu.css`). It is built at packaging time by `scripts/agent_preview/native-ui/build.cjs` from the menu sources in the npm packages `@deepseek-ai/dsh-client-ui-input-trigger` and `@deepseek-ai/dsh-client-ui-primitives` of the same DeepSeek Harness 0.2.3-alpha.4 release the desktop host runs (source commit `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`, MIT), taken from the verified packaged stage. It bundles React and ReactDOM 18.3.1 and Scheduler 0.23.2 (MIT) and any other packages it imports from the lockfile `scripts/agent_preview/native-ui/package-lock.json`; license comments present in those packages are kept inline in the bundle.

The preview sidebar, pin, unpin, filled pin, pencil, archive, trash, copy and ellipsis symbols use SVG paths from [OpenAI Apps SDK UI](https://github.com/openai/apps-sdk-ui), npm version 0.2.2. The desktop settings archive icon at `static/ui-icons/archive.svg` includes the same license in its SVG metadata. See the [bundled MIT license](docs/prototypes/agent-workbench/navigation/art/LICENSE-openai-icons.txt).

The `plugins`, `skills`, `new-chat`, `search`, `branch` and `refresh` symbols in `navigation/art/icons.svg` under the preview use [Tabler Icons v3.35.0](https://github.com/tabler/tabler-icons/tree/v3.35.0), covered by [the Tabler MIT notice](static/ui-icons/LICENSE).

The Agent workbench's terminal tab uses [node-pty](https://github.com/microsoft/node-pty) 1.2.0-beta.15 (MIT; Copyright (c) 2012-2015 Christopher Jeffrey, Copyright (c) 2016 Daniel Imms, Copyright (c) 2018 - present Microsoft Corporation) from the same upstream Harness runtime lock. Only the prebuilt files for the staged target are retained: `prebuilds/darwin-arm64/pty.node` and `spawn-helper` on macOS, `prebuilds/linux-x64/pty.node` on Linux, and `prebuilds/win32-x64/conpty.node`, `conpty_console_list.node`, `conpty/conpty.dll` and `conpty/OpenConsole.exe` on Windows; the last two are Microsoft's ConPTY components from [Windows Terminal](https://github.com/microsoft/terminal) (MIT) as shipped in the node-pty package. Their SHA-256 values are recorded in the staged manifest bound by `desktop/harness/runtime/reviewed.json`, and the package's `LICENSE` stays with it.

## Agent workbench runtime components (DeepSeek Harness 0.2.3-alpha.4 installation)

The Agent workbench ships the upstream DeepSeek Harness installation for its target, as upstream's desktop app does. Besides the packages above, it includes, unmodified:

- LibreOffice Kit (`@deepseek-ai/libreoffice-kit` and its platform build, 0.2.4) for document previews — Mozilla Public License 2.0; LibreOffice is © The Document Foundation and contributors. Source: https://www.libreoffice.org/about-us/source-code/ and the npm packages' own source references.
- sharp 0.35.5 (Apache-2.0, © Lovell Fuller and contributors) with its platform build and libvips 8.18 (`@img/sharp-libvips-*` 1.3.4; on Windows inside `@img/sharp-win32-x64`) — GNU Lesser General Public License 3.0 or later, © John Cupitt and contributors; loaded dynamically and unmodified, and replaceable by the user under the LGPL. libvips' bundled libraries are listed in the package's `versions.json`.
- sherpa-onnx 1.13.8 (Apache-2.0, © Xiaomi Corporation) and its platform build, for voice input. On Windows its library comes from upstream's own release of the same version without text to speech ([archive](https://github.com/k2-fsa/sherpa-onnx/releases/download/v1.13.8/sherpa-onnx-v1.13.8-win-x64-shared-MT-Release-no-tts.tar.bz2)), in place of the npm build, which links espeak-ng (GPL-3.0-or-later). The Windows build carries ONNX Runtime 1.28.2 (MIT, © Microsoft Corporation; its own [third-party notices](https://github.com/microsoft/onnxruntime/blob/v1.28.2/ThirdPartyNotices.txt)).
- Compiled into the sherpa-onnx library: OpenFst (© Google LLC), kaldifst 1.8.0, kaldi-decoder 0.3.0, kaldi-native-fbank 1.22.3 and simple-sentencepiece 0.7 (these five Apache-2.0), darts-clone 0.32 (BSD-2-Clause, © 2008-2014 Susumu Yata), KISS FFT (BSD-3-Clause, © Mark Borgerding), nlohmann/json 3.12.0 (MIT, © Niels Lohmann), Eigen 3.4.0 (MPL-2.0, unmodified, [source](https://gitlab.com/libeigen/eigen/-/archive/3.4.0/eigen-3.4.0.tar.gz)) and hclust-cpp (BSD-2-Clause, © 2011 Daniel Müllner, © 2018 Christoph Dalitz). Its Node binding compiles in node-addon-api (MIT, © 2017 Node.js API collaborators).
- pdf.js 6.3.289 (Apache-2.0, © Mozilla Foundation) for PDF previews, with its embedded character maps, decoders, QuickJS (MIT) and fonts. Among them the Liberation Sans 1.07.4 fonts are under the GNU General Public License v2 with font exceptions ([source](https://packages.debian.org/source/bookworm/fonts-liberation)). The licence texts of these parts and of the libraries in the previous item ship in `resources/licenses/agent-workbench-NOTICES.txt`.
- The npm packages bundled inside the workbench's client scripts (such as React, Lexical, Shiki, KaTeX, xterm.js, FortuneSheet, ExcelJS and SheetJS), under MIT, ISC, BSD, Apache-2.0 and CC0-1.0, and the 72 syntax grammars Shiki carries under their own authors' licences, among them the HCL grammar (MPL-2.0, © IBM Corp., [source](https://github.com/hashicorp/syntax/blob/2ec7cd10c9d6134e836bf85eb0f5aa010512bff4/syntaxes/hcl.tmGrammar.json)). DOMPurify and JSZip offer a choice and are used under Apache-2.0 and MIT. The full list with licence texts ships in `resources/licenses/agent-workbench-bundled-NOTICES.txt`.
- koffi 3.1.1 (MIT, © Niels Martignène) and its platform build.
- The upstream computer-use, terminal and inspector packages (MIT, DeepSeek Harness). The inspector carries the Chrome DevTools front end (BSD-3-Clause, © The Chromium Authors) with its own third-party parts, among them axe-core 4.11.4 (MPL-2.0, [source](https://github.com/dequelabs/axe-core/tree/v4.11.4)); their licence files ship beside them.

Each package keeps its own license files where it ships them; `desktop/harness/runtime/reviewed-packages.tsv` and the stage `manifest.json` list every package, version and declared licence.

The following packages of that installation declare their licence in package.json only (win32-x64 stage, the released Windows target; other targets ship the matching platform builds). The standard texts of these licences apply: MIT, Apache-2.0, ISC, BSD-2-Clause, BSD-3-Clause, MPL-2.0 and LGPL-3.0-or-later.

- @aws-sdk/credential-provider-http 3.972.90 — Apache-2.0
- @aws-sdk/credential-provider-login 3.972.95 — Apache-2.0
- @aws-sdk/nested-clients 3.998.6 — Apache-2.0
- @earendil-works/pi-ai 1.8.0 — MIT
- @earendil-works/pi-telemetry 1.8.0 — MIT
- @koromix/koffi-win32-x64 3.1.1 — MIT
- @xterm/addon-serialize 0.14.0 — MIT
- @xterm/headless 6.0.0 — MIT
- brotli 1.3.3 — MIT
- data-uri-to-buffer 4.0.1 — MIT
- dfa 1.2.0 — MIT
- fontkit 2.0.4 — MIT
- proxy-agent-negotiate 1.1.0 — MIT
- saxes 6.0.0 — ISC
- sherpa-onnx-node 1.13.8 — Apache-2.0
- sherpa-onnx-win-x64 1.13.8 — Apache-2.0

## 白板 (JSON Canvas boards)

The Agent workbench's board (`desktop/harness/client/canvas/client.js`, built from `src/index.jsx`) bundles React Flow (`@xyflow/react` 12.12.1, MIT, © webkid GmbH) and its dependencies `@xyflow/system`, `zustand`, `d3-drag`, `d3-selection`, `d3-zoom`, `d3-interpolate` and related d3 modules (ISC/BSD-3-Clause, © Mike Bostock), `classcat` (MIT) and `use-sync-external-store` (MIT, © Meta Platforms). The licence comments are kept at the end of the bundle. React itself comes from the upstream Harness runtime. The file format follows the JSON Canvas specification (jsoncanvas.org, MIT).

## 知识库 (knowledge base)

- `static/knowledge/marked.umd.js` is marked 18.4.2 (`package/lib/marked.umd.js` from `registry.npmjs.org/marked/-/marked-18.4.2.tgz`, SHA-256 `ea991c98719f156fce04f95081916679f274f1e5c54ae37f33df69daf162b70e`), unmodified; its licence (MIT, with the Markdown.pl BSD notice it carries) is `static/knowledge/MARKED-LICENSE`.
- The knowledge page (`static/knowledge/desk.js`, `reader.js` and their styles, built from `frontend/knowledge/`) bundles React, CodeMirror, BlockNote, Mantine, Phosphor Icons, d3-force, the Inter font and their dependencies; the build writes every bundled package's licence text to `static/knowledge/THIRD_PARTY_NOTICES.txt`, which ships beside it.
- Knowledge imports read Word files with [python-docx 1.2.0](https://github.com/python-openxml/python-docx) (MIT) and its dependency [lxml 6.2.1](https://lxml.de/) (BSD-3-Clause, with the libxml2 and libxslt notices it carries), and render PDF pages (ledger imports also read the text of PDF statements) with [pypdfium2 5.15.2](https://github.com/pypdfium2-team/pypdfium2) (Apache-2.0 or BSD-3-Clause; documentation CC-BY-4.0), which bundles a PDFium binary from [pdfium-binaries](https://github.com/bblanchon/pdfium-binaries). PDFium (BSD-3-Clause) and the libraries compiled into it (among them FreeType, HarfBuzz, ICU, Little CMS, libjpeg-turbo, OpenJPEG, libpng, libtiff, zlib, Abseil, AGG, fast_float, Highway, simdutf and dragonbox) keep their own licences; the full texts are in the pypdfium2 distribution's `licenses/LICENSES` and `licenses/BUILD_LICENSES`, which the native backend retains with the distribution metadata. Versions and hashes are in `requirements-desktop.lock`.
- The knowledge engine (`fundstrace-kb.exe`, WeKnora Lite at the commit locked in `scripts/knowledge/upstream.json`) ships in its own resource folder with the WeKnora licence and notices and each linked Go module's licence text under `licenses/`, and its `receipt.json`; see `scripts/knowledge/README.md`.

## 文件传输

桌面文件传输页使用随包编译的 Rust 模块。以下是其第三方组件及随包提供的完整许可原文。

### adler2-2.0.1

```text
Permission is hereby granted, free of charge, to any
person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the
Software without restriction, including without
limitation the rights to use, copy, modify, merge,
publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software
is furnished to do so, subject to the following
conditions:

The above copyright notice and this permission notice
shall be included in all copies or substantial portions
of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF
ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED
TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A
PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT
SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR
IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE.
```

### miniz_oxide-0.8.9

```text
MIT License

Copyright 2013-2014 RAD Game Tools and Valve Software
Copyright 2010-2014 Rich Geldreich and Tenacious Software LLC
Copyright (c) 2017 Frommi
Copyright (c) 2017-2024 oyvindln

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### qrcodegen-1.8.0

```text
Copyright (c) Project Nayuki. (MIT License)
https://www.nayuki.io/page/qr-code-generator-library

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:
- The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.
- The Software is provided "as is", without warranty of any kind, express or
implied, including but not limited to the warranties of merchantability,
fitness for a particular purpose and noninfringement. In no event shall the
authors or copyright holders be liable for any claim, damages or other
liability, whether in an action of contract, tort or otherwise, arising from,
out of or in connection with the Software or the use or other dealings in the
Software.
```

### Zstandard v1.5.7

The desktop transfer encoder statically links Zstandard into a WebAssembly worker. Upstream source and license are available at https://github.com/facebook/zstd/tree/v1.5.7 . The BSD license follows.

```
BSD License

For Zstandard software

Copyright (c) Meta Platforms, Inc. and affiliates. All rights reserved.

Redistribution and use in source and binary forms, with or without modification,
are permitted provided that the following conditions are met:

 * Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

 * Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

 * Neither the name Facebook, nor Meta, nor the names of its contributors may
   be used to endorse or promote products derived from this software without
   specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND
ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR
ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
(INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON
ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

```
