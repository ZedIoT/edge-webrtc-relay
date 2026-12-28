# 受限 TURN 配置与本机运行

本模块生成 coturn 配置，并提供仅绑定 `127.0.0.1` 的限时验证入口；不安装系统服务、不修改防火墙、不启动公网服务。

模板见 `../configurations/remote-media/`。先填写实际二进制路径和 SHA256，配置文件设为当前用户所有、0600。长期共享密钥使用 `secret_ref.file` 或 `secret_ref.env`，文件必须私有；Core 通过已有 `MEDIA_TURN_SHARED_SECRET` 注入相同来源，URL 参考 `Core环境映射.env.example`。不要把密钥写入模板、命令参数或 Wiki。

```sh
python -m zedaihub.turn_service --profile /absolute/private/profile.json
python -m zedaihub.turn_service --profile /absolute/private/profile.json --run-local --seconds 30
```

第一条只输出**不含密钥、不可直接安装**的配置预览。第二条仅接受 fixture，校验固定 coturn 4.6.3 工具的版本及摘要，创建私有临时目录，由独立 guardian 限时托管子进程，父连接消失后清理本任务资源。candidate 只允许预览；示例地址和全零摘要不能作为部署配置。Linux 父死亡信号路径尚未实机验证。

默认客户端连接采用 TURN-over-TCP；直连 WebRTC 的 UDP 路径不变，TURN 到媒体 peer 仍用 UDP。`udp_tcp` 是实验入口：已观察到正常关停 allocation 不能满足5秒，不沿用 TCP 候选结论。候选要求证书和私有密钥。

端口：3478/TCP、5349/TLS（独立443可选，不能直接复用 HTTP 虚拟主机）及配置的 UDP relay 范围；实验模式才开3478/UDP。模板限制单凭据身份 allocation、总 allocation、每方向字节/秒和总带宽预留，禁 CLI 和 TCP peer relay，拒绝私网、回环、链路本地、组播等 peer。仅 fixture 显式放行127.0.0.1。REST 身份配额对应去掉时间戳后的 SID，不等于跨会话用户/租户总配额。

计量解析固定版本 coturn 的增量 client/peer usage，记录双向字节与 allocation 释放状态，不保存原始日志/用户名。活动会话尚未报告的字节可能缺失，最终值等关闭日志；client 与 peer 是两条链路，不能相加作为用户视频账单，更不包含全部网络头和 WAN 物理交付保证。资源样本只针对自有原生子进程。

必要测试：`python -m pytest -q zedaihub/tests/video_events/test_turn_service.py`。原生协议测试需显式设置 `ZAI_TURN_NATIVE_BINARY`，联合媒体测试沿用已有 `ZAI_MEDIA_JOINT_*` opt-in；不自动下载工具、访问远端或启动 daemon。

### macOS 本机严格 TURNS

原 coturn 4.6.3 工具直接链接 OpenSSL 4，Homebrew 的 libevent_openssl 链接 OpenSSL 3，历史握手记录为退出 -11。本机从相同版本的源码包重建，使两者使用同一套 OpenSSL 3。脚本核对源码摘要及动态库路径，构建目录须为新目录。

```sh
./scripts/build-local-coturn-macos.sh /path/to/source.tar.gz /path/to/new-build
```

在包含本工作树（包名为 `zedaihub`）的父目录运行：

```sh
ZAI_TURN_NATIVE_BINARY=/path/to/new-build/coturn-4.6.3/bin/turnserver \
  python -m pytest -q zedaihub/tests/video_events/test_turn_native.py::test_native_tls_trust
```

用例检查客户端拒绝未受信任的证书，再用信任该 fixture 证书的客户端完成经 TLS 的 TURN Allocate、核对中继地址并释放连接。另检查无效私钥在服务启动前被拒绝。证据范围为本机 loopback 自测，Story 由 Owner 独立验收。
