# 盒端按需媒体会话

当前已提供Core发现/WSS与固定go2rtc 1.9.9的盒端直连切片，未交真实摄像头画面、TURN回退或手机播放器。Core公共合同为`iot-core/.wiki/contracts/media-sessions.openapi.yaml`本地候选，未部署。`Sessions`负责单观看者、当前绑定及截止，source负责传输与串行调度，不另造用户登录或机器密钥。

## 开启入口

在既有Connector产品wrapper中显式设置`ZAI_MEDIA_CONFIG_FILE`指向mode0600私有JSON，才加入MediaSource。未设置时保持原行为；可同时保留`ZAI_VIDEO_CONFIG_FILE`事件来源。新入口没有安装、更新或改写Frigate/HA服务；本轮仅交源码，冻结旧Connector版本并不自动包含新增客户端方法。

私有JSON字段：tenant_id、connector_id、camera_id、epoch与当前Core/handoff绑定一致；stream是已存在H.264子流的简单别名；rtsp_port默认8554，仅读取`rtsp://127.0.0.1:<端口>/<别名>`；binary是已有go2rtc绝对路径，binary_sha256为明确核对的摘要，version固定1.9.9；stun_urls可选，仅接受无凭据的stun/stuns地址。没有动态RTSP URL/ffmpeg命令，也不复制摄像头或HA凭据；本地RTSP若要求额外认证，当前入口应保持blocked，不能放宽现有RTSP访问规则。

binary必须为无组/其他写权限的普通非符号链接文件，摘要与`-version`都要匹配；运行时不下载程序。operator仍需保证文件及父目录由可信主体管理，本地哈希校验不是发行签名验证。

## 当前运行路径

- 复用当前Connector的Producer token、Core地址和受控CA；新增公开方法`pending_media_session`只GET固定HTTPS Core，不跟随重定向。WSS在同一Core origin，令牌只在首帧，绝不传到本地go2rtc。
- 校验Core返回camera/epoch/session/generation/policy及有限UTC时间；用expires_at-server_time减往返时间及2秒余量，换为单调时钟。保守处理3秒握手预算；无许可、当前HA/Connector授权丢失、到期、token换代、网络失败均停止当前观看，旧session不重放。
- WSS就绪不代表媒体就绪。只有收到当前代合法、video-only、recvonly的H.264 offer，才启动一个自有go2rtc worker；不接受H.265/VP8/音频/反向推流，不自动CPU转码。现阶段不支持同一会话renegotiation。
- worker以固定1.9.9 V2 `webrtc` offer及`webrtc/candidate`交换，返回answer/ICE走Core原信令。显式ice_servers为空或仅受控STUN，覆盖go2rtc默认配置；仅本机临时私有API，无常驻RTSP发布口、无publish/ffmpeg源，也不修改主go2rtc配置。
- direct_only及direct_preferred当前均只实现直接阶段；收发SDP/ICE中的relay候选均拒绝，未请求Core TURN凭据。实际路径与字节尚未读取，状态保持`media_path=unverified`；不能从是否配置TURN推断实际选中路径。

## 为什么使用短生命worker

Frigate0.16.3上游固定go2rtc1.9.9。该版本WSS transport关闭没有直接关闭WebRTC peer，普通HTTP SDP同样无按session删除入口。仅关闭信令不能保证授权停流。故复用同一固定go2rtc程序建立独立远程观看进程，读取已有本地子流，退出时仅终止这个进程，不杀主Frigate/go2rtc或整个摄像头流。

独立guardian拥有实际go2rtc子进程：匿名控制管道EOF（包括Connector硬退出）或单调租约到期都触发停止；先TERM，1.5秒未退出才KILL自己的子进程。Linux新解释器exec前设PDEATHSIG，guardian丢失时内核杀该子进程，未在多线程Connector使用preexec_fn。macOS仅验证父进程EOF路径，不将其等同Linux内核死亡语义。guardian按最新许可续期但不超自身300秒上限；不接受外部端口控制。子进程环境经过收窄，不继承Core/HA token。

正常退出先停worker，再关Core信令。若本地进程回收失败，保留占位并停止继续创建；独立guardian到期仍兜底。临时配置仅含随机本地API口令、mode0600，guardian清理自有临时目录。整机断电/磁盘残留和Linux实板硬退出尚未验。

## 本地验证与边界

仓库根运行：`python -m pytest -q zedaihub/tests/video_events/test_media_sessions.py zedaihub/tests/video_events/test_media_adapter.py`。原生启动/停止额外测试只有显式提供`ZAI_MEDIA_NATIVE_BINARY`才执行，不自动下载或借实机程序。

已验内部许可/截止/SDP/ICE过滤、runtime fixture转接、父进程硬退出后自有合成worker停止，以及官方macOS arm64 go2rtc1.9.9临时启动/私有WSS握手/停止。未接真实Core WSS+身份、摄像头RTSP、实际H.264画面、ICE选中对/媒体字节、5/20/30秒真实停流与首帧预算。未实现TURN回退；不勾选整条AC。

上游依据：[Frigate固定版本](https://github.com/blakeblackshear/frigate/blob/v0.16.3/docker/main/Dockerfile)、[go2rtc V2接口](https://github.com/AlexxIT/go2rtc/blob/v1.9.9/internal/webrtc/webrtc.go)、[candidate路径](https://github.com/AlexxIT/go2rtc/blob/v1.9.9/internal/webrtc/candidates.go)、[WSS关闭路径](https://github.com/AlexxIT/go2rtc/blob/v1.9.9/internal/api/ws/ws.go)。


## 本机Core与实际H.264联合检查

新增显式启用的`zedaihub/tests/video_events/test_media_joint.py`和自有夹具`media_joint_fixture.py`：真实Core媒体router/service、私有PG119表、严格TLS校验的HTTPS/WSS、实际Connector公开发现客户端、盒端MediaSource与官方go2rtc1.9.9、独立合成RTSP和aiortc接收端处于同一轮链路。当前IAM/Hub数据库围栏仍合成注入，机器JWT签发/解码使用既有格式和独立随机测试密钥；不能等同真实账号或完整生产Core进程。

测试依赖只进本次被忽略的独立venv：aiortc1.14.0、av16.1.0、websockets15.0.1；复用已装Core测试依赖，不修改共享venv。显式给出ZAI_MEDIA_JOINT_CORE、ZAI_MEDIA_JOINT_CONNECTOR、ZAI_MEDIA_NATIVE_BINARY和ZAI_MEDIA_JOINT_FFMPEG，运行该单一测试；缺显式Core开关则skip，不自动找NAS或设备。PG helper只创建自有Unix socket空库，TLS证书仅测试进程信任，所有服务只绑定本机。

合成FFmpeg只在夹具编码160×96/5fps测试图；产品worker继续原生H.264复制，没有新增产品CPU转码。接收端直接读已解码Y平面避免可选NumPy依赖；检查图像尺寸、内容变化、真实RTP增加、首帧≤10秒、Core close后≤5秒回收worker及上游consumer归零。保持接收端开启，进一步核对RTP不再增加，独立合成源继续运行。原失败与准确数值见04唯一Evidence，不能从这一个正常关闭场景推导完整故障或WAN矩阵。

当前已验证严格TLS和本机实际H.264帧；前文“未验”是早期切片边界，真实用户/Hub完整授权、手机浏览器、实板、TURN、ICE选中对/媒体字节和撤权/失联时限仍未验。


## 管理诊断读回（2026-11-13）

新增WorkerProbe只GET自有worker的私有`/api/streams?src=remote`，250ms超时、256KiB上限、禁代理/重定向，每秒至多一次。不会创建流或查询主Frigate。读取后立即白名单化，不把原始SDP、RTSP URL、IP地址或API口令带入管理结果。

`remote_candidate_type`来自1.9.9选中候选回调写入的remote_addr，只有ws+udp/ws+tcp时使用；`local_candidate_type`未被该接口暴露，保持null。任一端已知relay才可判relay；仅已知远端host/srflx/prflx时，`media_path=unverified`和`path_reason=local_candidate_type_unavailable`，不能凭未配置TURN宣称完整直连。当前直接阶段若实际读到relay会停止自有worker。

`rtp_bytes_attempted`来自go2rtc的bytes_send，它在WriteRTP前递增，表示含RTP头的写入尝试，不是SRTP/WAN账单字节、成功送达或手机出帧。Core信令的JSON应用字节独立计数（包括首帧认证，只有长度，不保存token），不包含TLS/HTTP开销或本地go2rtc信令。双方实际媒体收发/计费字节仍未完整实现。

状态区分idle/blocked/signaling/connecting/sending/stalled/unconfirmed；首次计数只建基线，真实增长才sending，超过2.5秒无增长标stalled。sending也不代表客户端解码，viewer_frames_verified始终false。HTTP样本与发布缓存超过2.5秒均退为未确认，重复发布不会刷新旧样本；管理端也核时间戳，丢弃过期/非法/伪造direct或已出帧结果。探测失败不重启源或修改授权；续租/队列/身份原规则保持。结束会话清除当前计数，不把历史显示为当前。

新增固定错误码覆盖授权/绑定变化、TLS、信令关闭或超时、不支持的H.264输入、未支持的relay、worker/观测不可用；未知异常统一遮蔽，不把异常原文写入诊断。Bridge在HA/Core慢探测后最后读取缓存；CoreInitialization把白名单结果带到现有初始化返回的local.media_viewing。此为现有管理状态入口，不新增06播放器或页面，不改变设备数据ACK就绪判定，也不更新冻结安装包。

接口依据：[1.9.9选中远端类型](https://github.com/AlexxIT/go2rtc/blob/v1.9.9/pkg/webrtc/conn.go)、[RTP计数位置](https://github.com/AlexxIT/go2rtc/blob/v1.9.9/pkg/webrtc/consumer.go)。


## 2026-11-14：受控 TURN 回退

采用 Core `media-sessions` candidate.2：默认 negotiation=0，先用空/STUN ICE列表直连。获权viewer在3秒窗口后显式请求relay；Core事务切至1并向box发送restart。box先回收旧worker，再经原WSS获取自己的短期凭据；新offer/ICE携带negotiation=1。旧0帧丢弃，重复restart不创建第二个worker；凭据应答前到达的1帧只作有界内存暂存（128条/256KiB），不提前启动媒体。

凭据仅驻内存，并经本机受认证V2 WebSocket传入go2rtc；不落go2rtc配置、管理状态或日志。独立guardian截止取当前Core租约与凭据到期较早值；本候选最长约57秒回退窗口（60秒凭据扣接收/安全余量），不实现自动续凭。direct_only继续无TURN并拒绝relay。

本机独立coturn4.6.3与合成H.264联合通过：首帧4.184s、关闭0.363s、强制relay实际解码6帧、RTP22→22、源继续。严格HTTPS/WSS、私有PG与真实媒体实现；IAM/Hub数据库授权围栏为合成fixture。测试接收端限定loopback并强制relay，不修改主机网络。完整本地选中候选类型仍缺；远端relay可确定本次中继，host时仍标unverified。产品播放器自动回退、手机/公网/实板及真实撤权失联不在本次通过范围。
