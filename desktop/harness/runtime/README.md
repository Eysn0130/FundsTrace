# Official Harness runtime for local acceptance

FundsTrace's opt-in desktop acceptance client and the isolated SDK handshake use the same JavaScript CLI and official Web assets from `@deepseek-ai/dsh@0.2.3-alpha.4`. Its upstream source revision is `da0d9842537f4ce472691d53ad9467eaa5a0b0a8`. The application installer and production provider selection have independent entry points.

## Rebuild

Use Python 3.11 and the official Node.js 24.22.3 distribution with bundled npm 11.19.1. The three target inputs are available in the [Node.js 24.22.3 release directory](https://nodejs.org/dist/v24.22.3/). Compare the archive with the [official SHA-256 list](https://nodejs.org/dist/v24.22.3/SHASUMS256.txt).

| Target | Node archive | Node path in the extracted directory |
| --- | --- | --- |
| `darwin-arm64` | `node-v24.22.3-darwin-arm64.tar.gz` | `bin/node` |
| `linux-x64-glibc` | `node-v24.22.3-linux-x64.tar.xz` | `bin/node` |
| `win32-x64` | `node-v24.22.3-win-x64.zip` | `node.exe` |

Run from this directory. Supply an absolute path to Node. On Windows use the equivalent `py -3.11 stage.py --node C:\path\to\node.exe --target win32-x64`.

```sh
python3 stage.py --node /absolute/path/to/node --target darwin-arm64
```

The script prints the verified temporary stage directory on stdout. Each invocation downloads its own tarballs with integrity checking into new temporary npm cache and installation directories. Only the reviewed stage survives. npm lifecycle scripts and bin links are disabled. OS and CPU come from the explicit target. The Linux target selects glibc. Target selection supports inspecting another platform's bytes. Running the software requires its matching OS, CPU and Node installation.

## Receipts and boundaries

The lock includes exact registry URLs and SHA-512 integrity values for the official dependency graph. Since 2026-12-10 the stage ships everything upstream installs for the target, as upstream's own desktop app does: LibreOffice Kit (document previews, MPL-2.0), sharp with libvips (images; Apache-2.0 and LGPL-3.0-or-later, libvips loaded dynamically and unmodified), the Agent terminal tools, sherpa-onnx (voice), koffi and the computer-use packages; optional bundles stay switched off until the user turns them on in the plugin manager. Only the Claude Agent SDK family stays out (its own redistribution terms). The filter checks the actual installed package identities and licences; packages that declare their licence only in package.json are marked `declarationOnly` in the manifest, and [THIRD_PARTY_NOTICES.md](../../../THIRD_PARTY_NOTICES.md) carries those texts. The darwin-arm64 stage grew from 446 MB to 719 MB.

[reviewed-packages.tsv](reviewed-packages.tsv) gives the installed and retained packages on each target, declared licenses and the cases with only package-level license evidence. The staged `manifest.json` adds location-specific tarball integrity, retained notice paths, file SHA-256 values, native file hashes and the packages that declare their licence only in package.json (`declarationOnly`). [reviewed.json](reviewed.json) binds that inventory to the target and lock. Every native file npm installs for the target ships, as in upstream's installation. Fonts, icons, built JS, original license and notice files stay attached to their npm publications. Some upstream archives omit standalone license texts. External distribution requires a separate review of notices, bundled assets, trademarks and redistribution terms.

On `win32-x64` the stage replaces two files of `sherpa-onnx-win-x64`, `sherpa-onnx-c-api.dll` and `sherpa-onnx-cxx-api.dll`, with upstream's own release of the same version without text to speech. The npm build links espeak-ng (GPL-3.0-or-later) for a feature the Harness never calls. The archive's SHA-256 is the one GitHub shows on the upstream release, its `onnxruntime.dll` must equal the npm one byte for byte, and no staged native file may name the speech engine. The manifest records the change as `replaced`. The macOS and Linux stages keep the npm files, so they are for development only and must not be distributed as they are. On a sherpa-onnx upgrade, replace the URL and digest together and check that the library still exports every function `sherpa-onnx.node` imports.

The caller passes its Node path to `await require('./verify.cjs').verifyNode(nodePath)` and launches the returned canonical executable. Its SHA-256 is pinned to the executable extracted from the checked official archive.

The Main process calls `await require('./verify.cjs').verifyStage(stagePath)` to compare the manifest and all staged files with its reviewed digest and reject extra files, links, special entries or missing files. The returned `cliPath` points to `node_modules/@deepseek-ai/dsh/lib/bin.js`. No executable is selected through PATH. Run the Web profile in a profile supplied by the parent application (the Agent workbench's composition is in `../policy/README.md`).

On macOS the SDK probe uses the same reviewed stage, a temporary home and workspace, an OS-enforced outbound network denial, a synthetic provider identity and a public JSON-RPC initialize/shutdown pair.

```sh
python3 smoke_sdk.py --node /absolute/path/to/node --stage /absolute/path/to/stage
```

The SDK probe sends no agent prompt. The research 2+1 host retains its separate source-tree loader, profile, Node, installed lock and pi-ai integrity checks. Its trial evidence remains bound to the revisions listed in `app/services/official_review_host.py`.
