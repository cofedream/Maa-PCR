# 用本地计算器给公会战试刀排序

公会战页的「帮我配三刀」直接用本号角色检索作业，无需计算器或达标记录。想给本期待模拟的作业估算伤害，可在「仅看实测达标方案」中使用 PCRCalculator，再用本号免费模拟验证。击败 Boss、提交正式挑战和结账均走游戏界面的原有流程。

## 安装与启用

1. 从 [PCRCalculator v2.11.0 发布页](https://github.com/cc004/PCRCalculator/releases/tag/v2.11.0) 下载 Windows x64 完整包，解压到本地目录。保留其中的 `server` 和 `PCRGuildCalculator_Data` 两个目录。v2.11.0 可以固定国服 Boss 数据版本。另一个分支发布的 v3.0.0 使用日服或台服镜像。
2. 在公会战的排刀区域打开计算器设置，选取 `server/PCRCalculatorServer.exe`，检查版本并启用。Maa-PCR 会核对程序和配套资源的文件摘要。v2.11.0 的服务目录缺少数据库字段字典，适配器可从同一完整包的客户端资源读取原件。
3. 选用本期作业和本号角色资料，点击「仅看实测达标方案」。计算器要使用与角色资料版本一致的国服主库。界面若提示缺库，请在黎明界更新游戏数据库，再回公会战刷新资料。

计算器在本机启动，使用临时回环端口。首次运行需要下载相应版本的公开游戏数据和战斗素材，耗时会比再次运行长。相同养成和战斗输入可以复用已完成的估算。组件未安装、数据版本不同或某场超时时，界面会保留原因，该候选仍可走游戏内免费模拟。

## 数字如何解读

估算会核对国服期次、阶段、周目和 Boss，再读候选五人的等级、星级、技能、装备与已有账号强化。SET 按实际站位逐人换算。计算器只接收这场战斗需要的数值。游戏密码、登录令牌、Viewer ID、其他持有角色以及作业来源均不会发给计算器。

每场使用种子 666。输出是这一场的采样伤害，游戏界面的得分还要另乘当期倍率。旧角色资料可能缺装备槽强化、属性技能节点或大师强化，界面会说明采用的条件。重新刷新账号资料后，再次排刀会使用新的输入。

11 月第四阶段 D1 的实机免费模拟伤害为 238,593,414。同一 Boss、同队、同种子下，离线试算以已有养成和统一装备强化假设得到 13,703,874，队伍提前战败。只加上游公开样例的属性技能节点后，队伍打满 90 秒，伤害为 132,406,025。该样例只用于检查输入的影响。玩家实际节点仍应来自自己的资料。模拟画面、剩余次数、其他玩家的击杀和服务器结账仍需读游戏现场。

## 版本与源码

| 项目 | 本次采用的版本或来源 |
| --- | --- |
| 上游 Windows 包 | v2.11.0，SHA-256 为 `42bf8558909eb6e14b4ba5c4c1ff484a9e00c27ce1934b4d8ff1c947a6975e6b` |
| 上游源码 | [c7ffab0 对应的完整源码](https://github.com/cc004/PCRCalculator/tree/c7ffab0db7106ed55a008ed63a9acd60bd8c392a)、[HTTP 字段](https://github.com/cc004/PCRCalculator/blob/c7ffab0db7106ed55a008ed63a9acd60bd8c392a/PCRCalculatorServer/API.md)、[该版本许可证](https://github.com/cc004/PCRCalculator/blob/c7ffab0db7106ed55a008ed63a9acd60bd8c392a/LICENSE) |
| 计算所用数据 | 国服 Boss 版本与所选角色资料一致。v2.11.0 同时需要固定的日服角色素材和参考数据，版本分别为 `10067700` 和 `10066500` |
| Maa-PCR 适配 | [GUI 设置和调用](../gui/MFAAvalonia/MFAAvalonia/Pcr/PcrClanTrialCalculator.cs)、[估算结果与缓存](../src/pcr_maa/clan_calculator.py)、[国服 Boss 与装备槽](../src/pcr_maa/clan_calculator_master.py)、[战斗输入](../src/pcr_maa/clan_calculator_inputs.py)、[账号强化](../src/pcr_maa/clan_calculator_training.py)、[组件启动与关闭](../src/pcr_maa/clan_calculator_runtime.py) |

Maa-PCR 通过本地 HTTP 调用独立的上游程序。计算器与游戏素材由用户单独准备，分别遵循各自的许可。v2.11.0 的上游许可证限制商业使用，并约定修改及通过 API 对外提供服务时的源码提供方式。
