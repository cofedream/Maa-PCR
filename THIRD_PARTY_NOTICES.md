# Third-Party Notices for Maa-PCR

The original project source license does not replace licenses of the modified
GUI, dependencies, fonts, models, or bundled runtimes. Retain all original
license and copyright files when conveying this package. Provide the matching
same-tag source ZIP alongside the runtime ZIP. R39 (v0.1.0) and later
releases have been published; historical r24/r25/r26 records below retain
their original scope, not a new blanket licensing or distribution verdict.

Current builds use MaaFramework 5.16.1 for the Python runtime and the GUI
native libraries. The original MaaFramework, MaaUtils, and XDeviceBridge
sources and notices accompany the package. See
`third_party/materials/MaaFramework-5.16.1.json` for the fixed sources,
wheel hash, and original MaaDeps v3.0.2 notices and DLL matches. The table
below describes the historical R39 candidate.

The clan battle calibration samples come from the Chinese game client.
Maintainers masked identifying details outside the areas needed for
recognition. Rights to the underlying game artwork remain with the
respective rights holders. The project source license excludes that artwork.

The optional PCRCalculator v2.11.0 runs locally for clan trials and Labyrinth
battle estimates. The PCR Labyrinth Decision System adapter is retained for
historical offline replays only. Their original license texts, pinned upstream sources
and file checksums are in [licenses/local-services](licenses/local-services/SOURCES.json).
PCRCalculator uses the MZQ Noncommercial and Source-Sharing License. The
Labyrinth Decision System uses the GNU Affero General Public License v3.
Maa-PCR supplies the corresponding local adapter code in its matching source
package. The upstream programs and their data retain their own terms.

The Labyrinth team selector uses the CPU build of ONNX Runtime 1.32.0. See
`runtime/python/Lib/site-packages/onnxruntime/` for LICENSE, Privacy.md and
ThirdPartyNotices.txt. The same site-packages directory contains the licenses
for protobuf 6.33.6 and packaging 26.3 under their respective .dist-info
directories. FlatBuffers 25.12.19 (Copyright 2014 Google Inc.) uses the Apache
License 2.0, reproduced in `packaging-26.3.dist-info/licenses/LICENSE.APACHE`.
## LimingjieDesktop · 黎明界决策参考

Maa-PCR adapted its event forecasting and reward selection to the CN game data and local shop rules.
The design references [Flysky701/LimingjieDesktop at 6271e88](https://github.com/Flysky701/LimingjieDesktop/blob/6271e88f03948c622f64126cbc16b37b24d50bc3),
by wbero and contributors, including the event and character planners and their route evaluations.
The upstream project is distributed under [CC BY-NC-SA 4.0](https://github.com/Flysky701/LimingjieDesktop/blob/6271e88f03948c622f64126cbc16b37b24d50bc3/LICENSE).
See the [implementation notes](docs/LABYRINTH_INTEGRATION.md) for the source files,
changes in assumptions, account checks and limitations. The group test does not include
the upstream application or its Kotlin source.

## LimingjieNN · 黎明界战斗模型

经作者许可，Maa-PCR 随包提供 [Flysky701/LimingjieNN](https://github.com/Flysky701/LimingjieNN) 的
[R3 原版模型](https://github.com/Flysky701/LimingjieNN/tree/2fd05e149e3619721eaf29cc2920f5f55e08cb13/models/r3_v3_a128_b128_dist4_s45)。
模型署名为 Flysky701，项目名为 LimingjieNN。上游发布的[许可说明](https://github.com/Flysky701/LimingjieNN/blob/6dc79e8043b5d3eac857e83de5ff49140e3ee128/LICENSE)标注为 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)，另见[引用信息](https://github.com/Flysky701/LimingjieNN/blob/6dc79e8043b5d3eac857e83de5ff49140e3ee128/CITATION.cff)。

随包提供的五个模型文件均未修改。Maa-PCR 使用本机国服数据库在内存中生成当前角色特征。玩家点击「检查模型更新」后，程序从同一作者仓库检查并获取兼容版本，结果中显示对应的提交号。

Maa-PCR includes five unmodified files from the release linked above with
the author's permission. The bundle in `assets/labyrinth/model/r3_v3_a128_b128_dist4_s45/`
contains `tower_a.onnx`, `tower_b.onnx`, `manifest.json`, `feature_pack.json`
and `golden_io.json`. The model retains its own rights and is not relicensed
under Maa-PCR's license.

## Other components

| Component | Version and retained material |
| --- | --- |
| Modified MFAAvalonia and local GUI projects | GUI component 2.16.6; player release v0.1.0 / R39 is separate (current release: v0.2.18 / R106). GPL-3.0 GUI source and original notices accompany matching source. |
| Original GUI assets | The missing-image placeholder and synthetic chime retain the project MIT declaration; the original folder geometry is covered by its containing GUI's GPL-3.0 license. These three assets are recorded in `docs/licenses/gui/OriginalAssets-PROVENANCE.json`. |
| User-provided replacement logo | The current `logo.ico` is converted from the user's supplied image; input and output hashes are recorded in `docs/licenses/gui/UserProvidedLogo-PROVENANCE.json`. Original authorship and license are unestablished; the supplied image and converted icon are not declared original project artwork or MIT-licensed. |
| MaaFramework | Actual native/Python 5.13.0, fixed source commit `2bcfa85c66a2eac6ca3e5937f175495275ee0643`; LGPL original license and main/MaaUtils sources provided. |
| C# Maa bindings | 5.10.0, source commit `27c69a5b8ff41b6002ead71f403a16f442a7168e`; original LGPL license and source provided. Declared historical NuGet runtime versions are distinct from the actual native 5.13.0 overlay. |
| MaaAgentBinary | GUI 1.2.0 and Python 1.0.1 payloads map to `bd83c0fdd8c33040a7845f2bf6801e532842ee39`; original AGPL project text and pinned repository provided. Each nested component retains its own terms. |
| MaaTouch, minitouch, minicap | Fixed source/archive identities and original Apache-related notices in `third_party/materials/delivery-notices/`; source archives and necessary vendor source supplied. Exact deep historical build association for 18 minicap files is not asserted. |
| NETCore.Encrypt and SharpDX | NETCore.Encrypt 2.1.1, SharpDX/DXGI/Direct3D12 4.2.0: original pinned MIT copyright/license texts in `third_party/materials/delivery-notices/licenses/`. |
| Native dependencies | Original notices extracted from the fixed official MaaDeps v2.12.6 developer attachment, with five exact shipped DLL matches. Do not apply the project license to vendor code or to MaaDeps build tooling. See `MATERIALS.json`. |
| CPython and Python packages | R38 inherited Python 3.11.16; R39 clean-build runtime is fixed in the build dependency lock and actual `package-manifest.json`. Runtime license and distribution metadata must accompany the chosen payload; the versions are not interchangeable. |
| Microsoft .NET runtime | 10.0.1; original `runtime/dotnet/LICENSE.txt` and `ThirdPartyNotices.txt` retained. Microsoft library terms apply separately; the aggregate is not wholly MIT/GPL. |
| Microsoft Visual C++ runtime | Original x64 app-local redistributable files retained; fixed file mappings and applicable Microsoft Redist references in `licenses/project/COMPONENTS.json`. |
| Microsoft.Web.WebView2 | 1.0.4314.35; original BSD-style license and NOTICE text retained under `docs/licenses/nuget/Microsoft.Web.WebView2/`. The Evergreen WebView2 runtime is a separately installed Microsoft component and is not bundled; when it is unavailable MAA falls back to the default browser for the human verification page. |
| Other GUI libraries | Version declarations, original licenses and historical package origins retained with matching source. Actual rebuilt native/runtime bytes are recorded by the R39 package manifest, not assumed unchanged from older releases. |
| SukiUI and fonts | Original SukiUI MIT, Roboto Apache and Noto Sans SC OFL texts remain under `licenses/project/gui/`. Font bytes are unchanged. |
| OCR models | Pinned MaaCommonAssets model identity, MIT repository text and PaddleOCR Apache material retained under `licenses/project/`; actual model bytes unchanged. Historical conversion reproducibility limitations remain documented. |

`third_party/materials/MATERIALS.json` lists 106 added original notice files,
fixed sources and exact binary-origin checks. The source delivery guide explains
external emulator SDK retrieval; proprietary SDK headers and original SDK DLLs
are not included or relicensed.

Historical audits in `licenses/project/COMPONENTS.json` describe earlier local
candidates; their pending-review wording is not the r24 release verdict. New
source/artwork changes, actual tests and r24 checks are separately recorded.
They are not a claim that historical build outputs reproduce bit for bit.

The earlier daily-template removal does not describe all labyrinth assets.
R39 retains the labyrinth integration, including its upstream CC BY-NC-SA code,
GPL-derived catalog and game-image provenance in `docs/LABYRINTH_SOURCES.json`,
`licenses/labyrinth/`, `assets/labyrinth/boss-pack/PROVENANCE.json` and
`assets/labyrinth/relic-pack/PROVENANCE.json` (Boss and relic icons: game
imagery rights retained; no distribution permission inferred). The character
catalog and portrait pack are no longer distributed with the release: the
client builds `assets/character-pack` at runtime from the official CN master and
`unit_icon_unit_*` bundles through the pinned `pcr-data` dependency (AGPL-3.0,
installed into the runtime site-packages with its LICENSE and NOTICE); the small curated
`src/pcr_maa/character/overrides.json` keeps aliases and element attributes
from the previously reviewed LandosolRoster-derived catalog. The derived
overrides retain GPL-3.0; see `licenses/labyrinth/GPL-3.0.txt`.
Original component terms and unresolved provenance statements are retained;
the root MIT license applies only to original project source, not this entire
aggregate. No maintainer settings, private game frames, journals, sessions or
logs are included. See `docs/SOURCE_AND_LICENSES.md` for component boundaries.


本次 r25 的有效源码与编译产物对应记录见 docs/licenses/RELEASE_COMPONENTS-r25.json。r24及更早材料保留为历史来源，第三方原许可保持。


r26有效组件与对应源码记录见 docs/licenses/RELEASE_COMPONENTS-r26.json。原依赖、资源、许可证沿用r25；旧记录保留历史范围。
