# Vendored App protocol SDK

Source: https://github.com/beilunyang/openhongguo

Commit: `015a388112ee148a7d2dfb7ecfafe171bbab957f` (2026-11-12).

License: Apache-2.0, retained in LICENSE. Only required SDK sources, the memory profile store and focused BriefDock regression tests are included. Local changes are listed below.

BriefDock supplies its own narrowly scoped transport. Account cookies pass through private pipes only to explicitly allowed video, shelf and watch-progress endpoints. Account-bound device profiles use application memory and separate Windows Credential Manager storage; QA only reads that storage. Retries and automatic device resets are disabled. The upstream SDK is an unofficial client, not an official authorization API. A media model is not proof of successful playback or permission for every episode.

BriefDock adds sdk/briefdock_account.go: one explicit authenticated GET video-shelf endpoint, using the existing fixed SDK device and signing code. The custom transport permits this read and the fixed POST video-shelf update.

BriefDock also independently adds fixed GET read_progress/list/v1/ and POST
read_progress/upload/v1/ account checkpoint operations. The transport permits only
these exact method/path pairs, no history/favorite deletion or arbitrary endpoint.
Protocol field reference (not copied implementation):
https://github.com/tsukiyo-zero/hongguoTV/blob/77a99f509b8a5c586bf6ef453147cf1003203970/kotlin-tv/core/src/main/kotlin/com/hongguotv/core/CloudAccount.kt
Playback records are timestamp-merged and uploads are read back before confirmation;
background test instances require a separate explicit progress-write flag.

The fixed POST /reading/bookapi/bookshelf/video/update/v1/ independently implements
single-series add/cancel wire fields from the same pinned protocol reference above.
No collection replacement, bulk cancellation, arbitrary URL or automatic write retry
is accepted. Favorite state is read before the operation and read back afterward;
isolated writes additionally require BRIEFDOCK_FAVORITES_REAL=1.

Playback uses `sdk/briefdock_playback.go`: one fixed POST
`https://api5-normal-sinfonlinea.fqnovel.com/novel/player/video_model/v1/`,
with the existing device, protocol.PlaybackBody JSON and its exact body digest.
SignPlaybackPOST retains Medusa as in upstream PR #25; the managed native signer
replaces the six signature headers using the exact outgoing URL/body.
No endpoint fallback, automatic retry or device rotation is introduced.
References: https://github.com/beilunyang/openhongguo/pull/25 and its linked
reports of the retired video_tab GET route. Original GET helper is retired.
A direct response may omit an independent episode ID; in that shape the model
is associated with the requested ID by the fixed RPC. Explicit response IDs
and keyed models are checked when present; the inner VOD ID is not an episode ID.

`internal/protocol/parse.go` and `sdk/model/media.go` retain the upstream generic
parser and add a quality-aware path: select supported AVC/HEVC renditions, prefer
the closest resolution at or above the request, keep that rendition's own wrapped
material, and report actual/available resolutions. ByteVC2 is rejected instead of
being treated as HEVC. Extra compatibility-model requests were tested without
benefit and removed; signed fallback addresses are not used. Focused tests cover
wrong-episode rejection, mixed codecs/materials, higher-resolution selection and
no silent downgrade.

Reviewed fork snapshot update: `93f021224339e035418fbe3f13fee77426df8de4` (2026-11-28), based on upstream review through `cac5dbc0e1150c0f93e309d8de68bb483f50f499` (v0.4.1). Includes terminal control filtering, search suggestion `q`, person works tab/cursor compatibility and model comment updates. That snapshot-only update left playback, signing and authenticated shelf/progress adaptations unchanged; the subsequent 0.2.22 playback fix is documented above. Review decisions: https://github.com/LazyBuddyDev/openhongguo/blob/93f021224339e035418fbe3f13fee77426df8de4/docs/upstream-review.md

## 本地异常诊断审计修复

SDK响应解码对普通和gzip正文读取上限加一字节检测，超过8MiB明确拒绝，避免截断后接受有效JSON前缀。同步本地openhongguo fork的相同修复与边界测试；仅此选择性补丁，不替换既有播放器适配。
