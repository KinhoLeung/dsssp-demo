# DCP/1 设备控制协议设计说明书

状态：首发方案草案
协议名称：Device Control Protocol
简称：DCP/1
适用传输：USB HID、BLE GATT、WebSocket
payload 编码：Protocol Buffers 3
应用层认证与加密：无

本文同时定义两层内容：

- **DCP/1 通用协议**：不绑定操作系统、芯片和具体业务参数；
- **本产品首发 Profile**：Windows、Android、Web 上位机，BLE 首发，MVsB62 设备端使用 nanopb，频谱固定 256 点。

Profile 是实现范围，不改变线缆协议。以后增加 HID 或 WebSocket 时，复用相同的 Record、Service 和 protobuf 消息。

## 0. 先看这一页

DCP/1 将通信分成三件事：

1. 传输适配层负责交付一条完整 record；
2. 核心层负责请求、响应、通知和错误；
3. 业务服务负责设备实际功能。

```text
应用服务：Spectrum / Vendor ...
标准服务：Core / DeviceInfo / State / Stream
                    │
                    ▼
      DCP Record：请求、响应、通知
                    │
                    ▼
Record Transport：HID / BLE / WebSocket
```

通用 DCP 设备不需要实现本文全部功能。最小实现只有：

- HID、BLE 或 WebSocket 中至少一种传输；
- record 编解码和 CRC-32C；
- `Core.Hello`；
- 至少一个应用服务；
- REQUEST/RESPONSE；
- 超时、断连和资源上限处理。

以下能力在通用协议中均可选：

- State Service：动态参数、revision、状态订阅；
- Stream Service：日志、文件、波形等大数据；
- Spectrum Service：允许丢旧帧的实时频谱遥测；
- mutation 去重；
- 跨资源原子批处理。

本产品首发 Profile 不采用上述最小集合，而是明确实现：

- BLE RecordTransport；
- Core Service；
- DeviceInfo Service；
- State Service，用设备返回的分类、子分类和参数描述动态生成 UI；
- Spectrum Service，首发只公布 256 点 profile；
- 多设备 DeviceSession 管理，同一物理设备默认只保持一条首选连接。

Stream Service 首发不要求实现；频谱使用独立 Spectrum Service，不通过 Stream Service 发送。

## 1. 设计目标

### 1.1 目标

- 同一套业务协议可运行在 USB HID、BLE GATT 和 WebSocket 上；
- Windows、Android 和 Web 共用消息定义、状态码和测试向量；
- 各平台只实现自身可用的传输，不要求每个平台同时支持三种传输；
- 上位机完全根据设备返回的分类、资源和参数描述生成控制 UI；
- 同一上位机可以同时管理任意数量的不同设备；
- 支持多个并发请求以及乱序响应；
- 明确判断一次设备修改是否成功；
- 发生断线、超时、事件丢失或设备重启后可以恢复状态；
- 所有队列、record 和并发数量都有明确上限；
- 简单设备只实现简单功能，复杂功能通过独立服务增加。

### 1.2 非目标

DCP/1 不负责：

- 身份认证和访问控制；
- payload 加密、签名和重放保护；
- 设备发现和网络配网；
- 固件升级的具体业务流程；
- 像素级 UI 页面布局、主题和动画；
- 在 DCP/1 内兼容其他旧协议。

CRC-32C 只检测传输错误，不属于安全机制。

## 2. 角色和术语

| 名称          | 含义                                                          |
| ------------- | ------------------------------------------------------------- |
| Controller    | 发起连接并控制设备的一方，通常为 Web、桌面或移动端上位机      |
| Device        | 接受连接并执行操作的一方，通常为固件或设备代理                |
| Device UID    | 同一物理设备跨传输保持不变的、不透明字节标识，不是认证凭据    |
| DeviceSession | 上位机中某台物理设备的一条活动 DCP 会话                       |
| Segment       | HID report 或 BLE characteristic value 中的一小段 record 数据 |
| Record        | DCP 核心层处理的一条完整二进制记录                            |
| Service       | 一组相关功能，例如 Core、DeviceInfo、State                    |
| Operation     | Service 中的一个方法或通知                                    |
| Exchange      | 一次请求/响应交换，或一条数据流                               |
| Category      | UI 的一级业务分类，例如 Music、Mic、Main Output               |
| Resource      | Category 下可显示、可读写且具有独立 revision 的参数集合       |
| Parameter     | Resource 中一个带类型、约束、显示元数据和当前值的参数         |
| Revision      | Resource 每次成功修改后递增的版本号                           |

## 3. 总体分层

```text
┌────────────────────────────────────────────┐
│ Application Services                       │
│ Spectrum / Vendor ...                      │
├────────────────────────────────────────────┤
│ Standard Services                          │
│ DeviceInfo / State / optional Stream       │
├────────────────────────────────────────────┤
│ Core Service                               │
│ Hello / Ping / Cancel                      │
├────────────────────────────────────────────┤
│ DCP Record                                 │
│ REQUEST / RESPONSE / NOTIFY / STREAM       │
├──────────────────┬───────────┬─────────────┤
│ HID Segment      │ BLE Segment│ WebSocket  │
└──────────────────┴───────────┴─────────────┘
```

分层的边界是强制的：

- Transport 不解析 protobuf；
- Record 层不认识 volume、EQ 或 preset；
- Application Service 不处理 HID report、BLE MTU 或 WebSocket message；
- 通用协议不强制 State 和 Stream，但本产品首发必须实现 State。

## 4. Record Transport

核心层假设下层提供以下抽象：

```ts
interface RecordTransport {
  connect(): Promise<void>
  disconnect(): Promise<void>
  sendRecord(record: Uint8Array): Promise<void>
  onRecord(handler: (record: Uint8Array) => void): () => void
}
```

`sendRecord()` 接受一条完整 record，`onRecord()` 也只输出完整 record。半包、填充和底层分块全部由 Transport 处理。

### 4.1 WebSocket 映射

- WebSocket subprotocol 固定为 `dcp.1`；
- 只允许 binary message；
- 一个 binary message 恰好承载一条完整 DCP record；
- 不允许一个 message 拼接多条 record；
- 不允许把一条 DCP record 拆到多个 WebSocket message；
- WebSocket 自身的 fragmentation 由 WebSocket 栈处理，对 DCP 不可见；
- text message 使用关闭码 1003；
- 超过协商上限使用关闭码 1009；
- 持续收到畸形 record 可以使用关闭码 1002。

推荐地址：

```text
ws://<device-address>/dcp
```

部署方可以在 DCP 外部改用 `wss://`，但这不改变 DCP record。

### 4.2 HID/BLE Segment 格式

HID 和 BLE 使用相同的 2 字节 segment header：

```text
byte 0
  bit 7: START
  bit 6: END
  bit 5..0: SEQ

byte 1
  valid_length，后续有效数据的字节数

byte 2...
  record data
```

规则：

- 每个 HID report 或 BLE characteristic value 只放一个 segment；
- 一条 record 的第一个 segment 必须设置 START，且 `SEQ=0`；
- 后续 `SEQ` 按模 64 递增；
- 最后一个 segment 设置 END；
- START 和 END 可以同时设置，表示整条 record 只有一个 segment；
- 收到新的 START 时，尚未完成的旧 record 立即丢弃；
- SEQ 不连续时，丢弃当前 record，并忽略数据直到下一个 START；
- 同一方向上不同 record 的 segment 不得交错；
- `valid_length` 不得超过 transport unit 剩余容量，也不得超过 255；
- HID 未使用字节必须填 0，但不计入 `valid_length`；
- BLE characteristic value 长度应恰好为 `2 + valid_length`。

这种设计让错误在 Transport 层尽早暴露，不需要核心解析器扫描 magic。

### 4.3 HID 分段例子

假设 HID report payload 只有 8 字节，因此每个 segment 可以携带 6 字节 record 数据。

需要发送的 16 字节 record 为：

```text
01 00 00 00 02 00 00 00 78 56 34 12 17 CD 1D 72
```

拆成三个 HID report：

```text
Report 0: 80 06 01 00 00 00 02 00
          ^^ ^^ └──── 6 bytes ────┘
          │  └─ valid_length=6
          └──── START=1, END=0, SEQ=0

Report 1: 01 06 00 00 78 56 34 12
          ^^ ^^ └──── 6 bytes ────┘
          └──── START=0, END=0, SEQ=1

Report 2: 42 04 17 CD 1D 72 00 00
          ^^ ^^ └─ 4 valid bytes ┘
          │                         最后两个 00 是 HID padding
          └──── START=0, END=1, SEQ=2
```

如果 Report 1 丢失，接收端在 Report 2 发现“期望 SEQ=1，实际 SEQ=2”，立即丢弃 record，等待下一条 START。

### 4.4 BLE 映射

设备 profile 需要在 DCP 之外规定：

- Service UUID；
- Controller→Device RX Characteristic；
- Device→Controller TX Characteristic；
- Write、Write Without Response、Notify 或 Indicate 的使用方式。

建议：

- 控制请求优先使用带明确完成语义的 Write；
- 高频数据可以使用 Write Without Response，但必须服从平台发送额度；
- 普通状态通知使用 Notify；
- 必须可靠送达且无法通过状态快照恢复的告警可以使用 Indicate；
- segment 大小不得超过当前 ATT MTU 可承载的 characteristic value。

## 5. DCP Record 格式

### 5.1 总览

```text
offset  size  field
0       1     version
1       1     kind
2       2     service_id
4       2     operation_id
6       2     status
8       4     exchange_id
12      N     payload
12+N    4     crc32c
```

固定 header 为 12 字节，完整 record 长度为：

```text
16 + payload_length
```

record 不携带 payload length。WebSocket message 边界或 HID/BLE END segment 已经给出了完整 record 长度：

```text
payload_length = record_length - 16
```

### 5.2 字段定义

| 字段             | 规则                                                           |
| ---------------- | -------------------------------------------------------------- |
| `version`      | DCP/1 固定为`0x01`                                           |
| `kind`         | REQUEST、RESPONSE、NOTIFY、STREAM_DATA 或 STREAM_END           |
| `service_id`   | 服务编号，`0x0000` 为 Core Service                           |
| `operation_id` | 服务内部操作编号，0 保留                                       |
| `status`       | RESPONSE/STREAM_END 的结果，其他 kind 必须为 OK                |
| `exchange_id`  | 请求关联号、subscription ID 或 stream ID，具体规则由 kind 决定 |
| `payload`      | 由 service、operation、kind 和 status 共同确定 protobuf 类型   |
| `crc32c`       | header 和 payload 的 CRC-32C，little-endian 写入               |

多字节字段全部采用 little-endian。

### 5.3 kind

|     数值 | 名称        | 用途                            |
| -------: | ----------- | ------------------------------- |
| `0x00` | REQUEST     | 请求执行操作，必须得到 RESPONSE |
| `0x01` | RESPONSE    | 对 REQUEST 的唯一终态响应       |
| `0x02` | NOTIFY      | 单向通知，不允许响应            |
| `0x03` | STREAM_DATA | Stream Service 的数据块         |
| `0x04` | STREAM_END  | Stream 的最终结果               |

REQUEST/RESPONSE 规则：

- REQUEST 的 `exchange_id` 必须非 0，并且当前连接中唯一；
- RESPONSE 必须复制 REQUEST 的 service、operation 和 exchange ID；
- RESPONSE 可以乱序到达；
- 同一 REQUEST 只能产生一个 RESPONSE；
- 断连后 exchange ID 全部失效，不允许跨连接匹配。

NOTIFY 规则：

- 方向由操作注册表决定；
- 无订阅上下文时 `exchange_id=0`；
- 属于某个订阅时 `exchange_id=subscription_id`；
- 状态修改不得使用 NOTIFY，因为发送方无法知道修改是否成功。

STREAM 规则见第 14 章。

### 5.4 CRC-32C

采用 CRC-32C (Castagnoli)：

- normal polynomial：`0x1EDC6F41`；
- reflected polynomial：`0x82F63B78`；
- init：`0xFFFFFFFF`；
- refin/refout：true；
- xorout：`0xFFFFFFFF`；
- `"123456789"` 校验值：`0xE3069283`。

CRC 输入为 record 的 header 和 payload，不包含结尾 CRC 字段。CRC 结果按 little-endian 写入。

接收端必须先验证 record 长度和 CRC，再信任 service、operation、status 或 exchange ID。

### 5.5 完整十六进制例子

下面是一条无 payload 的 `Core.Ping` REQUEST：

在 protobuf 语义中，它等价于 `PingRequest { nonce: 0 }`；proto3 不编码默认值，因此 payload 为空。

```text
version      = 0x01
kind         = REQUEST (0x00)
service_id   = Core (0x0000)
operation_id = Ping (0x0002)
status       = OK (0x0000)
exchange_id  = 0x12345678
```

CRC 输入：

```text
01 00 00 00 02 00 00 00 78 56 34 12
```

CRC-32C：

```text
0x721DCD17
```

完整 record：

```text
01 00 00 00 02 00 00 00 78 56 34 12 17 CD 1D 72
```

## 6. Record 大小和内存边界

- 所有 DCP/1 实现必须能够接收至少 1024 字节的完整 record；
- Hello 之前不得发送超过 1024 字节的 record；
- Hello 后以对方公布的 `max_rx_record_bytes` 为准；
- 该上限包含 header、payload 和 CRC；
- 接收端组装 HID/BLE segment 时必须增量检查上限；
- 超过上限时立即丢弃当前 record，不得继续增长缓冲区；
- WebSocket 收到超限 message 时关闭为 1009。

普通 RPC 不应传输超大对象。大状态使用业务分页，大文件或连续数据使用 Stream Service。

## 7. Service 和 Operation

### 7.1 编号空间

| Service ID             | 用途                       |
| ---------------------- | -------------------------- |
| `0x0000`             | Core Service               |
| `0x0001`             | State Service，可选        |
| `0x0002`             | Stream Service，可选       |
| `0x0003`             | DeviceInfo Service         |
| `0x0004`–`0x00FF` | DCP 标准服务保留           |
| `0x0100`–`0x7FFF` | 产品应用服务               |
| `0x8000`–`0xEFFF` | 厂商私有服务               |
| `0xF000`–`0xFFFF` | 实验服务，不得用于正式发布 |

每个 Service 独立分配 operation ID。`operation_id=0` 保留。

### 7.2 Operation 注册表

每个操作必须登记：

```text
service_id
operation_id
name
allowed kind
allowed direction
request payload type
success response payload type
whether idempotent
possible status codes
minimum service version
```

例如：

| Service | Operation     | Kind    | Request              | Response              | 幂等                 |
| ------- | ------------- | ------- | -------------------- | --------------------- | -------------------- |
| Core    | Hello         | REQUEST | `HelloRequest`     | `HelloResponse`     | 是                   |
| Core    | Ping          | REQUEST | `PingRequest`      | `PingResponse`      | 是                   |
| Audio   | SetVolume     | REQUEST | `SetVolumeRequest` | `SetVolumeResponse` | 取决于 mutation 去重 |
| Audio   | VolumeChanged | NOTIFY  | —                   | —                    | —                   |

已发布的 service/operation 组合不得改义或复用。

## 8. payload 编码

payload 使用 protobuf 3 二进制编码。

- 空 protobuf 消息编码为 0 字节；
- 不在 payload 前增加类型名或 JSON 标签；
- payload 类型由 `(kind, service_id, operation_id, status)` 决定；
- protobuf 字段名称使用 `snake_case`；
- 已发布字段号不得复用；
- 删除字段必须通过 `reserved` 保留编号和名称；
- 设备端推荐生成 `LITE_RUNTIME` 或等价轻量代码。

整数单位应在 schema 中明确，例如：

```text
volume_tenth_db = -125  表示 -12.5 dB
delay_us         = 2500  表示 2.5 ms
frequency_hz     = 1000  表示 1 kHz
```

对需要完全确定结果的控制参数，推荐使用带单位的整数，避免不同平台浮点舍入差异。波形、滤波器系数等天然浮点数据仍可以使用 float/double。

## 9. Core Service

Core Service ID 为 `0x0000`。

| Operation |         ID | 说明               |
| --------- | ---------: | ------------------ |
| Hello     | `0x0001` | 建立会话并交换能力 |
| Ping      | `0x0002` | 心跳和往返测试     |
| Cancel    | `0x0003` | 尝试取消未完成请求 |

### 9.1 Hello

连接后第一条 REQUEST 必须是 `Core.Hello`。它不是身份认证，也不交换密钥。

示例定义：

```protobuf
message HelloRequest {
  uint32 max_protocol_minor = 1;
  uint32 max_rx_record_bytes = 2;
  uint32 max_in_flight_calls = 3;
  string client_name = 4;
  // BCP 47，例如 zh-CN；为空表示不指定。
  string preferred_locale = 5;
}

message ServiceDescriptor {
  uint32 service_id = 1;
  uint32 major = 2;
  uint32 minor = 3;
}

message HelloResponse {
  uint32 selected_protocol_minor = 1;
  uint32 max_rx_record_bytes = 2;
  uint32 max_in_flight_calls = 3;
  uint32 keepalive_ms = 4;

  string server_name = 5;
  string server_version = 6;
  fixed64 connection_id = 7;
  fixed64 boot_id = 8;
  fixed64 schema_id = 9;

  repeated ServiceDescriptor services = 10;
  repeated uint32 features = 11;
  uint32 mutation_retention_ms = 12;
}
```

首批 feature ID：

| ID | 名称                            | 含义                                          |
| -: | ------------------------------- | --------------------------------------------- |
|  1 | `MUTATION_DEDUPLICATION`      | 支持在有限时间内按 mutation ID 返回原执行结果 |
|  2 | `ATOMIC_MULTI_RESOURCE_BATCH` | 支持多个 Resource 的原子批处理                |
|  3 | `STREAM_RESUME`               | Stream 可以从已确认 offset 继续               |

未知 feature ID 必须忽略。未声明 feature 时，Controller 不得依赖该行为。声明 `MUTATION_DEDUPLICATION` 时，`mutation_retention_ms` 必须大于 0；它表示 Device 承诺保留去重结果的最短时间。

逻辑交互示例，JSON 仅用于阅读，线上仍为 protobuf：

```text
Controller → Device

Core.Hello REQUEST, exchange_id=1
{
  "maxProtocolMinor": 0,
  "maxRxRecordBytes": 65536,
  "maxInFlightCalls": 32,
  "clientName": "DCP Flutter HMI",
  "preferredLocale": "zh-CN"
}

Device → Controller

Core.Hello RESPONSE, exchange_id=1, status=OK
{
  "selectedProtocolMinor": 0,
  "maxRxRecordBytes": 8192,
  "maxInFlightCalls": 4,
  "keepaliveMs": 5000,
  "serverName": "DSP Controller",
  "serverVersion": "1.4.2",
  "connectionId": "9137",
  "bootId": "52",
  "schemaId": "108",
  "services": [
    { "serviceId": 0, "major": 1, "minor": 0 },
    { "serviceId": 1, "major": 1, "minor": 1 },
    { "serviceId": 3, "major": 1, "minor": 0 },
    { "serviceId": 257, "major": 1, "minor": 0 }
  ]
}
```

协商后：

- Controller 发给 Device 的 record 不得超过 8192 字节；
- Device 发给 Controller 的 record 不得超过 65536 字节；
- Controller 最多同时保持 4 个未完成调用；
- Controller 发现 `schema_id` 变化时重新读取 schema；
- Controller 发现 `boot_id` 变化时丢弃之前缓存的 revision 和订阅。

Device 应尽量按 `preferred_locale` 返回本地化的 `display_name`；不支持该语言时使用设备默认语言。稳定的 `key` 不得随语言变化，Controller 不能把显示文字当作参数标识。

HelloResponse 必须能够放入 1024 字节基线 record。如果服务列表太大，应只返回摘要，再通过独立分页方法读取完整列表。

### 9.2 会话状态

```text
DISCONNECTED
    │ transport connected
    ▼
NEGOTIATING
    │ Hello success
    ▼
READY
    │ disconnect / fatal error
    ▼
DISCONNECTED
```

NEGOTIATING 状态只接受 Core.Hello。其他可解析请求返回 `FAILED_PRECONDITION`。

### 9.3 Ping

```protobuf
message PingRequest {
  fixed64 nonce = 1;
}

message PingResponse {
  fixed64 nonce = 1;
}
```

Device 必须原样复制 nonce。

当 `keepalive_ms > 0` 且一个周期内没有其他有效 record 时，Controller 发送 Ping。连续两个周期没有收到任何有效 record，Controller 应认为连接失效。

### 9.4 Cancel

```protobuf
message CancelRequest {
  uint32 target_exchange_id = 1;
}
```

Cancel 是尽力而为：

- 如果目标尚未执行，Device 可以取消；
- 如果正在执行，Device 可以请求处理器停止；
- 如果已经完成，Cancel 返回 `FAILED_PRECONDITION`；
- 原请求最终仍然必须进入一个终态，不允许永久悬空。

## 10. DeviceInfo Service

DeviceInfo Service ID 为 `0x0003`，Service 版本从 `1.0` 开始。本产品首发必须实现它。

| Operation     |         ID | Kind             | 方向                 |
| ------------- | ---------: | ---------------- | -------------------- |
| GetDeviceInfo | `0x0001` | REQUEST/RESPONSE | Controller → Device |

```protobuf
enum DeviceUidSource {
  DEVICE_UID_SOURCE_UNSPECIFIED = 0;
  DEVICE_UID_SOURCE_CHIP_EFUSE = 1;
  DEVICE_UID_SOURCE_FLASH = 2;
  DEVICE_UID_SOURCE_PROVISIONED = 3;
}

message GetDeviceInfoRequest {}

message GetDeviceInfoResponse {
  // 不透明稳定字节串。不得按整数解释，也不得用于认证。
  bytes device_uid = 1;
  DeviceUidSource uid_source = 2;

  // 同一产品体系内稳定分配；不能使用会随版本变化的字符串代替。
  fixed32 vendor_id = 3;
  string model_id = 4;
  string display_name = 5;
  string hardware_revision = 6;
  string firmware_version = 7;
}
```

通用规则：

- 同一物理设备通过 BLE、HID 或 WebSocket 返回的 `device_uid` 必须相同；
- UID 必须跨重启、恢复出厂设置和固件升级保持不变；
- Device 不得每次启动随机生成 UID；
- `device_uid` 是标识符，不是秘密、签名或设备真伪证明；
- Controller 使用 `(vendor_id, device_uid)` 作为物理设备主键，字段按原始字节比较；
- `display_name` 可由设备或用户修改，不能用于去重；
- UID 无法读取时，GetDeviceInfo 返回 `UNAVAILABLE`，不得用当前 BLE 地址冒充稳定 UID。

### 10.1 MVsB62 UID 选择

本产品按以下顺序产生 UID：

1. 读取 eFuse 地址 6、7、2、3、4、5 的 6 个字节；既非全 `00` 也非全 `FF` 时，直接作为 `device_uid`，`uid_source=CHIP_EFUSE`；
2. eFuse 无效时，调用 `SpiFlashReadUniqueIDWpr()` 读取完整 16 字节 Flash UID；既非全 `00` 也非全 `FF` 时使用它，`uid_source=FLASH`；
3. 两者都无效时，使用生产阶段写入并持久保存的稳定 UID，`uid_source=PROVISIONED`；如果没有这种 UID，则返回 `UNAVAILABLE`。

首选 eFuse 的原因是它绑定 MVsB62 芯片，替换外部 SPI Flash 后仍能识别为同一块设备。Flash UID 绑定外部 Flash，替换 Flash 后上位机会把它视为一台新设备，所以只作为后备。

SDK 会使用同一组 eFuse 字节生成默认蓝牙地址，并在 eFuse 为空时由 16 字节 Flash UID 派生 6 字节地址；但是产品配置可以覆盖蓝牙地址。因此，协议必须读取原始 eFuse/Flash UID，不能把当前 BT/BLE 地址作为 `device_uid`。

本产品的 nanopb 生成配置将 `device_uid` 最大长度限制为 16 字节。Controller 仍按 protobuf `bytes` 处理，不补零、不转十六进制整数，也不假设长度永远是 6。

## 11. RPC 状态和错误

### 11.1 状态码

|       数值 | 名称                    | 含义                       |
| ---------: | ----------------------- | -------------------------- |
| `0x0000` | `OK`                  | 成功                       |
| `0x0001` | `CANCELLED`           | 操作已取消                 |
| `0x0002` | `UNKNOWN_SERVICE`     | 不存在该 service           |
| `0x0003` | `UNKNOWN_OPERATION`   | service 不支持该 operation |
| `0x0004` | `MALFORMED_PAYLOAD`   | protobuf 无法解析          |
| `0x0005` | `INVALID_ARGUMENT`    | 字段或字段组合无效         |
| `0x0006` | `OUT_OF_RANGE`        | 数值超出允许范围           |
| `0x0007` | `FAILED_PRECONDITION` | 当前状态不允许执行         |
| `0x0008` | `CONFLICT`            | revision 或资源发生冲突    |
| `0x0009` | `BUSY`                | Device 暂时忙，可稍后重试  |
| `0x000A` | `RESOURCE_EXHAUSTED`  | 队列、内存或其他资源不足   |
| `0x000B` | `DEADLINE_EXCEEDED`   | Device 内部执行超时        |
| `0x000C` | `UNAVAILABLE`         | 依赖能力当前不可用         |
| `0x00FE` | `PROTOCOL_ERROR`      | 可关联到请求的协议规则错误 |
| `0x00FF` | `INTERNAL`            | 未分类内部错误             |

状态表不包含认证或权限相关错误。

### 11.2 ErrorDetail

非 OK RESPONSE 的 payload 可以为空，也可以使用：

```protobuf
message FieldViolation {
  string field = 1;
  string description = 2;
}

message ErrorDetail {
  string debug_message = 1;
  repeated FieldViolation field_violations = 2;
  uint32 retry_after_ms = 3;
  optional fixed64 current_revision = 4;
}
```

`debug_message` 用于开发诊断，不是稳定 API，也不应直接作为最终用户文案。UI 根据 status 和字段编号进行本地化。

### 11.3 错误处理顺序

Device 收到 REQUEST 后依次处理：

1. record 长度和 CRC；
2. version 和 kind；
3. service 是否存在；
4. operation 是否存在；
5. protobuf 是否能解码；
6. 字段和业务状态是否合法；
7. 资源是否足够；
8. 执行并返回终态 RESPONSE。

CRC 失败时不能信任 exchange ID，因此静默丢弃，不发送 RESPONSE。

## 12. 完整业务调用例子：设置音量

假设 Audio Service：

```text
service_id   = 0x0100
operation_id = 0x0001  SetVolume
```

protobuf：

```protobuf
message SetVolumeRequest {
  uint32 channel_id = 1;
  sint32 volume_tenth_db = 2;
  fixed64 mutation_id = 3;
}

message SetVolumeResponse {
  fixed64 revision = 1;
  sint32 applied_volume_tenth_db = 2;
}
```

### 12.1 成功流程

Controller 希望把通道 1 设置为 -12.5 dB：

```text
Controller                                        Device
    |                                                |
    | REQUEST                                        |
    | service=Audio, operation=SetVolume             |
    | exchange_id=42                                 |
    | channel=1, volume=-125, mutation_id=9001       |
    |----------------------------------------------->|
    |                                                | 校验范围
    |                                                | 写入 DSP
    |                                                | revision 17→18
    | RESPONSE, exchange_id=42, status=OK            |
    | revision=18, applied_volume=-125               |
    |<-----------------------------------------------|
```

Device 返回实际应用值很重要。例如硬件只支持 0.5 dB 步进，Controller 请求 -12.3 dB 时，Device 可以归一化并返回 -12.5 dB，而不是让 UI 保留一个设备实际上没有使用的数值。

### 12.2 参数越界

Controller 请求 +20.0 dB，但设备最大值为 +6.0 dB：

```text
RESPONSE
status = OUT_OF_RANGE

ErrorDetail {
  field_violations: [{
    field: "volume_tenth_db",
    description: "allowed range is -800..60"
  }]
}
```

Device 不得静默限幅为 +6.0 dB，除非该 operation 的公开定义明确规定“总是自动限幅”。默认行为应是拒绝越界输入。

### 12.3 超时和重试

如果 Controller 没收到 exchange 42 的 RESPONSE：

1. 本地将 exchange 42 标记为超时；
2. 不再接受迟到的 exchange 42 RESPONSE；
3. 如果 Device 声明支持 mutation 去重，可以使用新的 exchange ID、相同 mutation ID 重试；
4. Device 如果已经执行过 mutation 9001，直接返回之前结果，不重复写入；
5. 不支持 mutation 去重时，非幂等操作不得自动重试。

```text
第一次：exchange=42, mutation=9001 → 已执行，但响应丢失
重试：  exchange=43, mutation=9001 → 返回第一次结果，不重复执行
```

## 13. State Service（本产品首发必选）

State Service ID 为 `0x0001`。它让设备描述“有哪些页面层级、每组有哪些参数、参数如何显示和校验”，Flutter 上位机不需要为每个设备型号硬编码页面。

State Service 描述的是语义 UI，不是像素 UI。设备决定分类、层级、参数类型、范围、选项和排序；上位机仍决定颜色、间距、响应式布局和平台交互方式。

### 13.1 Operation

| Operation          |         ID | Kind             | 说明                         |
| ------------------ | ---------: | ---------------- | ---------------------------- |
| ListCategories     | `0x0001` | REQUEST/RESPONSE | 读取设备提供的一级业务分类   |
| ListResources      | `0x0002` | REQUEST/RESPONSE | 分页读取分类或子分类下的资源 |
| GetParameterSchema | `0x0003` | REQUEST/RESPONSE | 分页读取一个资源的参数描述   |
| GetSnapshot        | `0x0004` | REQUEST/RESPONSE | 读取一个资源的当前值         |
| ApplyPatch         | `0x0005` | REQUEST/RESPONSE | 原子修改一个资源             |
| Subscribe          | `0x0006` | REQUEST/RESPONSE | 订阅资源变化                 |
| Unsubscribe        | `0x0007` | REQUEST/RESPONSE | 取消订阅                     |
| StateChanged       | `0x8001` | NOTIFY           | 推送参数变化                 |

### 13.2 一级分类和资源树

首发定义以下稳定的一级 `category_id`。Device 只返回自身实际存在的分类，Flutter 按 `order` 显示，不得假设九类一定全部出现。

| category_id | 稳定 key        | 默认显示名  |
| ----------: | --------------- | ----------- |
|           1 | `system`      | System      |
|           2 | `music`       | Music       |
|           3 | `mic`         | Mic         |
|           4 | `reverb`      | Reverb      |
|           5 | `echo`        | Echo        |
|           6 | `main_output` | Main Output |
|           7 | `sub_output`  | Sub Output  |
|           8 | `center`      | Center      |
|           9 | `surround`    | Surround    |

```protobuf
message CategoryDescriptor {
  uint32 category_id = 1;
  string key = 2;
  string display_name = 3;
  uint32 order = 4;
}

message ListCategoriesRequest {}

message ListCategoriesResponse {
  fixed64 schema_id = 1;
  repeated CategoryDescriptor categories = 2;
}

message ResourceDescriptor {
  uint32 resource_id = 1;
  uint32 category_id = 2;

  // 0 表示分类下的根资源；非 0 表示子分类或子资源。
  uint32 parent_resource_id = 3;
  string key = 4;
  string display_name = 5;
  uint32 order = 6;
  fixed64 resource_schema_id = 7;
  bool has_children = 8;
  bool has_parameters = 9;
}

message ListResourcesRequest {
  uint32 category_id = 1;
  uint32 parent_resource_id = 2;
  uint32 cursor = 3;
  uint32 max_items = 4;
}

message ListResourcesResponse {
  fixed64 schema_id = 1;
  repeated ResourceDescriptor resources = 2;
  // 0 表示读取完成；否则原样用于下一次请求。
  uint32 next_cursor = 3;
}
```

`resource_id`、`parameter_id` 和各级 `key` 在同一 `schema_id` 内保持稳定。显示名可以按 Hello 的 `preferred_locale` 本地化，但 `key` 不能翻译。

分页期间如果 Device 的全局 `schema_id` 改变，返回 `CONFLICT`；Controller 清除本次结果，从 `cursor=0` 重新读取。Device 必须限制并校验 `max_items`，不能因 Controller 提交超大值而分配无界内存。

### 13.3 参数描述

Schema 是低频信息，包含类型、范围、选项和显示提示。State 是高频信息，只包含 ID、revision 和当前值。两者分开后，设备不需要在每次读状态时重复发送 min/max/step。

```protobuf
enum ParameterType {
  PARAMETER_TYPE_UNSPECIFIED = 0;
  PARAMETER_TYPE_BOOL = 1;
  PARAMETER_TYPE_INT = 2;
  PARAMETER_TYPE_FLOAT = 3;
  PARAMETER_TYPE_STRING = 4;
  PARAMETER_TYPE_ENUM = 5;
  PARAMETER_TYPE_BYTES = 6;
}

enum UiControlHint {
  UI_CONTROL_HINT_AUTO = 0;
  UI_CONTROL_HINT_SWITCH = 1;
  UI_CONTROL_HINT_SLIDER = 2;
  UI_CONTROL_HINT_NUMBER = 3;
  UI_CONTROL_HINT_SELECT = 4;
  UI_CONTROL_HINT_TEXT = 5;
  UI_CONTROL_HINT_READ_ONLY_TEXT = 6;
}

message ScalarValue {
  oneof value {
    bool bool_value = 1;
    sint64 int_value = 2;
    double float_value = 3;
    string string_value = 4;
    sint64 enum_value = 5;
    bytes bytes_value = 6;
  }
}

message EnumOption {
  sint64 value = 1;
  string key = 2;
  string display_name = 3;
  uint32 order = 4;
}

message ParameterDescriptor {
  uint32 parameter_id = 1;
  string key = 2;
  string display_name = 3;
  string description = 4;
  ParameterType type = 5;
  string unit = 6;
  bool readable = 7;
  bool writable = 8;
  uint32 order = 9;
  UiControlHint control_hint = 10;

  // message 字段本身具有 presence；未携带表示该约束不存在。
  ScalarValue default_value = 11;
  ScalarValue minimum = 12;
  ScalarValue maximum = 13;
  ScalarValue step = 14;
  repeated EnumOption enum_options = 15;

  // 仅影响显示，不改变数值单位或校验规则。
  uint32 decimal_places = 16;
}

message GetParameterSchemaRequest {
  uint32 resource_id = 1;
  fixed64 resource_schema_id = 2;
  uint32 cursor = 3;
  uint32 max_items = 4;
}

message GetParameterSchemaResponse {
  fixed64 schema_id = 1;
  fixed64 resource_schema_id = 2;
  repeated ParameterDescriptor parameters = 3;
  uint32 next_cursor = 4;
}
```

规则：

- `ParameterType` 必须与 `ScalarValue.oneof` 分支一致；
- BOOL、STRING、BYTES 不得携带数值范围；
- ENUM 必须提供至少一个 `enum_options`，当前值必须来自选项表；
- INT/FLOAT 的 minimum、maximum、step 必须使用相同数值类型；
- Device 是最终校验者，Controller 的 UI 限制不能代替设备端范围检查；
- 未知 `control_hint` 按 AUTO 处理；Controller 根据 type 选择安全的默认控件；
- `decimal_places` 只决定格式，例如整数 `-125`、unit=`dB`、decimal_places=1 显示为 `-12.5 dB`。线上值和范围仍全部使用 `-125` 这个整数，避免浮点舍入不一致。

Controller 的 schema 缓存键至少包含 `(vendor_id, device_uid, schema_id, preferred_locale)`。当 `schema_id` 不变时可以直接复用描述；变化后必须重新读取所有分类、资源和参数 schema。

### 13.4 Snapshot 和 Patch

```protobuf
message ParameterValue {
  uint32 parameter_id = 1;
  ScalarValue value = 2;
}

message GetSnapshotRequest {
  uint32 resource_id = 1;
}

message ResourceSnapshot {
  uint32 resource_id = 1;
  fixed64 resource_schema_id = 2;
  fixed64 revision = 3;
  repeated ParameterValue values = 4;
}

message ResourcePatch {
  uint32 resource_id = 1;
  optional fixed64 expected_revision = 2;
  fixed64 mutation_id = 3;
  repeated ParameterValue changes = 4;
}

message ApplyPatchResponse {
  fixed64 new_revision = 1;
  repeated ParameterValue applied_values = 2;
}
```

同一个 ResourcePatch 中的 changes 必须原子处理：先校验全部字段，任意字段失败则一个都不写；全部成功才写入，revision 只增加一次。重复 parameter ID、未知参数、只读参数、类型错误和越界都必须拒绝整个 Patch。

`expected_revision` 用于避免多个 Controller 静默覆盖。例如 A、B 都读取 revision 41；B 先修改成功得到 42；A 再提交 `expected_revision=41` 时收到 `CONFLICT` 和 current_revision 42。A 重新读取后由用户决定合并还是覆盖。

### 13.5 动态页面例子

假设一台设备返回：

```text
Category 2: music / Music
  Resource 200: music.input_1 / Input 1
    Parameter 1: mute       BOOL  SWITCH
    Parameter 2: volume     INT   SLIDER  -800..100, step=5, decimal_places=1, unit=dB
    Parameter 3: input_mode ENUM  SELECT  [analog, bluetooth, usb]

Category 3: mic / Mic
  Resource 300: mic.channel_1 / Mic 1
  Resource 301: mic.channel_2 / Mic 2
```

Flutter 的生成顺序是：

1. ListCategories 建立一级导航；
2. 对当前分类调用 ListResources，递归读取子分类；
3. 对可显示资源调用 GetParameterSchema；
4. 用 ParameterDescriptor 选择控件、配置范围和选项；
5. 调用 GetSnapshot 填入当前值，页面准备好后再显示；
6. ApplyPatch 写参数，Subscribe 接收其他来源导致的变化。

另一型号如果只有一个 Mic、没有 Center，只返回对应资源即可；Flutter 不需要新增页面代码。

### 13.6 订阅、通知和丢失恢复

```protobuf
message SubscribeRequest {
  repeated uint32 resource_ids = 1;
  bool include_initial_snapshot = 2;
}

message SubscribeResponse {
  uint32 subscription_id = 1;
}

message UnsubscribeRequest {
  uint32 subscription_id = 1;
}

message UnsubscribeResponse {}

message StateChangedNotification {
  fixed64 event_sequence = 1;
  uint32 resource_id = 2;
  fixed64 revision = 3;
  uint32 origin_exchange_id = 4;
  repeated ParameterValue changes = 5;
}
```

subscription ID 放在 NOTIFY record 的 `exchange_id` 中。`event_sequence` 在一个订阅内单调递增；`origin_exchange_id` 说明变化是否由本连接的某次请求引起。

如果 Controller 依次收到 sequence 101、102、105，说明中间通知丢失或被合并。Controller 不补猜 103、104，直接对受影响资源重新 GetSnapshot。断线后所有订阅失效，重连必须重新订阅。

## 14. Stream Service（可选）

普通 RPC 适合小型 protobuf，不适合：

- 大型日志；
- 文件；
- 波形或测量数据；
- 大配置包；
- 长时间连续数据。

这些数据使用 Stream Service，不使用通用 RPC 分片。

### 14.1 打开 Stream

```protobuf
enum StreamDirection {
  STREAM_DIRECTION_UPLOAD = 0;
  STREAM_DIRECTION_DOWNLOAD = 1;
}

message OpenStreamRequest {
  StreamDirection direction = 1;
  string content_type = 2;
  optional fixed64 total_size = 3;
  optional fixed64 resume_offset = 4;
}

message OpenStreamResponse {
  uint32 stream_id = 1;
  uint32 max_chunk_bytes = 2;
  uint32 initial_credit_bytes = 3;
}
```

### 14.2 数据 record

STREAM_DATA 的 `exchange_id=stream_id`：

```protobuf
message StreamChunk {
  fixed64 offset = 1;
  bytes data = 2;
}
```

接收方通过 credit 告诉发送方还能接收多少字节。发送方不得超过可用 credit，避免慢设备被大数据淹没。

### 14.3 结束

STREAM_END：

```protobuf
message StreamEnd {
  fixed64 total_size = 1;
  fixed32 total_crc32c = 2;
}
```

每条 record 自己有 CRC，`total_crc32c` 再验证整个对象。失败时 STREAM_END 使用非 OK status。

示例：

```text
OpenStream REQUEST
OpenStream RESPONSE stream_id=9, max_chunk=1024, credit=4096

STREAM_DATA id=9 offset=0    length=1024
STREAM_DATA id=9 offset=1024 length=1024
STREAM_DATA id=9 offset=2048 length=1024

WindowUpdate credit=3072

STREAM_DATA id=9 offset=3072 length=1024
STREAM_END  id=9 status=OK total_size=4096
```

不需要大数据的设备完全不实现 Stream Service，也不在 Hello 服务列表中声明它。

## 15. Spectrum Service（通用可选，本产品首发必选）

Spectrum Service 用于向 Controller 持续发送设备计算出的实时频谱。它是独立的应用服务，不依赖 State Service 或 Stream Service。

本设计选择 `NOTIFY`，而不是 `STREAM_DATA`，因为实时频谱和文件传输的可靠性目标不同：

| 数据类型                 | 主要目标           | 丢失后的处理     |
| ------------------------ | ------------------ | ---------------- |
| 文件、固件、完整测量结果 | 每个字节都必须到达 | 重传或失败       |
| 实时频谱                 | 尽快显示最新结果   | 丢弃旧帧，不补发 |

频谱的一帧在业务层始终是一条完整的 `SpectrumFrame`。WebSocket 直接发送一条 binary message；HID/BLE 由 RecordTransport 自动分段和重组。Spectrum Service 不感知 MTU、HID report 大小或 segment 数量。

### 15.1 Service 和 Operation

本项目为 Spectrum Service 分配应用 Service ID `0x0101`，Service 版本从 `1.0` 开始。如果其他产品的应用编号表已经占用该编号，可以整体更换 Service ID，但 operation ID 和语义保持不变。

| Operation       |         ID | Kind             | 方向                 | 说明               |
| --------------- | ---------: | ---------------- | -------------------- | ------------------ |
| GetCapabilities | `0x0001` | REQUEST/RESPONSE | Controller → Device | 查询频谱源和配置   |
| Subscribe       | `0x0002` | REQUEST/RESPONSE | Controller → Device | 建立或更新实时订阅 |
| Unsubscribe     | `0x0003` | REQUEST/RESPONSE | Controller → Device | 取消订阅           |
| Frame           | `0x8001` | NOTIFY           | Device → Controller | 发送一帧频谱       |

Device 支持该服务时，`Core.HelloResponse.services` 必须包含：

```text
service_id = 0x0101
major      = 1
minor      = 0
```

### 15.2 频谱能力和频率轴

频率坐标不是每帧数据的一部分。Controller 读取一次 profile，计算并缓存各点的频率；每个实时帧只发送增益数组。

```protobuf
enum SpectrumAxis {
  SPECTRUM_AXIS_UNSPECIFIED = 0;
  SPECTRUM_AXIS_LINEAR = 1;
  SPECTRUM_AXIS_LOGARITHMIC = 2;
  SPECTRUM_AXIS_EXPLICIT = 3;
}

message SpectrumProfile {
  uint32 profile_id = 1;
  uint32 bin_count = 2;
  SpectrumAxis axis = 3;

  // LINEAR：第一个频率点和相邻点间距。
  // LOGARITHMIC：第一个和最后一个频率点。
  uint32 first_frequency_millihz = 4;
  uint32 last_frequency_millihz = 5;
  uint32 bin_width_millihz = 6;

  // 仅 EXPLICIT 使用，数量必须等于 bin_count。
  repeated uint32 center_frequency_millihz = 7 [packed = true];

  // 当前连接上该 profile 可提供的最高刷新率。
  uint32 max_frame_rate_millihz = 8;
}

message SpectrumSource {
  uint32 source_id = 1;
  string name = 2;
  repeated uint32 profile_ids = 3 [packed = true];
}

message GetSpectrumCapabilitiesRequest {}

message GetSpectrumCapabilitiesResponse {
  repeated SpectrumSource sources = 1;
  repeated SpectrumProfile profiles = 2;
  uint32 max_subscriptions = 3;
}
```

`millihz` 表示千分之一 Hz，`frame_rate_millihz` 表示千分之一帧每秒。例如：

```text
20 Hz       = 20_000 millihz
46.875 Hz   = 46_875 millihz
15 FPS      = 15_000 frame_rate_millihz
```

不同频率轴的第 `i` 个点按以下规则解释，其中 `0 <= i < bin_count`：

```text
LINEAR:
  f[i] = first_frequency + i × bin_width

LOGARITHMIC:
  f[i] = first_frequency ×
         (last_frequency / first_frequency) ^ (i / (bin_count - 1))

EXPLICIT:
  f[i] = center_frequency[i]
```

LINEAR 的 `last_frequency_millihz` 可以用于校验，并应等于 `first + (bin_count - 1) × bin_width`。LOGARITHMIC 要求 `bin_count >= 2` 且首末频率都大于 0。EXPLICIT 的中心频率必须严格递增。

`profile_id` 在 `Core.HelloResponse.schema_id` 不变期间保持相同含义。`schema_id` 变化后，Controller 必须清除 profile 和频率坐标缓存并重新调用 GetCapabilities。

如果 128、256、512 点的位置在产品中已经完全固定，仍然使用上述结构公布一次定义；不能只根据点数猜测频率位置。这样以后改变采样率、显示范围或对数分组时，不会静默画错横坐标。

本产品首发只公布一个 `bin_count=256` 的 profile。协议结构仍保留 profile 协商，但首发 Device 不需要实现 128/512 点重采样；带宽不足时优先降低刷新率。频率轴、首末频率和间隔仍由 GetCapabilities 返回，Flutter 不能仅凭“256 点”自行猜横坐标。

### 15.3 订阅协商

Controller 按优先级提交自己可以接受的 profile。Device 根据当前传输带宽、Controller 在 Hello 中公布的 `max_rx_record_bytes`、设备负载和频谱源能力选择最终配置。

```protobuf
message SubscribeSpectrumRequest {
  uint32 source_id = 1;

  // 按偏好从高到低排列；为空表示任意 profile 都可以。
  repeated uint32 preferred_profile_ids = 2 [packed = true];

  // 期望刷新率；0 表示由 Device 选择默认值。
  uint32 preferred_frame_rate_millihz = 3;
}

message SubscribeSpectrumResponse {
  uint32 subscription_id = 1;
  uint32 selected_profile_id = 2;
  uint32 actual_frame_rate_millihz = 3;

  // v1 固定使用 uint8 增益编码：
  // gain_millidb = gain_floor_millidb + sample × gain_step_millidb
  sint32 gain_floor_millidb = 4;
  uint32 gain_step_millidb = 5;
}
```

本版本只定义无符号 8 位定点增益，避免 `float` 和 protobuf repeated 数值带来的体积与解码开销。例如：

```text
gain_floor_millidb = -120000   (-120 dB)
gain_step_millidb  = 500       (0.5 dB)
sample             = 200

实际增益 = -120000 + 200 × 500 = -20000 millidb = -20 dB
```

一个连接内，同一 `source_id` 最多有一个订阅。再次调用 Subscribe 是幂等的“创建或更新”：Device 更新该频谱源的配置，并返回同一个 `subscription_id`。这使 Subscribe RESPONSE 丢失后可以安全重试，不会意外创建多个后台采集任务。更新必须是原子的；Subscribe 返回非 OK 时，原订阅和原配置继续有效。

Device 可以选择更低的刷新率，但所选 profile 必须来自 `preferred_profile_ids`；列表为空时可以选择该 source 支持的任意 profile。通用实现可以通过选择其他 profile 改变点数，本产品首发只选择 256 点 profile。没有任何可用配置时返回 `UNAVAILABLE`，不得返回请求列表之外的 profile。

### 15.4 频谱帧

```protobuf
message SpectrumFrame {
  // 从 1 开始，每产生一个待发送帧就递增，按 uint32 回绕。
  uint32 sequence = 1;

  // 从当前 boot_id 对应的设备启动时刻开始计时；0 表示不提供。
  fixed64 capture_time_us = 2;

  // 长度必须严格等于所选 profile 的 bin_count。
  bytes gain_u8 = 3;

  // bit 0: DISCONTINUITY，采集管线刚刚重启或重新配置。
  uint32 flags = 4;
}
```

Frame record 固定使用：

```text
kind         = NOTIFY
service_id   = 0x0101
operation_id = 0x8001
status       = OK
exchange_id  = subscription_id
payload      = SpectrumFrame
```

`subscription_id` 已经在 DCP header 的 `exchange_id` 中，因此 payload 不重复携带。Controller 必须先用 subscription 找到已协商的 profile 和增益刻度，然后才能解释 `gain_u8`。

`sequence` 在每一个配置后的逻辑采样时刻递增，即使该帧后来因为发送队列繁忙而被覆盖。Controller 发现序号间隙只记录丢帧统计，不请求补发，也不重新读取历史频谱。

### 15.5 取消订阅和生命周期

```protobuf
message UnsubscribeSpectrumRequest {
  uint32 subscription_id = 1;
}

message UnsubscribeSpectrumResponse {}
```

Unsubscribe 是幂等操作：订阅已经不存在时也返回 OK。以下情况都会使订阅失效：

- Controller 成功调用 Unsubscribe；
- DCP 连接断开；
- Device 重启。

Web 页面进入频谱页时建立订阅，离开页面时立即取消。重连后即使 `boot_id` 没有变化，也必须重新订阅，旧 `subscription_id` 不得复用。

### 15.6 队列、丢帧和优先级

每个订阅最多保留一个“尚未开始发送”的待发频谱帧。新帧到达时：

1. 没有待发帧：将新帧放入发送队列；
2. 已有待发帧但还没开始发送：用新帧覆盖旧帧；
3. 当前帧已开始进行 HID/BLE 分段：完成当前 record，随后只发送此时最新的一帧；
4. 不允许在两个频谱 record 之间积累无界队列。

Core、参数控制和告警通知的发送优先级必须高于 Spectrum Frame。频谱发送不能长期占用链路，Device 每完成一条频谱 record 后都应重新检查高优先级队列。

Spectrum Service 不使用 Stream credit，也不对频谱帧进行应用层分块。如果一个 profile 的 Frame record 超过 Controller 的 `max_rx_record_bytes`，或者无法在目标刷新周期内稳定发送，Device 必须选择更小的 profile 或更低的刷新率。

### 15.7 BLE 点数和刷新率估算

以下估算基于本章定义的 `gain_u8`，即每个频率点只占 1 字节。计入最大长度的 sequence、capture time、flags、protobuf 标签和 DCP header/CRC 后，一个 Spectrum Frame 的 DCP record 保守估算为：

```text
record_bytes <= bin_count + 40
```

BLE notification 最多携带 `ATT_MTU - 3` 字节 characteristic value；再扣除本协议 2 字节 Segment header，每个 notification 最多承载：

```text
dcp_bytes_per_notification = ATT_MTU - 5
```

因此一帧大约需要：

| 点数 | DCP record 上限 | MTU=23，每段18字节 | MTU=185，每段180字节 | MTU=250，每段245字节 |
| ---: | --------------: | -----------------: | -------------------: | -------------------: |
|  128 |           168 B |   10 notifications |       1 notification |       1 notification |
|  256 |           296 B |   17 notifications |      2 notifications |      2 notifications |
|  512 |           552 B |   31 notifications |      4 notifications |      3 notifications |

只计算DCP record、不含无线链路自身开销时，不同刷新率所需的最低业务吞吐量约为：

| 点数 |    10 FPS |    15 FPS |     30 FPS |
| ---: | --------: | --------: | ---------: |
|  128 | 1.68 kB/s | 2.52 kB/s |  5.04 kB/s |
|  256 | 2.96 kB/s | 4.44 kB/s |  8.88 kB/s |
|  512 | 5.52 kB/s | 8.28 kB/s | 16.56 kB/s |

上述数字看起来不大，但在默认 MTU=23 时，512 点、15 FPS 需要约 `31 × 15 = 465` 次 notification/秒。浏览器事件调度、设备协议栈队列和连接事件包数通常会先成为瓶颈。较大 MTU 的主要价值是显著减少 notification 次数，而不只是减少两个字节的 Segment header。

通用实现可参考：

| BLE 链路条件                                                 | 推荐默认配置     | 可尝试的上限            |
| ------------------------------------------------------------ | ---------------- | ----------------------- |
| MTU或链路参数未知，按MTU=23保守处理                          | 128点，5～10 FPS | 实测后尝试256点、10 FPS |
| MTU >= 185，已启用较长Data PDU                               | 256点，15 FPS    | 512点，10～15 FPS       |
| MTU >= 250，Data Length Extension，持续业务吞吐量 >= 25 kB/s | 512点，15 FPS    | 512点，30 FPS           |

Device 不应按“BLE”这个传输类型直接写死点数，而应结合当前连接的 MTU、Data PDU 长度、PHY、连接间隔、每个连接事件可发包数和本地队列情况选择 profile。频谱最多使用实测稳定业务吞吐量的 70%，至少保留 30% 给 Core、参数控制和偶发重传。

MVsB62 SDK 的 BLE 配置将默认 ATT MTU 设为 250，因此 characteristic value 上限为 247 字节，扣除 2 字节 Segment header 后每个 notification 可放 245 字节 DCP record。256 点帧保守上限 296 字节，通常拆成 2 个 notification。

本产品首发建议请求 `256点 × 15 FPS`，Device 根据实际协商 MTU 和发送队列降到 10 或 5 FPS：

- ATT MTU 约 185～250：以 15 FPS 为目标；
- ATT MTU 仍为 23：从 5 FPS 开始，实测稳定后再升到 10 FPS；
- 任意条件下频谱最多使用实测稳定业务吞吐量的 70%，至少保留 30% 给 Core、State 和响应。

### 15.8 完整交互例子

本产品只有 256 点 profile。Controller 希望 15 FPS，Device 接受该配置：

```text
Controller                                        Device
    |                                                |
    | Core.Hello                                     |
    |----------------------------------------------->|
    | services 包含 Spectrum 0x0101 v1.0             |
    |<-----------------------------------------------|
    |                                                |
    | GetCapabilities REQUEST                        |
    |----------------------------------------------->|
    | source=1: main output                          |
    | profile=1: 256 points                          |
    |<-----------------------------------------------|
    |                                                |
    | Subscribe REQUEST                              |
    | source_id=1                                    |
    | preferred_profiles=[1]                         |
    | preferred_rate=15000                           |
    |----------------------------------------------->|
    | Subscribe RESPONSE, status=OK                  |
    | subscription_id=7                              |
    | selected_profile=1, actual_rate=15000          |
    | floor=-120000, step=500                        |
    |<-----------------------------------------------|
    |                                                |
    | Frame NOTIFY, exchange_id=7, sequence=1        |
    | gain_u8=256 bytes                              |
    |<-----------------------------------------------|
    | Frame NOTIFY, exchange_id=7, sequence=2        |
    |<-----------------------------------------------|
    |                 ...                            |
    | Frame NOTIFY, exchange_id=7, sequence=5        |
    |<-----------------------------------------------|
    |                                                |
    | sequence 3、4 未到达：直接显示 5，不补发        |
    |                                                |
    | Unsubscribe REQUEST, subscription_id=7         |
    |----------------------------------------------->|
    | Unsubscribe RESPONSE, status=OK                |
    |<-----------------------------------------------|
```

Controller 收到一帧后的核心处理逻辑：

```ts
function handleSpectrumFrame(subscription, frame) {
  const profile = subscription.profile
  if (frame.gainU8.length !== profile.binCount) return dropMalformedFrame()

  const gainDb = new Float32Array(profile.binCount)
  for (let i = 0; i < profile.binCount; i++) {
    gainDb[i] =
      (subscription.gainFloorMillidb +
        frame.gainU8[i] * subscription.gainStepMillidb) /
      1000
  }

  // 如果浏览器上一帧还没画完，只保留这份最新数据。
  spectrumRenderer.replacePendingFrame(profile.frequencies, gainDb)
}
```

### 15.9 错误规则

| 场景                               | RESPONSE status          |
| ---------------------------------- | ------------------------ |
| source 或 profile ID 不存在        | `INVALID_ARGUMENT`     |
| profile 不属于指定 source          | `INVALID_ARGUMENT`     |
| 请求刷新率超出数值限制             | `OUT_OF_RANGE`         |
| 频谱计算模块当前不可用             | `UNAVAILABLE`          |
| 没有满足请求列表和当前链路的配置   | `UNAVAILABLE`          |
| 已达到订阅数量或内存上限           | `RESOURCE_EXHAUSTED`   |
| Frame payload 长度不等于 bin_count | 丢弃该通知并记录协议错误 |

Frame 是 NOTIFY，Controller 不能为单帧返回错误 RESPONSE。连续收到畸形 Frame 时，Controller 可以断开连接并记录诊断信息。

## 16. 多设备和首选连接

DCP 不在协议中限制设备数量。每条物理连接都是完全独立的会话，拥有自己的 `connection_id`、exchange ID、subscription ID、stream ID、schema 缓存和超时状态。任何 ID 都不能跨连接直接复用。

Flutter 上位机建议采用以下对象关系：

```text
DeviceManager
  ├─ DeviceSession (vendor_id + device_uid A)
  │    ├─ preferred RecordTransport: BLE
  │    ├─ Core / DeviceInfo / State / Spectrum clients
  │    └─ schema、snapshot、subscription 缓存
  ├─ DeviceSession (vendor_id + device_uid B)
  └─ DeviceSession (...)
```

### 16.1 同一物理设备只保留一条连接

BLE、HID、WebSocket 的发现结果只是“连接候选”，不能仅靠广播名、USB 名称、IP 地址或 BLE 地址判断是不是同一台设备。Controller 连接成功并完成 Hello、GetDeviceInfo 后，才使用 `(vendor_id, device_uid)` 去重。

默认策略：

1. 没有相同 UID 的活动 Session：建立新的 DeviceSession；
2. 已有相同 UID 的活动 Session：保留当前首选连接，关闭新候选；
3. 用户或连接策略决定切换传输时：先让新连接完成 Hello、GetDeviceInfo 和关键状态同步，再原子替换旧连接；
4. 旧连接断开后，可以从其他已发现候选中重连；
5. 不在两条连接上同时发送控制 Patch，避免重复操作和 revision 竞争。

“首选”的排序属于 Flutter DeviceManager 策略，不进入 DCP record。首发只有 BLE 时，BLE 自然是唯一首选；以后可以根据平台能力、用户选择、链路稳定性或带宽调整，而不用修改设备业务协议。

### 16.2 平台和传输能力

首发目标平台是 Windows、Android、Web，收发传输先实现 BLE。DCP 只要求一个平台实现它实际能安全使用的 RecordTransport；不要求三个平台都实现 BLE、HID、WebSocket 的完整组合。

平台、浏览器、蓝牙适配器和设备协议栈可以施加各自的连接数量上限。DCP 不增加额外上限，但 Flutter 必须将“发现失败、权限失败、系统连接额度不足”和“DCP 协议失败”区分显示。DeviceManager 的列表可以管理任意数量的 DeviceSession，实际同时在线数量由运行平台资源决定。

## 17. 并发、顺序和背压

### 17.1 并发请求

- Controller 不得超过 Hello 协商的 `max_in_flight_calls`；
- Device 可以按任意顺序完成不同请求；
- 同一个 Resource 的修改默认按接收顺序串行执行；
- 读取操作是否并行由 Device 决定；
- 达到队列上限时立即返回 `RESOURCE_EXHAUSTED`，不得无界缓存。

### 17.2 通知队列

- 通知队列必须有上限；
- 高频状态可以按 Resource 和 parameter 合并，只保留最新值；
- 告警等不可合并事件应使用独立业务服务和确认语义；
- 发生丢弃或合并时 event sequence 仍然前进，使 Controller 能发现间隙。

### 17.3 Stream 调度

- Stream 不得永久阻塞 Core 或控制请求；
- 推荐对 Core、State、应用控制、Stream 采用不同优先级；
- 每处理若干 Stream record 后检查高优先级控制队列；
- credit 为 0 时发送方必须暂停，不得继续缓存待发数据。

## 18. 超时、断线和恢复

### 18.1 请求超时

请求超时主要由 Controller 控制：

- 普通本地操作建议 1–2 秒；
- BLE 可以根据设备特性增加；
- 长操作应通过业务进度通知或 Stream 表达；
- 超时不会自动证明 Device 没有执行操作；
- 非幂等写操作只有在支持 mutation 去重时才自动重试。

### 18.2 断线

断线时：

- 所有未完成 REQUEST 立即失败；
- 所有 subscription 失效；
- 所有 stream 关闭；
- segment 组装缓冲清空；
- 不保留 exchange ID 匹配状态。

### 18.3 重连

重连后重新执行 Hello：

```text
boot_id 未变化、schema_id 未变化
  → schema 缓存可以继续使用，但仍应重新建立订阅并读取关键状态

boot_id 变化
  → Device 已重启，所有 revision、mutation 去重假设和订阅全部失效

schema_id 变化
  → 清除 schema 和状态缓存，重新获取
```

## 19. 解码和错误恢复

### 19.1 HID/BLE

1. 等待 START segment；
2. 检查 `SEQ=0` 和 valid length；
3. 追加数据，同时检查 record 大小上限；
4. 检查后续 SEQ；
5. 收到 END 后得到完整 record；
6. 检查 record 至少 16 字节；
7. 检查 CRC；
8. 检查 version、kind 和字段组合；
9. 交给 Service Dispatcher。

任何 segment 错误都丢弃当前组装状态，等待下一条 START。

### 19.2 WebSocket

1. 确认 binary message；
2. 检查 message 大小上限；
3. 检查至少 16 字节；
4. 检查 CRC；
5. 检查 version、kind 和字段组合；
6. 交给 Service Dispatcher。

WebSocket 不进行 magic 搜索，也不跨 message 保存剩余字节。

### 19.3 字段组合

| kind        | status         | exchange_id                |
| ----------- | -------------- | -------------------------- |
| REQUEST     | 必须为 OK      | 必须非 0                   |
| RESPONSE    | 任意已定义状态 | 必须非 0，并匹配未完成请求 |
| NOTIFY      | 必须为 OK      | 0 或有效 subscription ID   |
| STREAM_DATA | 必须为 OK      | 必须为有效 stream ID       |
| STREAM_END  | 任意已定义状态 | 必须为有效 stream ID       |

## 20. 安全边界

DCP/1 有意不包含：

- Auth 或 Login；
- 用户、角色和权限；
- ECDH/ECDSA；
- AES 或其他 payload 加密；
- token、证书和签名；
- IV、nonce、frame counter 和防重放窗口。

因此，只要能够访问 HID、BLE characteristic 或 WebSocket 端口，就可以调用 Device 暴露的服务。

部署方可以使用：

- 操作系统设备权限；
- 物理隔离；
- BLE 平台配对；
- WebSocket 监听地址限制；
- 浏览器 Origin 白名单；
- DCP 外部的 WSS、VPN 或受控网络。

这些保护不属于 DCP/1，也不得改变 DCP record 格式。

## 21. 版本管理

### 21.1 DCP 主版本

Record 的 `version=1` 表示 DCP/1 基础格式。以下变化需要 DCP/2：

- 修改 record header 布局；
- 修改现有字段含义；
- 修改 CRC 算法；
- 修改 REQUEST/RESPONSE 基础语义。

### 21.2 Protocol minor

兼容变化通过 Hello 的 protocol minor 协商，例如增加标准 Service 或可选 feature。

### 21.3 Service 版本

每个 Service 有自己的 major/minor：

- major：不兼容的 payload 或行为变化；
- minor：新增 operation 或 protobuf 可选字段；
- patch 不进入线缆协议，只用于实现发布版本。

Controller 不得因为发现未知 Service 而拒绝整个连接，只需忽略不认识的服务。

### 21.4 兼容性规则

DCP/1 不考虑兼容项目中的旧协议，也不要求未来 DCP/2 兼容 DCP/1。这里的兼容性是指：DCP/1 发布后，上位机、设备固件和不同设备型号可以独立升级。

| 变化                                    | 允许方式                                  |
| --------------------------------------- | ----------------------------------------- |
| protobuf 消息末尾增加可选字段           | Service minor 增加；旧端忽略未知字段      |
| 增加 Operation                          | Service minor 增加；旧端不调用它          |
| 增加 Service                            | Protocol minor 或产品能力增加；未知则忽略 |
| 增加 Category、Resource、Parameter      | 改变`schema_id`，Controller 重新发现    |
| 改变参数类型、单位、范围或 ID 含义      | 改变`schema_id`；必要时升 Service major |
| 删除 protobuf 字段                      | 字段号和名称必须`reserved`              |
| 改变已有字段号、Operation ID 或字段语义 | 禁止；定义新字段、Operation 或 major      |
| 改 Record header、CRC、kind 基础语义    | 新 DCP 主版本                             |

protobuf 的未知字段必须忽略并在业务允许时继续处理；未知 enum 数值按“未知能力”处理，不能映射成第一个有效选项。Hello 中 Service major 不受支持时，Controller 不调用该 Service，但仍可使用其他兼容 Service。

动态设备差异不是协议不兼容。不同设备返回不同分类、资源和参数是 State Service 的正常行为；Flutter 只渲染当前设备实际公布的 schema。

## 22. 本产品首发实现 Profile

### 22.1 范围

| 项目          | 首发约束                                                  |
| ------------- | --------------------------------------------------------- |
| 上位机        | Flutter；Windows、Android、Web                            |
| 首发传输      | BLE GATT                                                  |
| 后续传输      | HID、WebSocket 可按平台增加，不改变业务 Service           |
| 设备芯片      | MVsB62                                                    |
| 设备 protobuf | nanopb                                                    |
| 必选 Service  | Core、DeviceInfo、State、Spectrum                         |
| 可暂缓        | Stream、HID、WebSocket、跨资源原子批处理                  |
| 频谱          | 只公布 256 点 profile；刷新率按链路协商                   |
| 设备数量      | 协议不限制；每个 UID 一个 DeviceSession、一条默认首选连接 |

Flutter 工程位于 `E:\Desktop\audio_hmi`。当前工程已有 Dart protobuf、Riverpod、GoRouter 和 WebSocket 相关依赖，但还需要选择能覆盖目标平台的 BLE 实现；BLE 平台差异必须封装在 RecordTransport 之下，不能进入 State/Spectrum 业务代码。

### 22.2 MVsB62 BLE 边界

SDK 的 BLE 配置为：

```text
DEFAULT_MTU_SIZE = 250
LE_VAL_MAX_LEN   = 247
```

实现必须读取连接实际协商的 MTU，不能因为编译期上限为 250 就假设每个手机或浏览器都得到 250。SDK 已提供读取 MTU、请求 MTU 交换、Data Length Extension 和 2M PHY 的接口；这些只影响吞吐量，不改变 DCP Segment 格式。

当前 SDK 示例用一个全局连接索引和通知句柄管理 BLE GATT 会话，产品固件首发可以限制“一台设备同时接受一个 DCP Controller”。这不妨碍 Flutter 同时连接多台物理设备，因为每台设备各自只有一个连接。

### 22.3 nanopb 内存策略

芯片标称 RAM 为 640 KiB，但协议实现不能据此使用无界分配。首发建议：

- `max_rx_record_bytes=1024`；频谱 256 点 record 约 296 字节，足够容纳；
- 一个固定 RX 重组缓冲和一个固定 TX record 缓冲；
- Device 的 `max_in_flight_calls` 从 2～4 开始；
- Category 最多 9 个；Resource 和 Parameter 通过分页支持逻辑上的任意数量；
- 每页 Resource、Parameter 数量先限制为 8，实测栈和静态内存后再调整；
- Spectrum 待发队列只保留 1 帧最新数据；
- protobuf 字符串和 bytes 都必须设置 nanopb `max_length`、`max_size` 或 callback；
- 首发优先使用静态定长字段，不在收包路径调用 malloc。

示意 `.options`，最终名称以拆分后的 proto package 为准：

```text
GetDeviceInfoResponse.device_uid       max_size:16
ListCategoriesResponse.categories      max_count:9
ListResourcesResponse.resources        max_count:8
GetParameterSchemaResponse.parameters  max_count:8
ParameterDescriptor.enum_options       max_count:32
SubscribeRequest.resource_ids          max_count:16
ResourceSnapshot.values                max_count:32
ResourcePatch.changes                  max_count:16
SpectrumFrame.gain_u8                   max_size:256
```

如果单个 Resource 可能超过这些值，增加分页或缩小 Resource 粒度，不能简单扩大到不可控数组。Dart 端可以使用完整 protobuf runtime；“页面动态”不等于设备端也必须动态分配内存。

### 22.4 首次连接流程

```text
发现 BLE 设备
  → 建立 GATT 连接并启用 TX Notify
  → Core.Hello
  → DeviceInfo.GetDeviceInfo
  → 用 (vendor_id, device_uid) 创建或合并 DeviceSession
  → State.ListCategories
  → State.ListResources / GetParameterSchema（可使用缓存）
  → State.GetSnapshot
  → 页面数据准备完成后进入控制页
  → State.Subscribe
  → 用户打开频谱页时 Spectrum.Subscribe
```

这保留了原 `webhmi.proto` 的正确业务顺序：先取得参数范围和选项，配置好页面，再跳转到页面；区别是参数描述由通用 State Service 提供，不再为每个设备型号定义一套固定页面消息。

### 22.5 proto 文件划分

线缆协议不要求必须拆成多个 proto 文件，但首发推荐按 Service 只拆成 4 个，避免一个文件过大，也不制造过细依赖：

```text
proto/dcp/v1/
  core.proto          Hello、Ping、Cancel、ErrorDetail
  device_info.proto   Device UID 和型号/版本信息
  state.proto         动态分类、Resource、Parameter、Snapshot、Patch
  spectrum.proto      频谱能力、订阅和 256 点 Frame
```

四个文件使用同一 package（例如 `dcp.v1`），Service/Operation 编号由文档和代码中的注册表管理。DCP Record header、CRC 和 BLE Segment 不是 protobuf，不放进 proto。

暂不创建 `stream.proto`；真正需要日志、文件或完整测量数据时再增加。这样 nanopb 首发只生成实际使用的 `.pb.c/.pb.h`，Flutter 也只生成四组 Dart 消息。

## 23. 参考实现伪代码

### 23.1 Record 编码

```ts
function encodeRecord(input: RecordInput): Uint8Array {
  const payload = input.payload ?? new Uint8Array()
  const output = new Uint8Array(12 + payload.length + 4)
  const view = new DataView(output.buffer)

  output[0] = 1
  output[1] = input.kind
  view.setUint16(2, input.serviceId, true)
  view.setUint16(4, input.operationId, true)
  view.setUint16(6, input.status, true)
  view.setUint32(8, input.exchangeId, true)
  output.set(payload, 12)

  const crc = crc32c(output.subarray(0, output.length - 4))
  view.setUint32(output.length - 4, crc, true)
  return output
}
```

### 23.2 Record 解码

```ts
function decodeRecord(
  input: Uint8Array,
  maxRecordBytes: number
): DecodedRecord {
  if (input.length < 16) throw new ProtocolError('record too short')
  if (input.length > maxRecordBytes) throw new ProtocolError('record too large')

  const view = new DataView(input.buffer, input.byteOffset, input.byteLength)
  const expectedCrc = view.getUint32(input.length - 4, true)
  const actualCrc = crc32c(input.subarray(0, input.length - 4))
  if (actualCrc !== expectedCrc) throw new ProtocolError('CRC mismatch')

  const version = input[0]
  const kind = input[1]
  if (version !== 1) throw new ProtocolError('unsupported DCP version')

  return {
    version,
    kind,
    serviceId: view.getUint16(2, true),
    operationId: view.getUint16(4, true),
    status: view.getUint16(6, true),
    exchangeId: view.getUint32(8, true),
    payload: input.subarray(12, input.length - 4)
  }
}
```

### 23.3 请求关联

```ts
const pending = new Map<number, PendingCall>()

function request(serviceId, operationId, payload) {
  const exchangeId = allocateExchangeId()
  pending.set(exchangeId, createPendingCall())
  transport.sendRecord(
    encodeRequest(serviceId, operationId, exchangeId, payload)
  )
  return pending.get(exchangeId).promise
}

function handleResponse(record) {
  const call = pending.get(record.exchangeId)
  if (!call) return logLateOrUnknownResponse(record)

  pending.delete(record.exchangeId)
  record.status === OK
    ? call.resolve(record.payload)
    : call.reject(decodeError(record.status, record.payload))
}
```

## 24. 测试和验收清单

### Record

- CRC-32C 标准校验值；
- 空 payload；
- 最小 16 字节 record；
- 最大允许 record；
- CRC 错误；
- 未知 version/kind；
- 非法字段组合。

### HID/BLE Segment

- START+END 单 segment；
- 多 segment 正常组装；
- HID 尾部 padding；
- segment 丢失；
- segment 重复；
- SEQ 回绕；
- 组装中收到新的 START；
- 超过 record 大小上限。

### RPC

- 正常请求/响应；
- 多请求并发；
- 响应乱序；
- 请求超时；
- 迟到响应；
- 未知 service/operation；
- Cancel 与完成竞争；
- 断连清理所有请求。

### DeviceInfo 和多设备

- 有效的 6 字节 eFuse UID；
- eFuse 全 00、全 FF 时回退 16 字节 Flash UID；
- 两种硬件 UID 都无效时使用 provisioned UID 或返回 UNAVAILABLE；
- 同一设备跨重启和跨传输返回同一 UID；
- 两个不同设备同时在线且状态完全隔离；
- 同一 UID 被不同传输发现时只保留一条首选连接；
- 新连接状态同步失败时继续保留旧连接。

### State

- 九种标准 Category 的任意子集和排序；
- 多层 Resource、空分类、分页边界和 schema 中途改变；
- BOOL、INT、FLOAT、STRING、ENUM、BYTES 的类型校验；
- 未知 control hint 和未知 protobuf 字段；
- schema 缓存按 UID、schema ID 和 locale 隔离；
- 正常 Patch；
- 参数越界；
- 原子 Patch 回滚；
- revision 冲突；
- mutation 重试去重；
- event sequence 间隙；
- boot ID/schema ID 改变后的恢复。

### Spectrum

- LINEAR、LOGARITHMIC 和 EXPLICIT 频率轴；
- profile 偏好顺序和刷新率协商；
- 首发 256 点 Frame 长度校验，以及 255/257 字节畸形帧拒绝；
- sequence 回绕和间隙；
- 待发旧帧被最新帧覆盖；
- HID/BLE 分段发送期间不交错 record；
- MTU=23、185、250 时的分段数量；
- 重复 Subscribe 和 Unsubscribe 的幂等性；
- 断连后订阅失效和重建；
- 频谱持续发送时 Core 和参数控制仍能及时响应。

### WebSocket

- subprotocol 协商；
- binary message；
- text message 拒绝；
- 一 message 一 record；
- 超过大小上限；
- 正常关闭和异常断开。

## 25. 设计取舍总结

| 选择                    | 得到什么                             | 付出什么                      |
| ----------------------- | ------------------------------------ | ----------------------------- |
| Transport 先还原 record | 核心层没有 magic、长度和字节流状态机 | HID/BLE 每 segment 多 2 字节  |
| 强制 Hello              | 明确能力、大小、并发和设备重启       | 连接多一次往返                |
| Service + Operation     | 模块可独立演进                       | 注册表比单一 msg_id 多一层    |
| 所有修改都有 RESPONSE   | 明确知道设备是否应用成功             | 比 fire-and-forget 多响应流量 |
| revision                | 防止并发静默覆盖                     | 状态消息多一个字段            |
| mutation ID             | 超时后可以安全重试                   | Device 需要有限的去重缓存     |
| 显式订阅                | 控制事件数量、发现事件间隙           | 连接后需要建立订阅            |
| 独立 Stream             | 不让大数据污染普通 RPC               | 需要时要实现流控              |
| Spectrum 最新帧优先     | 卡顿时不会积累显示延迟               | 频谱帧允许丢失，不能用于文件  |
| 动态 State schema       | 一套 Flutter UI 适配不同设备         | 设备需维护描述表和分页        |
| 原始硬件 UID            | 跨传输可靠识别同一物理设备           | Flash UID 后备会受换件影响    |
| 每个 UID 一条首选连接   | 避免重复控制和 revision 竞争         | 切换传输需要先同步新会话      |

通用 DCP 产品可以只采用 Transport、Hello 和基础 RPC；本产品因为明确需要动态 UI、多设备和实时频谱，所以首发采用 DeviceInfo、State 与 Spectrum，但仍暂缓与需求无关的通用 Stream。

## 附录 A：快速参考

```text
DCP Record
  Header: 12 bytes
  CRC:    4 bytes
  Total:  16 + payload bytes

Record kinds
  0 REQUEST
  1 RESPONSE
  2 NOTIFY
  3 STREAM_DATA
  4 STREAM_END

Core Service 0x0000
  0x0001 Hello
  0x0002 Ping
  0x0003 Cancel

State Service 0x0001
  0x0001 ListCategories
  0x0002 ListResources
  0x0003 GetParameterSchema
  0x0004 GetSnapshot
  0x0005 ApplyPatch
  0x0006 Subscribe
  0x0007 Unsubscribe
  0x8001 StateChanged NOTIFY

DeviceInfo Service 0x0003
  0x0001 GetDeviceInfo

Spectrum Service 0x0101
  0x0001 GetCapabilities
  0x0002 Subscribe
  0x0003 Unsubscribe
  0x8001 Frame NOTIFY

First-release product profile
  Platforms: Windows / Android / Web
  Transport: BLE first
  Device: MVsB62 + nanopb
  UID: 6-byte eFuse, 16-byte Flash UID fallback
  Spectrum: 256 bins
  Sessions: one preferred connection per physical UID

Transport
  WebSocket: 1 binary message = 1 record
  HID/BLE:   2-byte segment header + record bytes

Integrity
  CRC-32C, little-endian

Security
  No authentication
  No encryption
  No replay protection
```
