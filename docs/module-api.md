# 红果服务 API

API v1，Windows x64。服务独立提供账号、搜索、官方收藏、观看进度、封面与媒体资源；不依赖宿主GUI。通用清单及JSON Lines约定见[宿主模块契约](https://github.com/LazyBuddyDev/LazyBuddy/blob/main/docs/module-api.md)，构建入口见[README](../README.md)。

stdin每行一个UTF-8请求，如`{"version":1,"id":"h1","method":"health","args":{}}`。回复保留`version/id`，使用`ok:true,data`或`ok:false,error:{code}`。关闭stdin时停止派发新的云端写入，已开始的写入及确认共用5秒收尾预算，未确认进度保留在本地。

## 业务方法

| 方法 | 参数 | data |
| --- | --- | --- |
| `health` | 无 | `service: "hongguo"`、`api_version: 1`及能力声明 |
| `search` | `query`、`page` | `items`、`page`、`has_more` |
| `account.restore/status/login/cancel/logout` | 无 | `state`、`name`、`qr_png`、错误与事务字段 |
| `favorites.read` | 无 | pending事务，之后返回官方确认的`favorites` |
| `favorites.set` | 十进制字符串`series`、布尔`favorite` | pending事务，之后返回收藏快照或`favorites_error` |
| `progress.read` | 无 | 账号隔离的`history`与同步状态 |
| `progress.sync` | 可选 `automatic`、`handoff`、`session`、`series` | pending事务，之后返回`history`、`sync_state`、`sync_error` |
| `progress.choose_local` | `token` | pending事务，之后返回`progress_choice_result` |
| `cover.read` | 已知字符串`series` | `series`、`width`、`height`、Base64 `rgba` |
| `work.begin` | `method`、`args`，支持搜索、封面、账号恢复及取消扫码 | 整数`job` |
| `work.status` | 整数`job` | `pending: true`或一次性`reply`，后者包含原业务回复 |
| `work.cancel` | 无 | 取消当前连接的所有后台任务 |
| `lifecycle.suspend` | 无 | 完成媒体/账号收尾，返回`suspended` |

列表项包含字符串`id`、`title`、总`episodes`、`has_cover`。封面最多240×360 RGBA，客户端校验尺寸、Base64上限和字节数；服务只接受已知剧集ID，不接受任意图片URL。

后台任务最多8个，搜索同时最多1个，任务60秒过期。页面代数变化时客户端取消并丢弃旧任务结果。升级前的服务会对`work.begin`返回`unknown_method`，客户端可调用原有同步方法。

## 登录与事务

`qr_png`是Base64 PNG，不在二维码阶段时为空。状态包括`idle`、`preparing`、`pending`、`scanned`、`verifying`、`signed_in`、`failed`、`cancelled`。桌面宿主在所属二维码弹层展示首次扫码。只有身份验证和安全保存均完成才显示已登录；cancel停止本次扫码，logout才删除本应用保存的身份。设备档案、收藏和观看历史按账号隔离。账号切换时清空旧展示，按请求代数丢弃旧结果。原始账号标识、设备档案、Cookie、Token、签名地址和密钥不公开。

耗时收藏读写及进度同步返回`operation: "pending"`与`operation_method`，客户端通过`account.status`接收完成结果。期间`progress.read`仍可读取本地状态，其余账号操作可能返回`account_busy`。媒体暂停等低延迟控制仍应可用。已提交事务离开后只完成必要核对，返回后按需只读确认。

扫码只在可见二维码视图轮询，离开停止；非当前页面不能续期账号、同步收藏或预加载。服务关闭按前述收尾预算处理已提交事务。凭据仅使用Windows安全存储；独立验证使用独立数据目录和`LAZYBUDDY_CREDENTIAL_SCOPE`，规则见[浏览器播放](browser-playback.md)。

## 官方收藏

收藏以官方账号为准。读取响应结构异常、声明还有分页或数量不全时保留同账号上次确认的完整列表并报错。添加仍校验官方读回。0.2.31 起，取消收藏发送一次移除通知，直接校验写入响应，成功后从当前缓存移除该剧，无需写入前后读取收藏列表。`account.status` 只返回本机事务状态。客户端可逐项乐观移除，失败后恢复原位置。同一项待处理期间不重复提交，失败后由用户决定是否重试。其他写入权限不能代替收藏权限。

## 观看进度

历史按账号原子保存，以字符串剧 ID 为索引，包含`episode`、秒数`time`与Unix秒`updated`。恢复账号读取本地快照，可见客户端按需显式同步云端。开始播放直接使用已有快照。云端合并按更新时间，包括较新的回退，不按最大集号或位置。播放/加载期间主动云同步可能返回`player_busy`。

云端断点需包含有效集数和显式的播放位置 `current_play_time`（毫秒），更新时间使用独立字段 `last_watch_time`。明确返回的零表示从片头开始。缺少播放位置的响应视为无效，保留本机快照。

0.2.27 起，账户回复以 `progress_handoff: true` 声明自动同步参数。普通 `automatic: true` 请求复用 5 分钟内成功的读取。离开内容页至少 30 秒后，客户端可加 `handoff: true` 刷新，失败后的 5 分钟退避仍有效。附带 `session` 时只允许对应的已暂停 Web 媒体会话，合并云端记录但不上传。无参数请求可立即显式重试。

0.2.29 起，`progress_choice: true` 表示跨设备刷新可附带当前播放的 `series`，该次同步只读。有较新的不同云端断点和可上传的本机记录时，回复提供 `progress_offer`，包含剧 ID、两端公开断点和一次性凭据。凭据有效期 120 秒，受当前账号与生命周期约束。确认使用本机后，服务仅在重读的云端断点仍匹配时写回，并按现有规则回读确认。返回值为 `synced`、`changed`、`expired`、`unavailable` 或 `failed`。失败的显式覆盖不会自动重放。

检查点只使用真实帧位置和已验证的分集标识。播放中保存本地，暂停、隐藏或离开时使用已提交的最终检查点收尾，无变化时不重复提交。旧上传不能把较新的断点标为已同步，云端读取失败或不完整时保留本地文件。回读必须匹配分集资源ID、集号、位置及服务端精度下的时间戳才确认上传。历史最大1 MiB，超限时优先移除最早的已确认或旧版记录，保留待上传项。测试使用独立凭据空间及合成响应。真实验证分别确认账号、媒体目录、单集权限、收藏及进度同步。

## 媒体

Web消费者使用[浏览器播放资源API](browser-playback.md)：`playback.open/status/prefetch/report_error/suspend/resume/checkpoint/close`。健康能力`browser_resources`和`credential_scopes`表明对应协议可用，不等于某部剧有权播放或已经成功解码。

独立服务仍保留可选`media.*`原生解码能力，见[可选原生媒体运行时](media-runtime.md)；当前Web宿主不使用，默认包不依赖该运行时。不要混合两条呈现路径的验收结果。

## 封面缓存

0.2.8起，cover.read在确认该剧已有受控来源后复用`LAZYBUDDY_DATA_DIR/cache/covers`中的解码图片。文件名为完整来源字符串的SHA256，不保存URL/签名参数，文件只含宽高及有界RGBA；最多64张、7天有效，来源变化产生新键，损坏或过期重新获取。写入原子替换、短锁保护轮转，缓存故障不阻断已成功获得的封面。前端另有按当前账号展示生命周期隔离的64张内存缓存，退出/重新登录清空，不在隐藏时续取。

## 结构化失败诊断

0.2.26保留播放辅助程序返回的白名单网络诊断和退出码。本地签名请求失败标记`upstream_stage=signer`，`source_host`指向签名服务，HTTP失败保留状态，网络失败保留类型；不再将签名失败的目标误报为取源API。此类诊断不携带签名令牌、请求地址、正文或原始异常文本。

0.2.11起服务只返回诊断而不记录日志。同步失败可带`error.diagnostic`；异步取源失败在`playback.status`的`data.diagnostic`保留同一诊断。仅包含白名单上下文/HTTP元数据/有界栈位置，不携带原始异常文本、请求地址或秘密。调用方自行决定日志路径、格式及生命周期，服务没有宿主日志目录配置。

## 异常调用链

进度同步的读取、合并、上传、读回确认及同步锁失败保留原始异常的脱敏堆栈和阶段，不记录异常消息或局部变量。账户快照的`sync_diagnostic`在API账户回复中投影为`diagnostic`，媒体状态的`progress_diagnostic`与`progress_error`关联；显式同步重试、账号变化或退出时一并清除旧诊断。宿主不得用普通媒体诊断替代进度错误的异常堆栈。

0.2.28 的账号辅助程序诊断包含具体请求阶段，以及可用的非零 32 位有符号业务码 `upstream_business_code` 和枚举 `upstream_kind`。服务校验失败通过 `validation_reason` 给出固定原因，包括响应拒绝、格式错误、列表不完整或回读不匹配。HTTP 状态与网络诊断沿用原字段。宿主在同一服务连接内按原始进程和发生时间合并重复的进度异常日志。

0.2.24补齐后台任务、扫码/凭据保存/恢复、历史读写及signer准备的原始异常诊断；多错误并存时诊断按对应错误优先级选择，不能用收藏堆栈解释历史保存错误，也不能用旧云端堆栈解释本地保存错误。Python异常保留最深6帧，异常原文、局部变量及账号材料不进入诊断。
