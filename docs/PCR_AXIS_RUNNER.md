# 打轴器

## 当前范围

“打轴器”是第四个独立配置，内部标识为 `pcr-axis-v1`，与“日常&扫荡”“黎明界 bot”“公会战”共用原 Start、Stop、Owner 和 Maa，但执行路径完全独立。

本期只开放配置：选择五名角色、编辑时间轴、核对并保存、重新载入。**执行适配尚未开放**：需要新增战斗内 UB 点按识别与实机校准。点开始任务时，程序会在创建任何控制器、会话或 Agent 之前停止，并在运行栏显示 `[axis_runner_execution_unavailable]`，不会操作游戏。

## 界面与保存

1. 切换到“打轴器”，核对上方设备与渠道设置。
2. 在“五人队伍”的搜索框点角色加入队伍，再点已选角色（或卡片上的 ×）移除。队伍按每个角色的**普攻距离**自动站位：距离越小越靠前，①号位在最右侧、⑤号位在最左侧（界面不显示距离数值，只用于排序）。搜索框上方有“全部／火／水／风／光／暗”属性筛选，属性来自 `assets/guide/account-progress-*.json` 的 `unit_attributes`。普攻距离和可编队名单来自本地游戏数据库 `data/labyrinth/master-cn`（与黎明界共用同一份下载）：距离取 `unit_data.search_area_width`，可编队角色取 `chara_identity`。没有本地游戏数据库时无法自动站位，界面会提示先在黎明界完成一次游戏数据库更新；有数据库时会隐藏其中无法编队的角色（本服尚未实装、NPC 或敌方单位），旧配置里的这类角色仍会显示并排在最后。角色目录来自安装内 `assets/labyrinth/character-pack/characters.landosolroster.json`，头像来自同目录 `icons.json`，目录中的四位角色编号按 `编号 * 100 + 1` 映射为游戏单位编号（例如日和 `1001` → `100101`）。
3. 每张卡手动设置战斗星级（1～6）与开场 SET（勾选=开），并设置本次战斗倍速（1/2/4）和开场 AUTO。星级不读取账号资料；执行适配开放后再核对游戏内星级并在不一致时调整。
4. 在“轴顺序编辑器”添加步骤：剩余秒数（0～89，严格递减）、角色（按号位点选头像）、动作 UB。点每步的“SET”会在该步骤下方展开按号位选择开、关或不变，不变表示该秒不切换。行按剩余秒数从大到小执行；“按剩余秒数整理”用于把手工改乱的行重新排序。
5. 点击“核对并保存轴”，配置写入 `config/axis-runner.json`。修改任何内容都会使确认失效，需要重新核对保存。“暂存草稿”只保存编辑状态，不产生可执行确认。

## 保存格式

```json
{
  "version": 1,
  "units": [100101, 100201, 100301, 100401, 100501],
  "stars": [5, 5, 5, 5, 5],
  "battle_speed": 2,
  "auto": true,
  "set_by_unit": { "100101": false, "100201": false, "100301": false, "100401": false, "100501": false },
  "axis": [
    { "remaining_seconds": 80, "unit_id": 100101, "action": "ub", "auto": null, "set_by_unit": {} }
  ],
  "confirmed_for": "64 位小写十六进制摘要"
}
```

- `units`：恰好五人，编号不重复且属于原角色目录；顺序为号位 1→5（普攻距离从小到大）。
- `stars`：恰好五项，1～6。
- `battle_speed`：1、2 或 4。
- `set_by_unit`：必须与五人编号一一对应。
- `axis`：最多 90 步；`remaining_seconds` 从 90 起严格递减；`action` 目前只接受 `ub`；每步 `auto` 为 `null`／布尔，`set_by_unit` 只能对应本队角色。
- `confirmed_for`：不含 `confirmed_for` 的规范化 JSON 的 SHA-256；开始前会重新计算核对。

读取时拒绝未知字段、重复字段、越界数值和非法摘要。保存先核对原文件摘要，再原子替换并读回核对；其他窗口并发修改不会被覆盖。

## 执行边界与后续接入

`PcrAxisRunner.RequireStartAllowed` 在配置合法且已确认时仍固定抛出 `[axis_runner_execution_unavailable]`，不会创建控制器或 Agent。后续接入至少需要：

- 战斗 HUD 与 UB 可用状态的识别校准，按内容版本登记索引；
- 五名角色头像与位置校准，以及按轴点按的时序证据（读取间隔、整组操作耗时）；
- 与现有模拟战入场、编队、开场暂停和结果读回流程的衔接，以及秒数未知、断线、停止后的不补点策略；
- 正常 GUI 实机验收。离线回放和界面整理不能证明执行可用。

`PcrAxisRunner.CreateRequest` 已预留执行请求格式：`kind=axis_runner`、`adapter=axis_runner_v1`、`execution_available=false`、`blocked_reason=[axis_runner_execution_unavailable]`。未完成校准前不得把 `execution_available` 改为 `true`。

## 检查

- GUI 配置回归：`python -X utf8 -B scripts/verify.py gui`，其中 `PcrProfileSwitch.Tests --axis-only` 覆盖角色目录映射、文档校验、摘要、保存/读回、执行请求格式和失败关闭；页面检查还覆盖五人与轴编辑后的捕获、核对保存、草稿清空确认和保存后的失败关闭；四配置注册检查覆盖 `pcr-axis-v1` 的创建、命名与设置复制。
