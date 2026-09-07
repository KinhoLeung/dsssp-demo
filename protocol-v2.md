# WebHMI 上位机与设备通信协议 V2

状态：设计基线（Draft）  
规范版本：2.0.0  
线缆格式版本：`0x02`

## 1. 目标与边界

V2 是一个独立的新协议，不与 V1 保持线缆兼容，也不要求 V1 实现能够识别 V2 帧。

V2 的目标是：

- 同一套消息语义运行在 USB HID、BLE GATT 和 WebSocket 上；
- 明确区分请求、响应和事件，支持多个并发请求和乱序响应；
- 保持固件端解析简单、内存占用可控；
- 将传输/RPC 元数据与具体 DSP 业务 protobuf 解耦；
- 不在协议中提供认证、加密、签名、密钥协商或重放保护。

V2 不负责设备发现、网络配网、用户身份、访问控制、数据保密、固件升级和业务数据模型。这些能力如有需要，应由新项目单独定义。

本文中的“必须”“不得”“应”“可以”分别对应 MUST、MUST NOT、SHOULD、MAY。

## 2. 相比 V1 的主要变化

| 项目       | V1                                  | V2                                      |
| ---------- | ----------------------------------- | --------------------------------------- |
| 传输       | USB HID、BLE                        | USB HID、BLE、WebSocket                 |
| 帧头       | 可变长度头 + TLV 扩展               | 固定 16 字节头                          |
| 帧语义     | `RESPONSE/EVENT` flags，含义重叠    | 独立 `kind`：REQUEST、RESPONSE、EVENT   |
| 请求匹配   | TLV 中的 16 位 `req_id`             | 固定字段中的 32 位 `request_id`         |
| 执行结果   | TLV 中的 `result`                   | 固定字段中的 `status`                   |
| 载荷长度   | 16 位                               | 32 位，并由接收端能力限制实际最大值     |
| 完整性检查 | CRC16-CCITT-FALSE                   | CRC-32C (Castagnoli)                    |
| 加密       | AES-128-CTR、`ENCRYPTED`、`iv_sync` | 全部删除                                |
| 认证       | Auth/ECDH/ECDSA 握手                | 全部删除；连接建立后立即可通信          |
| 事件编号   | 常与请求共用 `msg_id`               | 请求和事件使用不同编号区间              |
| 写操作     | 部分请求无响应                      | 所有 REQUEST 恰好对应一个 RESPONSE      |
| 大数据     | 业务特定分段                        | 仍由业务分页/分段，不在帧层重组逻辑消息 |

V1 的 Auth `0x0000` 没有 V2 替代消息。V1 的 `hdr_len`、ext TLV、`ENCRYPTED`、`iv_sync` 和加密计数器均不得出现在 V2 实现中。

## 3. 分层模型

```text
业务层 protobuf（设备信息、参数 schema、状态、patch、事件）
                              │
V2 RPC 层（kind、msg_id、request_id、status）
                              │
V2 二进制帧（magic、长度、CRC-32C）
                              │
           USB HID / BLE GATT / WebSocket
```

传输层只交付 V2 帧字节，不解释 protobuf。RPC 层只进行关联、超时和状态处理，不理解业务字段。

## 4. 字节序和基本类型

- 多字节整数全部采用 little-endian；
- `u8`、`u16`、`u32` 分别为无符号 8、16、32 位整数；
- payload 默认使用 protobuf 3 二进制编码；
- 空 protobuf 消息编码为零字节 payload；
- 字符串编码、未知字段和默认值规则遵循 protobuf 3。

## 5. V2 数据帧

### 5.1 总览

```text
0               2   3   4       6       8              12             16
+---------------+---+---+-------+-------+--------------+--------------+
| magic (u16)   |ver|kind|status |msg_id | request_id   | payload_len  |
+---------------+---+---+-------+-------+--------------+--------------+
| payload (payload_len bytes) ...                               |
+---------------------------------------------------------------+
| crc32c (u32)                                                  |
+---------------------------------------------------------------+
```

固定帧头为 16 字节，完整帧长度为 `20 + payload_len` 字节。空载荷帧恰好为 20 字节，可放入 BLE 默认 ATT_MTU=23 时的单个 20 字节属性值中。

### 5.2 字段定义

| 偏移 | 长度 | 字段          | 规则                                               |
| ---: | ---: | ------------- | -------------------------------------------------- |
|    0 |    2 | `magic`       | 固定字节序列 `D6 5E`                               |
|    2 |    1 | `ver`         | V2 固定为 `0x02`                                   |
|    3 |    1 | `kind`        | `0x00` REQUEST、`0x01` RESPONSE、`0x02` EVENT      |
|    4 |    2 | `status`      | RESPONSE 的执行状态；REQUEST/EVENT 必须为 `0x0000` |
|    6 |    2 | `msg_id`      | 消息编号；`0x0000` 非法                            |
|    8 |    4 | `request_id`  | REQUEST/RESPONSE 的关联号；EVENT 必须为 0          |
|   12 |    4 | `payload_len` | payload 的字节数，不包括帧头和 CRC                 |
|   16 |    N | `payload`     | 由 `(kind, msg_id, status)` 确定类型               |
| 16+N |    4 | `crc32c`      | 从 `ver` 到 payload 末尾的 CRC-32C                 |

V2 没有 flags、可变帧头或帧头扩展。将来需要改变帧头时递增主版本；兼容功能通过新 `msg_id` 和 protobuf 可选字段扩展。

### 5.3 CRC-32C

CRC 采用 CRC-32C (Castagnoli)：

- normal polynomial：`0x1EDC6F41`；
- reflected polynomial：`0x82F63B78`；
- init：`0xFFFFFFFF`；
- refin/refout：true；
- xorout：`0xFFFFFFFF`；
- 校验值 `"123456789"`：`0xE3069283`；
- 线上 `crc32c` 字段仍按 little-endian 写入。

计算范围为：

```text
ver | kind | status | msg_id | request_id | payload_len | payload
```

不包括 `magic` 和 `crc32c` 字段本身。CRC 只检测误码、丢字节和错误拼包，不提供加密、身份认证、防篡改或防重放能力。

### 5.4 载荷上限

`payload_len` 的线缆类型为 u32，但实现不得直接按未验证的长度分配内存。

- 每个实现必须至少接收 4096 字节 payload；
- 推荐默认上限为 65536 字节；
- 实际上限通过 `CapabilitiesResponse.max_payload_bytes` 公布；
- 在尚未获得能力信息时，发送方不得发送超过 4096 字节的 payload；
- 接收端必须先比较本地上限，再进行 `20 + payload_len` 的溢出安全计算和内存分配；
- 超过上限的 WebSocket 消息应关闭为 1009；HID/BLE 字节流应丢弃该候选帧并重新同步。

V2 帧层不分片“逻辑消息”。传输可以切分一帧的字节；超出接收端 payload 上限的业务对象必须在业务层分页或分段。

## 6. RPC 语义

### 6.1 消息种类

|   kind | 名称     | 方向            | 响应规则                  |
| -----: | -------- | --------------- | ------------------------- |
| `0x00` | REQUEST  | Client → Server | 必须返回恰好一个 RESPONSE |
| `0x01` | RESPONSE | Server → Client | 与一个未完成 REQUEST 匹配 |
| `0x02` | EVENT    | Server → Client | 不允许响应                |

“Client”是发起连接和控制请求的一方，通常为上位机；“Server”通常为固件或设备代理。

V2 不提供 fire-and-forget 命令。需要高频更新时，Client 应合并 patch、限制并发并使用短响应，而不是省略执行结果。

### 6.2 字段组合约束

| kind     | `request_id`                           | `status`       | `msg_id`            |
| -------- | -------------------------------------- | -------------- | ------------------- |
| REQUEST  | 非 0，当前连接内未被其他未完成请求占用 | 必须为 `OK`    | 已注册的请求 ID     |
| RESPONSE | 与 REQUEST 相同且非 0                  | 任一已定义状态 | 必须与 REQUEST 相同 |
| EVENT    | 必须为 0                               | 必须为 `OK`    | 已注册的事件 ID     |

Client 使用单调递增 u32 分配 `request_id`，跳过 0；回绕时不得复用仍在途的编号。编号只在当前连接内有效，重连后可以重新从 1 开始。

多个 REQUEST 可以同时在途，RESPONSE 可以乱序到达，EVENT 也可以穿插其中。实现不得依赖响应顺序。

### 6.3 状态码

|       值 | 名称                 | 含义                         |
| -------: | -------------------- | ---------------------------- |
| `0x0000` | `OK`                 | 成功                         |
| `0x0001` | `UNKNOWN_MESSAGE`    | 未注册或未实现该 `msg_id`    |
| `0x0002` | `MALFORMED_PAYLOAD`  | protobuf 或业务载荷无法解析  |
| `0x0003` | `INVALID_ARGUMENT`   | 字段缺失、组合无效或语义非法 |
| `0x0004` | `OUT_OF_RANGE`       | 数值超出设备允许范围         |
| `0x0005` | `BUSY`               | 设备暂时忙，可稍后重试       |
| `0x0006` | `NOT_SUPPORTED`      | 当前设备或配置不支持该能力   |
| `0x0007` | `INVALID_STATE`      | 当前设备状态下不可执行       |
| `0x0008` | `CONFLICT`           | revision、资源或状态发生冲突 |
| `0x0009` | `RESOURCE_EXHAUSTED` | 内存、队列或其他资源不足     |
| `0x000A` | `CANCELLED`          | 操作已被设备取消             |
| `0x000B` | `DEADLINE_EXCEEDED`  | 设备端执行超时               |
| `0x00FE` | `PROTOCOL_ERROR`     | 可关联到请求的协议规则错误   |
| `0x00FF` | `INTERNAL_ERROR`     | 未分类设备内部错误           |

状态表特意不包含 `AUTH_REQUIRED`、`UNAUTHENTICATED` 或 `PERMISSION_DENIED`。

当 `status=OK` 时，payload 是该方法注册的响应类型。非 OK 时 payload 可以为空，也可以编码为 [protocol-v2-core.proto](protocol-v2-core.proto) 中的 `ErrorDetail`。`ErrorDetail.message` 仅用于诊断，不得作为稳定 API 或已本地化的用户文案。

### 6.4 请求处理规则

1. Server 在通过帧校验后按 `msg_id` 查找处理器；
2. 未知请求返回 `UNKNOWN_MESSAGE`；
3. payload 无法解码时返回 `MALFORMED_PAYLOAD`；
4. 业务校验失败时返回对应状态码；
5. 成功时返回 `OK` 和该方法定义的响应 payload；
6. RESPONSE 必须复制 REQUEST 的 `msg_id` 和 `request_id`；
7. Client 超时后移除在途请求，迟到的 RESPONSE 只记录并丢弃。

V2 不自动重试请求。业务注册表必须标注方法是否幂等；只有幂等方法才可以由 Client 安全地重新发送。重新发送使用新的 `request_id`，因为 `request_id` 是关联号而不是幂等键。

## 7. 消息编号和 payload 注册

### 7.1 编号空间

| 范围              | 用途                     |
| ----------------- | ------------------------ |
| `0x0000`          | 非法/保留                |
| `0x0001`–`0x00FF` | V2 核心请求              |
| `0x0100`–`0x7FFF` | 应用请求                 |
| `0x8000`–`0xEFFF` | 应用事件                 |
| `0xF000`–`0xFFFF` | 私有实验；发布前必须迁出 |

同一份应用注册表应明确记录：编号、名称、允许的 kind、方向、请求类型、成功响应类型、幂等性和可能返回的状态码。已发布编号不得改义或复用。

### 7.2 核心消息

核心 payload 定义在 [protocol-v2-core.proto](protocol-v2-core.proto)。

| `msg_id` | 名称           | REQUEST               | 成功 RESPONSE          | 幂等 |
| -------: | -------------- | --------------------- | ---------------------- | ---- |
| `0x0001` | `Capabilities` | `CapabilitiesRequest` | `CapabilitiesResponse` | 是   |
| `0x0002` | `Ping`         | `PingRequest`         | `PingResponse`         | 是   |

`Capabilities` 是普通可选请求，不是握手。连接后可以立即发送任何不超过 4096 字节且已知受支持的请求。

`PingResponse.nonce` 必须原样复制 `PingRequest.nonce`。`heartbeat_interval_ms=0` 表示协议心跳关闭；非 0 时，Client 在该时长内没有其他往来时应发送 Ping。连续两个心跳周期没有收到任何有效帧时应判定连接失效。WebSocket 自身的 Ping/Pong 可以额外使用，但不能替代浏览器 Client 无法主动发送的协议 Ping。

### 7.3 应用 payload 设计建议

V1 的 `DeviceDb` 同时包含当前值、默认值、范围、步进和 UI 选项，导致状态同步 payload 过大，也把界面元数据耦合到实时参数。V2 应拆为：

- `DeviceInfo`：设备 ID、型号、固件版本；
- `ParameterSchema`：参数能力、min/max/step/default、枚举选项，带 `schema_version`，可缓存；
- `DeviceState`：仅保存当前值，带单调递增 `revision`；
- typed patch REQUEST：包含 `base_revision` 和实际修改字段；
- patch RESPONSE：返回 `new_revision` 和设备归一化后的实际值；
- `StateChanged` EVENT：包含 `revision`、变化字段和来源。

推荐继续使用明确的 typed protobuf，而不是把所有参数改成字符串路径和值的动态字典。protobuf 字段使用 `snake_case`；已经发布的字段号不得复用；删除字段要 `reserved`。

## 8. 传输映射

### 8.1 公共规则

- 每个方向的帧字节不得相互交错；
- 传输分块不等于 V2 消息分片，不出现在帧头中；
- 接收端必须能够处理半帧、连续多帧和任意传输分块边界；
- 一条连接同时只能运行 V2，不允许在同一字节流混用 V1；
- 连接建立后会话立即进入 READY，没有 Auth 或密钥协商阶段。

### 8.2 USB HID

- report ID、report size、VID/PID 和接口选择属于设备 profile，不写入 V2 帧；
- 一帧按 report payload 容量顺序切块发送；
- 一个 report 不得混合两帧的数据；下一帧从新的 report 开始；
- 最后一个 report 的未使用部分必须填 0，接收端根据 V2 `payload_len` 确定帧终点并忽略尾部填充；
- 发送端必须等待底层发送完成后再复用缓冲区；
- 收到断连事件时，所有在途请求立即失败。

### 8.3 BLE GATT

- Service UUID、Client→Server RX Characteristic 和 Server→Client TX Characteristic 属于设备 profile；
- Client→Server 使用 Write 或 Write Without Response；Server→Client 使用 Notify，要求可靠事件时可由 profile 选择 Indicate；
- 每块数据不得超过当前 ATT MTU 可承载的属性值长度；
- 一帧可以跨多个 write/notify，但不同帧不得交错；
- 使用 Write Without Response/Notify 时，发送端必须遵守平台流控；
- Notify 丢失时，CRC 可发现损坏但不会恢复数据。REQUEST 由超时暴露失败；必须可靠送达的业务事件应使用 Indicate 或业务确认机制。

### 8.4 WebSocket

- 推荐 URL：`ws://<host>/webhmi/v2`；部署可以在协议之外改用 `wss://`；
- Client 请求 WebSocket subprotocol `webhmi.v2`，Server 接受后必须回显该值；
- 只允许 binary message；浏览器端应设置 `binaryType = "arraybuffer"`；
- 一个 WebSocket binary message 必须恰好包含一个完整 V2 帧；不得拼接多帧，也不得在多个 WebSocket message 间拆分 V2 帧；
- WebSocket 协议自身的 fragmentation 由 WebSocket 栈重组，对 V2 不可见；
- text message 关闭码为 1003，超过上限关闭码为 1009，持续收到畸形二进制帧时可以使用 1002；
- 正常主动关闭使用 1000；底层关闭后所有在途请求立即失败。

V2 不定义 HTTP Cookie、Bearer Token、查询参数密钥或 WebSocket 内登录消息。WebSocket Server 应限制监听网卡并校验浏览器 `Origin` 白名单，以避免无关网页直接访问设备；这属于部署边界检查，不是 V2 身份认证。

## 9. 解码、校验和恢复

### 9.1 HID/BLE 字节流

接收端按以下顺序处理：

1. 扫描 `D6 5E`；
2. 缓存到至少 16 字节；
3. 校验 `ver`、`kind`、`msg_id` 和字段组合；
4. 在分配内存前校验 `payload_len` 上限和整数溢出；
5. 缓存到 `20 + payload_len` 字节；
6. 校验 CRC-32C；
7. 成功则输出一帧并从下一字节继续；
8. 候选帧失败则从该 magic 的第二个字节之后重新扫描。

解析器应设置“未完成帧”超时。超时后丢弃候选帧并重新扫描，避免损坏的长度字段永久阻塞字节流。

### 9.2 WebSocket message

WebSocket 已提供消息边界。接收端先确认 message 长度至少 20 字节，再验证：

```text
message_length == 20 + payload_len
```

随后执行字段组合和 CRC 校验。不要把一个 WebSocket message 中的剩余字节留给下一次解析。

### 9.3 错误处置

- magic、版本、长度或 CRC 无效：不能信任关联字段，丢弃且不响应；
- REQUEST 字段组合错误但关联字段可信：返回 `PROTOCOL_ERROR`；
- 未知 REQUEST：返回 `UNKNOWN_MESSAGE`；
- 未知 EVENT：记录后忽略；
- 无匹配项的 RESPONSE：记录后忽略；
- 连续协议错误超过实现阈值：可以断开以释放资源。

## 10. 连接、超时和资源约束

```text
DISCONNECTED ── transport connected ──> READY
READY ── transport closed/error ──────> DISCONNECTED
```

没有 AUTHENTICATING 或 ENCRYPTED 状态。

- REQUEST 默认超时由 Client 决定，建议参考 `recommended_request_timeout_ms`；
- Server 达到请求队列上限时返回 `RESOURCE_EXHAUSTED` 或 `BUSY`，不得无界缓存；
- `max_in_flight_requests=0` 非法；尚未读取能力时 Client 最多保持 1 个在途请求；
- 断连时 Client 必须使全部在途请求失败，不跨连接匹配 RESPONSE；
- 业务事件默认至多一次送达，不保证重放；需要恢复时通过 revision + 全量状态读取完成同步。

## 11. 版本管理

- 帧中只携带主版本 `ver=2`；
- minor/patch 通过 `CapabilitiesResponse` 公布；
- major：修改帧布局、字段含义或基础 RPC 规则；
- minor：增加 msg_id、状态码或向后兼容的 protobuf 字段；
- patch：不改变线缆行为的修订和勘误；
- 未识别的 protobuf 字段按 proto3 规则忽略；
- 未识别状态码按 `INTERNAL_ERROR` 对待并保留原始数值供日志使用。

V2.0 接收端收到 `ver != 2` 的帧时不得尝试按 V1 或猜测格式解析。

## 12. 安全边界

V2 有意不包含：

- Auth 消息和认证状态；
- ECDH/ECDSA、根公钥、签名和证书；
- AES 或其他 payload 加密；
- IV、nonce、frame counter 和重放窗口；
- 用户、角色、权限和访问令牌。

因此，任何能够访问 HID、BLE characteristic 或 WebSocket 端口的一方都可以读取状态和发送命令；CRC 不能阻止恶意修改。部署方必须接受这一边界，或在 V2 外部使用物理隔离、操作系统权限、受控网络、TLS 终止或 VPN。外部保护不得改变 V2 帧格式。

## 13. V1 业务迁移建议（非兼容映射）

V2 不要求沿用下列编号；表格只给新项目建立应用注册表时参考。

| V1 概念                                                     | V2 建议                                                                  |
| ----------------------------------------------------------- | ------------------------------------------------------------------------ |
| Auth                                                        | 删除，无替代                                                             |
| GetDb                                                       | 拆为 `GetDeviceInfo`、`GetParameterSchema`、`GetState`，均为幂等 REQUEST |
| SetEq / SetSystem / SetMusic / SetMic / SetReverb / SetEcho | typed patch REQUEST；始终返回 RESPONSE                                   |
| SetMainOutput / SetSubOutput / SetCenter / SetSurround      | typed output patch REQUEST；始终返回 RESPONSE                            |
| Set\*Report                                                 | 独立 `StateChanged` EVENT 编号，不与 REQUEST 共用 `msg_id`               |
| SaveMode                                                    | `CommitPreset` REQUEST，明确是否幂等                                     |
| ResetEq                                                     | `ResetParameters` REQUEST，返回实际应用值和新 revision                   |
| 完整 DeviceDb                                               | schema 与 state 分离，按 section/resource 分页                           |

状态变更推荐流程：

```text
Client                                Server
  |  StatePatch(base_revision=41)       |
  |------------------------------------>|
  |  RESPONSE OK(new_revision=42)       |
  |<------------------------------------|
  |  EVENT StateChanged(revision=42)    |
  |<------------------------------------|
```

如果事件可能回送给发起者，Client 应按 revision 去重，而不是按 payload 相等判断。

## 14. 实现验收清单

- 能解析任意分块的帧、半帧、连续帧和前导噪声；
- 拒绝错误 magic、版本、kind、长度、CRC 和字段组合；
- 在读取 payload 前执行长度上限和溢出检查；
- 支持至少 4096 字节 payload 和 u32 `request_id`；
- 支持并发请求、乱序响应、穿插事件和请求超时；
- 对未知请求返回 `UNKNOWN_MESSAGE`；
- HID 正确忽略尾部 padding，BLE 正确遵守 MTU/流控；
- WebSocket 严格执行一条 binary message 一帧和 subprotocol；
- 代码和配置中不存在 Auth、加密 key、IV、签名或 `ENCRYPTED` 分支；
- CRC-32C 通过本文校验值和随附测试向量。

## 15. 测试向量

[protocol-v2-test-vectors.json](protocol-v2-test-vectors.json) 提供空 payload 的 Capabilities REQUEST，以及包含 protobuf `fixed64` nonce 的 Ping REQUEST。每个向量均给出 CRC 输入、数值结果、little-endian CRC 和完整帧十六进制，可用于固件、Web 和测试工具之间的交叉验证。
