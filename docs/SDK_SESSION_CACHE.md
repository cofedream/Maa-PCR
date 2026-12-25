# 登录令牌复用

## 使用方式

B 服首次登录成功并核对玩家 ID 后，程序自动保存加密的 `uid + access_key`。下次运行黎明界或公会战账号资料同步时优先复用，重开程序也有效。游戏运行在模拟器内，登录程序和加密存储运行在 Windows 上。

缓存位于安装目录的 `data/auth`，用当前 Windows 用户的 DPAPI 加密；不会保存密码、游戏 SID、请求流水或验证码证明。缓存绑定服务器、玩家 ID 和登录凭据。修改凭据、切换服务器或删除账号时清理旧缓存，凭据不匹配时不复用。缓存不进入诊断导出和发行包，更新时保留用户数据。

## 失效与验证

只有游戏 SDK 登录接口明确拒绝令牌，程序才清掉缓存并重新密码登录一次。网络故障、维护和玩家 ID 不符不会触发这次回退。缓存无法解密时按首次登录处理；加密不可用时仍可登录，但不保存明文。

服务器可随时撤销令牌或要求额外风控验证，届时仍需人工完成验证码。程序不后台保活、不定时登录，也不重发战斗、领取或消费请求。只有国服 Bilibili 支持账号密码登录（以及上述 DPAPI 缓存）；渠道服不再使用 UID/access_key 或账号密码模式，只允许从模拟器读取令牌。

## 从模拟器读取登录令牌（设备令牌模式）

B 服协议模式可选“账号密码登录”或“从模拟器读取令牌（需 root）”；所有其他渠道服只允许从模拟器读取令牌。B 服读取方式：客户端把 SDK 登录结果（`uid` + 明文 `access_key` + 有效期）保存在模拟器 `/data/data/<包名>/databases/users.db` 的 `users` 表里，程序在每次任务开始时用 root ADB 只读复制到临时文件，只取 `uid`、`access_key`、`expires`（多账号时额外用 `login_time` 选最近一次登录），读完即删。已适配的应用宝渠道服（`cn-tencent`，微信或 QQ 登录）读取方式：只读读取模拟器的微信或 QQ 登录态（`.qq.com` 的 `access_token` Cookie、`WXUser`/`QQUser` 的 `open_id`/到期时间/`is_active` 与设备数据）并在内存中调用 UO `bind.session` 换取渠道 `uid`/`session_id`；不读 B 站网页 Cookie，不落盘会话。已适配的 OPPO 渠道服（`cn-oppo`，GCSDK 登录）读取方式：只读拉取游戏 `app_plugins/.Og.meta.crypt`（AES-CBC 加密的 Java HashMap，解出 `ticket`、`recentAltId`、`username`）、`shared_prefs/device_data.xml` 与 `shared_prefs/com.nearme.gamecenter.open.xml` 的 `SP_KEY_ANTI_AGE`，在内存中调用 UO `bind.session` 换取渠道 `uid`/`session_id`；不读 SQLCipher 用户中心库、B 站网页 Cookie 或手机号/头像，不落盘会话。设备令牌模式都不发送 `credentials`、不需要验证码，也不读写本节用于令牌复用的缓存；B 服在账号密码与设备令牌之间切换时不会清空原有账密，设备令牌模式只隐藏并不使用已保存的账号密码，切回账密后原凭据仍可使用。历史版本保存在本机的渠道账密在迁移到设备令牌模式时同样加密保留，不会因加载或保存而丢失；只有显式切换服务器时仍按原有规则清空旧服务器凭据并要求重填玩家 ID；当前账号存在已填写的玩家 ID、账号或密码时，GUI 会先弹出确认提示，取消则保留原数据。读取器要求模拟器已开启 root（实测走 `adb root`）且游戏至少在该模拟器上登录过一次；令牌过期、换票失败或被服务器拒绝时停止并提示玩家在游戏里重新登录，不静默回退密码。设备令牌读取器目前仅适配 B 服、应用宝（微信或 QQ 登录）与 OPPO（GCSDK ticket）；小米、华为、vivo、九游、4399、MuMu 的读取器尚未适配，在 GUI 渠道下拉中直接禁用并附带提示，不进入登录流程（后端仍会以 `device_token_channel_unsupported` 拒绝未适配渠道的设备请求）。仅 B 服支持账号密码，账号资料读取功能（`PcrGuideSyncOwner`）也仍只支持 B 服账号密码模式。完整实测证据、安全评估、失败原因码与验收计划见[国服 B 服设备令牌](DEVICE_TOKEN.md)、[渠道服设备令牌总览](DEVICE_TOKEN_CHANNELS.md)、[应用宝渠道服设备令牌](DEVICE_TOKEN_TENCENT.md)及 [OPPO 渠道服设备令牌](DEVICE_TOKEN_OPPO.md)。

## 实现参考

复用流程参考上游固定提交 `b809b196988b019571caf5679ccf8d7ebb7f072d` 的 [BilibiliNativeLoginCoordinator](https://github.com/wbero/limingjie-assistant/blob/b809b196988b019571caf5679ccf8d7ebb7f072d/android/app/src/main/java/com/landosol/toolbox/protocol/bilibili/BilibiliNativeLoginCoordinator.kt) 和 [SdkSessionStores](https://github.com/wbero/limingjie-assistant/blob/b809b196988b019571caf5679ccf8d7ebb7f072d/android/app/src/main/java/com/landosol/toolbox/security/SdkSessionStores.kt)。本项目共用 Python 登录客户端，存储采用 Windows DPAPI，无需在模拟器内安装辅助应用。
