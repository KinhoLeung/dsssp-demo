# UCP 设备控制协议

> Unified Control Protocol，项目内暂定名。设计稿 1.0-draft，2026-09-09。Payload 统一采用 Protobuf。
> 这是一份独立的新协议。它不继承现有协议的报文、命令编号、认证流程或兼容性要求。
> 本文中的“必须”是新协议的实现约束；原 `protocol.md` 仅用于识别音频设备的业务能力。

## 1. 设计结论与边界

这份协议解决一件事：**让上位机知道设备能调什么、当前是什么值，可靠地修改这些值，并显示设备提供的实时测量结果。** 上位机在本文指 Flutter App 或 Web 页面；设备指实际执行音频处理的硬件。

### 1.1 先理解这五件事

采用 **参数模型 + 有响应的事务 + 修订号同步 + 实时采样 + 三种传输适配器**。这些词分别指：

| 概念         | 是什么                                                                                     | 在哪里使用、怎么使用                                                                           | 具体例子                                                                  |
| ------------ | ------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| 参数模型     | 设备发布的“可用参数目录和参数规则”，包括地址、类型、单位、范围、默认值；不等于当前参数值 | 连接后用 LIST_GROUPS、DESCRIBE_GROUP 等发现；用 READ_GROUP 另外读取当前值，见第 8、9.3、9.4 节 | 知道某 EQ 增益按 0.01 dB 表示，再读到 raw=-250，显示 -2.50 dB             |
| 有响应的事务 | 一次请求的几个修改作为一个整体处理，设备明确返回成功或失败；这里的事务不要求设备运行数据库 | 调参使用 WRITE；一次请求中的参数一起校验、一起应用，等 Response 确认，见第 8.3、9.5 节         | 拖动 EQ 点同时改变频率和增益，两项组成一次修改                            |
| 修订号同步   | 设备用递增版本号表示状态是否改变，上位机据此检查缓存和写入依据                             | 读取时保存 group_rev；写入时带预期版本 guard；收到变化通知后按需读回，见第 8.2、9.6 节         | 本地组版本为 7，设备已是 9，旧版本写入被拒绝，先读最新值                  |
| 实时采样     | 设备已经计算好的电平或频谱显示数据，不是原始音频 PCM                                       | 上位机开启订阅后接收 Sample；每条 Sample 不回复业务 Response，见第 9.8、9.9 节                 | 设备持续发送频谱各固定频点的最终 dBFS 电平，上位机直接绘图                |
| 传输适配器   | 把同一份 UCP 业务报文装进 USB HID、BLE 或 WebSocket 的代码                                 | 发送时封装，接收时重组；向通信核心交付完整 Record，见第 5、6、13 章                            | 同一条 WRITE 在 HID/BLE 下可能拆片，在 WebSocket 下作为一条二进制消息发送 |

### 1.2 架构图中的每一层做什么

下图表示职责和数据流。双向箭头包括发送请求和接收结果；它不表示每次调参都要执行图中的所有功能。

```mermaid
flowchart TB
  subgraph HostSide[上位机]
    UI[Flutter 界面与交互] <--> Client[设备客户端：调度请求和维护本地状态]
    Client <--> Core[UCP 核心：编码解码和会话检查]
    Core <--> HID[USB HID 适配器]
    Core <--> BLE[BLE GATT 适配器]
    Core <--> WS[WebSocket 适配器]
  end
  subgraph DeviceSide[设备]
    Wire[设备通信入口：重组和校验] <--> Engine[统一调度器：校验参数和执行操作]
    Engine <--> Runtime[当前运行参数与修订号]
    Engine <--> DSP[DSP：实际音频处理]
    Engine <--> Flash[Flash：已保存的预设和设备设置]
  end
  HID <--> Wire
  BLE <--> Wire
  WS <--> Wire
```

| 图中的模块           | 在哪里                                          | 负责什么                                                                        | 以修改 EQ 增益为例                                             |
| -------------------- | ----------------------------------------------- | ------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| Flutter 界面与交互   | 上位机                                          | 显示控件、接收用户操作、区分预览与已确认状态                                    | 用户拖到 -3.50 dB，立即显示本地预览                            |
| 设备客户端           | 上位机；不是另一台硬件                          | 维护参数缓存、合并未发送意图、选择发送时机、处理响应和冲突                      | 把 -3.50 dB 转成模型要求的 raw 值，携带组版本，提交 WRITE      |
| UCP 核心             | 上位机和设备各有对应实现                        | 选择 Payload 类型，编码/解码 Record，计算/检查 CRC，处理会话、请求关联和去重    | 将 WriteRequest 编成字节，填入 method、session_id、id 等头字段 |
| 三种传输适配器       | 两端的通信边界                                  | 调用对应平台接口；HID/BLE 拆片和重组，WebSocket 按消息收发                      | 选择当前连接发送相同 Record；接收响应时还原完整 Record         |
| 设备通信入口         | 设备                                            | 在执行业务前完成长度、重组、CRC、会话和 Payload 检查                            | 损坏或旧会话报文不进入参数执行流程                             |
| 统一调度器           | 设备                                            | 把连接、设备面板和自动控制的参数修改交给同一套校验与提交逻辑                    | 检查组版本、增益范围和联动影响，再安排 DSP 应用                |
| 当前运行参数与修订号 | 设备 RAM 或等效运行存储                         | 保存设备认可的当前值；上位机缓存以它为依据                                      | DSP 确认应用后，记录实际增益并更新修订号                       |
| DSP                  | 设备的音频处理部分，可由独立芯片或同一 MCU 实现 | 根据生效参数处理声音；最终电平/频谱由设备侧计算，内部计算任务如何分配由固件决定 | 使用新的 EQ 系数处理音频；不负责上位机页面布局                 |
| Flash 持久化存储     | 设备非易失存储                                  | 保存掉电后仍需保留的预设和设备设置                                              | 用户执行显式保存时写入；普通 WRITE 不自动写 Flash              |

**“原子应用”**指一次事务对外呈现为全部应用或没有应用，不能把半套修改当成成功。**“持久化”**指保存到断电后仍保留的存储。二者不是同一步：修改增益成功，不等于已经保存到预设。

三种连接使用完全相同的业务报文、参数地址和错误语义。传输层只负责发现、连接、消息装载与流量控制。

### 1.3 阅读路径与能力边界

| 你现在想弄清楚什么                           | 先看哪里                                     |
| -------------------------------------------- | -------------------------------------------- |
| 一条消息由什么组成，Request / Event 有何不同 | 第 4 章及第 4.3 节                           |
| 各种 ID、修订号和容量符号是什么              | 第 3.1、4.4 节                               |
| HID/BLE 为什么拆包，如何拼回去               | 第 5 章；完整示例见第 5.3 节                 |
| 怎样连接、发请求、超时重试                   | 第 7 章；初始化交互见第 10.1 节              |
| 参数组、默认值、guard、缓存分别是什么        | 第 8 章，再查第 9 章的对应方法               |
| 设备主动通知后，上位机应该做什么             | 第 9.6 节状态同步流程                        |
| 预设槽位是什么，保存/加载会发生什么          | 第 9.7 节                                    |
| 怎样显示频谱、获取设备页面                   | 第 9.9、9.10 节，以及配套 SPECTRUM.md、UI.md |

本协议的明确约束：

- 无应用层加密、认证、密钥协商、签名、登录、权限令牌；网络基线使用明文 `ws://`。
- `HELLO` 只协商容量和创建通信会话。会话 ID 只隔离旧连接数据，不证明身份，也不赋予权限。
- CRC 只检测非恶意数据损坏，不承担认证功能。网络上可到达设备的客户端可以操作设备。
- HID 指 **USB 自定义 HID**；BLE 指 **自定义 GATT 服务**，不使用 BLE HID/HOGP。
- 控制参数与同步状态属于核心；预设与设置持久化（bit 0）、实时电平（bit 1）、频谱（bit 2）、设备页面资源（bit 3）分别是可选能力。音频 PCM、视频和固件镜像不塞进参数写入报文。
- 协议代码可跨平台复用；操作系统是否开放某个接口，必须在产品能力中单独表达。

当前设计假设：设备是资源受限的音频控制设备；通信层可提供数 KB 缓冲；DSP 能在控制边界应用一个小事务。主控型号、实际 RAM、实时上报规模尚未给定。因此本文将容量显式协商，示例数值不是实测性能。

**“能力协商”**是连接时双方确认本会话能使用哪些功能、报文最多多大。feature 位图用一个整数的不同二进制位表示功能：bit 0/1/2/3 分别对应数值 1/2/4/8，可组合；例如 6=2+4 表示电平与频谱。上位机在 HELLO.requested_features 中提出需求，以设备返回的 selected_features 为准。选中频谱能力只表示允许调用频谱方法，真正开始上报仍须 SUBSCRIBE_SPECTRUM；见第 9.1、9.9 节。

## 2. 平台与部署约束

### 2.1 支持目标

| 客户端运行环境                          | USB HID                                 | BLE GATT                                       | 明文 WebSocket                         |
| --------------------------------------- | --------------------------------------- | ---------------------------------------------- | -------------------------------------- |
| Flutter Windows 原生                    | 可实现，HID API/FFI                     | 可实现，系统 GATT API                          | 可实现                                 |
| Flutter macOS 原生                      | 可实现，系统 HID API/FFI                | 可实现，Core Bluetooth                         | 可实现                                 |
| Flutter Linux 原生                      | 可实现，hidraw/hidapi，配置设备访问权限 | 可实现，BlueZ                                  | 可实现                                 |
| Flutter iOS 原生                        | 不列入通用支持承诺                      | 主选路径，Core Bluetooth                       | 主选路径，需配置本地网络及明文连接策略 |
| Web，桌面 Chrome/Edge                   | WebHID，运行时检测                      | Windows/macOS 可作为目标；Linux 不作为稳定基线 | 取决于网页来源、浏览器本地网络策略     |
| Web，Safari / Firefox / 常规 iOS 浏览器 | 不作为原生能力基线                      | 不作为原生能力基线                             | 取决于网页来源与浏览器策略             |

WebHID 的 Report ID 与数据分开提供；受保护的键鼠集合不可用于任意自定义通信。采用厂商自定义 Usage Page 的独立集合。[Chrome WebHID](https://developer.chrome.com/docs/capabilities/hid)、[WebHID 规范](https://wicg.github.io/webhid/)

Web Bluetooth 官方实现清单仍将 Linux 标为部分实现、不受支持；Safari/Firefox 和常规 iOS WebKit 不能作为原生 Web Bluetooth 的通用目标。浏览器扩展或特制容器是额外部署，不计入普通 Web 版本。[Web Bluetooth 实现状态](https://raw.githubusercontent.com/WebBluetoothCG/web-bluetooth/main/implementation-status.md)

不要把“iOS 能识别键盘”理解成“普通 iPhone App 能任意读写厂商 HID Report”。某些 iPadOS 设备可以通过 USBDriverKit 实现特殊路径，Apple DTS 说明了驱动匹配、原始 USB 命令等限制；这是需要另行验证的产品路径，不等于通用 iOS HID 支持。[Apple DTS：自定义 HID 与 iPadOS](https://developer.apple.com/forums/thread/789712)、[DriverKit](https://developer.apple.com/documentation/driverkit)

### 2.2 明文 WebSocket 的 Web 部署

本设计严格保留明文设备通信，不引入 WSS/TLS 来暗中改变“不加密”的要求。因此需要区分：

1. **原生 App**：使用系统允许的本地明文网络连接；iOS/macOS 的本地网络声明和网络策略属于 App 工程配置。
2. **设备同源网页**：设备提供 `http://设备地址/` 页面和同源 `ws://设备地址/ucp`，是可验证的纯明文部署方案。此页面不能再被当作通用 WebHID/Web Bluetooth 安全上下文，也不能承诺普通 HTTPS PWA 的能力。
3. **公网 HTTPS 上位机直连本地 `ws://`**：不能承诺所有浏览器可用。混合内容和本地网络权限共同决定结果。Chrome 的 LNA 行为正在演进，Chrome 147 发布说明已将 WebSocket 纳入本地网络权限；其他浏览器不能据此类推。

产品验收必须用实际发布网址和目标浏览器验证第三条。不能用一个 Flutter 插件消除浏览器限制，也不能将关闭浏览器安全开关作为正式部署方案。[Chrome 147 发布说明](https://developer.chrome.com/release-notes/147?hl=zh-CN)、[Chrome 本地网络访问说明](https://developer.chrome.com/blog/local-network-access)

### 2.3 发现与同一设备识别

- HID：以厂商实际 VID/PID、Usage Page、Usage 筛选；USB 序列号可做发现辅助。
- BLE：广播本协议专用的 128-bit Service UUID；名称只用于显示，不用作唯一标识。禁止使用未分配给厂商的 Bluetooth SIG 短 UUID。
- Wi-Fi：必须支持手动输入 IP/主机名；原生端可增加 mDNS。普通网页不承诺主动 mDNS/UDP 扫描。
- `HELLO` 返回稳定的 16-byte `device_id`，所有传输返回相同值。MAC 地址、BLE 临时地址、IP 和设备名称都不是设备 ID。
- 一个上位机对同一设备只选择一个活动写入连接。换链路必须建立新会话、重新读状态；不把旧连接的待执行命令转发到新连接。

## 3. 层次、数值与编码

### 3.1 标识、序号与修订号分别解决什么问题

“标识”回答**是哪一个对象**；“序号”回答**是哪一次消息或发送**；“修订号”回答**对象现在是什么版本**。不能把这些数值互相替代。

#### 3.1.1 设备、模型与会话标识

| 字段               | 是什么                                                         | 在哪里取得、怎么使用                                                                     | 何时变化                                           |
| ------------------ | -------------------------------------------------------------- | ---------------------------------------------------------------------------------------- | -------------------------------------------------- |
| device_id，bytes16 | 哪一台物理设备                                                 | HELLO Payload 返回；用于把 HID/BLE/Wi-Fi 发现的连接归到同一设备                          | 正常重连、换链路或重启不改变                       |
| model_id，bytes16  | 这一套参数和频谱模型的指纹；不是产品展示名称，也不单独表示机型 | HELLO Payload 返回；检查参数地址、单位、默认值、频率表等缓存能否复用                     | 模型内容变化时改变，同机型升级固件也可能改变       |
| boot_id，bytes8    | 设备当前运行状态的纪元，即“这批运行修订号属于哪一次连续计数” | HELLO Payload 返回；与运行状态修订号一起保存，避免把两次启动的 revision=7 当成同一个版本 | 重启或修订号重置前改变                             |
| session_id，bytes8 | 一轮 HELLO 建立的逻辑通信会话                                  | HELLO 成功 Response 的 Record 头返回；后续请求及设备消息用它隔离旧会话数据               | 新 HELLO 建立新会话；同一次 HELLO 的重试复用原结果 |
| ui_id，bytes32     | 一份压缩页面文件的内容标识                                     | GET_UI_INFO 返回；READ_UI_CHUNK 携带，并在下载后核对完整压缩文件 SHA-256                 | 页面压缩字节变化时改变，与 model_id 分别管理       |

例如同一设备从 USB 换到 Wi-Fi：device_id 通常相同，模型未变时 model_id 相同；必须新建 session_id 并重新读取运行状态，不能沿用 USB 会话里的未完成请求。设备重启后即使某个修订号数值碰巧相同，boot_id 不同，也属于不同运行纪元。

#### 3.1.2 请求、传输与频谱编号

| 名称                 | 在哪里                                                 | 是什么、怎么用                                                       | 不要混淆                                                    |
| -------------------- | ------------------------------------------------------ | -------------------------------------------------------------------- | ----------------------------------------------------------- |
| request_id，u32      | Request/Response 的 Record.id；不是额外的 Payload 字段 | 标识一次 RPC；响应回显，同会话重传原请求沿用它                       | 与“这次参数是什么版本”无关                                |
| Event 序号，u32      | Event 的 Record.id                                     | 设备为本会话事件递增编号，帮助忽略重复并发现通知缺口                 | 不占用上位机请求 ID                                         |
| Sample 序号，u32     | Sample 的 Record.id                                    | 本会话所有电平与频谱 Sample 共用一条序号序列                         | 不等于频谱 frame_id，也不是每个频点各自计数                 |
| transfer_id，u16     | HID/BLE 的 Segment 头                                  | 标识某方向、某通道的一次完整 Record 发送，让接收端把正确片段拼在一起 | 重传同一请求时它要换新；request_id 和 Record 原字节保持不变 |
| spectrum_id，u16     | 频谱描述符和频谱方法 Payload                           | 标识哪一条测量曲线，如主输出左声道 EQ 后频谱                         | 命名空间独立于参数 group_id                                 |
| subscription_id，u32 | 频谱订阅响应和频谱 Sample Payload                      | 标识哪一代频谱订阅，等于成功启用请求的 Record.id；过滤旧订阅迟到数据 | 不是权限令牌，也不是所有订阅方法都具有的通用字段            |
| frame_id，u32        | SpectrumSample Payload                                 | 把多条 Record 里的频谱块归为同一幅完整曲线                           | 同一帧的多个块有相同 frame_id，但各自有不同 Sample 序号     |

request_id、Event 序号和 Sample 序号的递增/耗尽规则见第 7 章，transfer_id 规则见第 5 章，频谱订阅和帧规则见第 9.9 节。

#### 3.1.3 状态与存储修订号

| 字段           | 管理哪个对象的版本 | 在哪里取得、怎么使用                                                            | 有效范围                                       |
| -------------- | ------------------ | ------------------------------------------------------------------------------- | ---------------------------------------------- |
| state_rev，u32 | 整台设备的运行状态 | PING、READ_GROUP、写入响应等返回；检查是否发生运行状态变化，或作为保存/加载前提 | 同一 boot_id 内解释                            |
| group_rev，u32 | 某个参数组         | READ_GROUP 等返回；带入 WRITE.guards，避免基于旧组状态覆盖新修改                | 与 group_id、boot_id 一起解释                  |
| store_rev，u32 | 整个持久化目录     | LIST_PRESETS、PING、保存响应等返回；检查目录缓存、保护目录分页和设置保存        | 有持久化能力时与存储一起持久化；新启动仍需重读 |
| slot_rev，u32  | 某个设备预设槽位   | LIST_PRESETS、保存/改名响应等返回；保护指定槽位的保存、加载或改名               | 与 slot_id 一起解释，并与槽位内容一起持久化    |

修订号不是时间戳，也不是参数值。一次事务改动三个参数，可能只推进一次 state_rev；给参数再次赋相同值则不推进。完整规则与例子见第 8.2 节。

8/16-byte 标识按不透明字节处理。Dart Web 不得将其转成 JavaScript Number；日志用十六进制字符串。普通协议整数最大为 `0xffffffff`，业务有符号整数最小为 `-2147483648`。

### 3.2 Protobuf Payload

**Payload 是报文里真正的业务内容**，例如“给组 41 的增益赋值 -350”。Protobuf 是把这份内容编码成字节、再从字节解码的格式；它不负责发现设备、建立连接或执行 EQ。相关术语如下：

| 术语                | 是什么                                         | 本协议中怎么用                                                      |
| ------------------- | ---------------------------------------------- | ------------------------------------------------------------------- |
| schema /`.proto`  | 消息结构定义：字段名字、编号和编码类型         | [ucp.proto](ucp.proto) 定义 WriteRequest 等格式，两端据此生成代码    |
| message             | 一种 Protobuf 结构或它的一份数据               | 一个 WriteRequest 对象编码成一条 WRITE 的 Payload                   |
| 字段号 / tag        | 消息内部字段的编码编号                         | WriteRequest 的字段 1 是 guards；这不等于 group_id=1                |
| singular / repeated | 单个字段值 / 同类值组成的数组                  | enabled 是单值；entries 是多个写入项                                |
| optional / presence | 在解码后保留“这个字段是否出现”的信息         | 区分没发 enabled 和明确发 enabled=false；是否允许省略另外看业务规则 |
| oneof               | 几个候选字段中恰好选择一个                     | 参数值选择 int_value 或 bool_value 等，不能同时发送两种值           |
| varint / ZigZag     | Protobuf 内部的变长整数编码 / 有符号数映射方式 | uint32、sint32 由生成代码编码；不需要界面手动拼这些字节             |
| packed repeated     | 数值数组共用一段编码，减少重复字段标签         | 频谱 levels 使用它；仍是一组有顺序的整数                            |
| length-delimited    | 某个字段先给出字节长度，再跟内容的编码方式     | Protobuf 的字符串、bytes、嵌套消息等使用；不等于另加一层 Record     |
| 有界解码            | 在解析过程中就限制数据长度、数量和嵌套深度     | 避免设备按错误长度无限分配内存，具体上限见下文                      |

Payload 统一使用 Protocol Buffers（proto3），全部结构以 [ucp.proto](ucp.proto) 为唯一来源，数值范围、容量和业务约束由本文、[MODEL.md](MODEL.md)、[SPECTRUM.md](SPECTRUM.md) 与 [UI.md](UI.md) 定义。使用一份 schema 生成 Dart 和嵌入式 C 消息代码，减少两端手工维护结构的工作。通用 ParameterEntry/ParameterValue 的 oneof 支持设备描述的动态参数模型，新增参数实例通常不需要新增 RPC 消息。[Protobuf 语言指南](https://protobuf.dev/programming-guides/proto3/)、[Dart 生成代码](https://protobuf.dev/reference/dart/dart-generated/)

本稿替换尚未冻结的 CBOR 草稿，不保留 CBOR 解码或编码协商。wire_version 仍为这个独立新协议首版的 1，不建立草稿间兼容机制。

**消息与边界：**

- `(kind, method, status)` 选择具体 Payload 消息，映射见第 9 节。非零 status 一律使用 ErrorDetail。
- Payload 是一次完整消息序列化的结果；不使用 gRPC、Any、Struct、ProtoJSON、Base64 或额外的 delimited-message 长度前缀。
- 无参数请求使用 Empty，正常编码为 **零字节**；无详情 ErrorDetail 也允许零字节。其他消息能否为空由业务必填要求决定。
- Protobuf 不提供独立的顶层消息结束标志。消息边界来自 Record.payload_len，不能扫描 Payload 判断结束，也不能拼接多次序列化结果冒充一条请求。
- 固定头的小端约定不应用于 Protobuf 内部；由生成代码处理 varint、ZigZag 与 length-delimited。

**类型与字段存在性：**

- 普通 singular 标量使用 optional 保留 presence。optional 不等于业务上可省略：除明确标为可省略/条件出现外，字段必须出现，即使值为 0、false 或空字符串。接收端须检查 has-field。
- 参数值使用 oneof value，必须选择一个已知成员：sint32、bool、uint32 枚举代码、string 或 bytes。未选中 oneof 不能当作零值；明确写入 0/false/空文本必须选择对应成员。
- 有符号参数使用 sint32；ID/修订号/计数使用 uint32；不使用 int64/uint64/float/double。参数类型与 oneof 成员必须匹配，设备范围和步进仍须业务校验。
- repeated 的缺省与空列表等价，不能依赖 repeated presence；空列表含义由方法定义。string 必须是合法 UTF-8，所有长度按 UTF-8 字节计算；bytes 保持原始内容。

optional/oneof 可区分缺省与显式默认值。[字段存在性](https://protobuf.dev/programming-guides/field_presence/)

**有界解码：**

- 检查 Record 长度和 CRC 后才解码；message 最大嵌套深度 8（顶层为 1）；一条 Payload 最多 1024 个字段值，packed repeated 的每个元素分别计数。
- 每个 repeated 最多 128 项，并遵守方法更低上限。普通参数 string/bytes 保持模型上限；ReadUiChunkResponse.data 明确允许最多 1024 bytes，仍受协商 Record 容量约束。字符串、bytes、列表必须边解码边限制，不能无限分配后再检查。
- 允许字段顺序不同；repeated 数值接收 packed/unpacked 两种表示。不得把序列化字段顺序作为合法性要求。
- 拒绝重复 singular 字段以及同一 oneof 的多个出现（包括同一成员重复）。普通 Protobuf 解码器可能覆盖/合并，因此必须做生成解码前的有界 schema 字段扫描或等价的解码期检查。
- 请求出现未知字段（包括嵌套层）返回 INVALID_ARGUMENT；响应/事件的未知字段允许有界跳过。未知 value 成员导致没有可识别值时不得伪造默认值。
- 拒绝无效 tag、group wire type、类型不匹配、截断/越界长度、超范围整数和非 0/1 的 bool wire 值。未知方法在信封与序号处理后返回 UNSUPPORTED_METHOD，不猜测消息结构。

以上严格校验不是 `.proto` 自动提供的能力。nanopb 的固定容量和回调可用于有界实现，但实际生成结构的 RAM 必须测量。[nanopb](https://jpa.kapsi.fi/nanopb/docs/concepts.html)

**重传规则：** 第一次序列化后缓存整个 Record，同 ID 重传原样发送该字节数组；不能重建对象后重新序列化，不能通过解码后重编码比较请求。Protobuf 不保证跨实现/版本的规范化唯一编码，本协议去重不依赖这种保证。[序列化说明](https://protobuf.dev/programming-guides/serialization-not-canonical/)

### 3.3 单位与定点数

业务标量只允许 `bool / int / enum / text / bytes`。工程数值采用：

```text
physical_value = raw_integer × 10^decimal_exp，单位由描述符给出
```

例：增益 `raw=-1250, exp=-2, unit="dB"` 表示 `-12.50 dB`；Q 值 `raw=707, exp=-3, unit="1"` 表示 `0.707`。范围、步进、默认值均使用相同 raw 单位，步进合法性为 `(raw-min) % step == 0`。

系统显示用 0–100 档位与 dB 增益是不同参数，不能假定线性换算。静音使用独立布尔值，不用最小增益或负无穷哨兵表示。

## 4. 完整业务报文 Record

**Record 是 UCP 一次完整收发的业务报文**。Payload 只包含方法的数据；Record 在它外面增加消息类型、方法、会话、序号、长度及校验。

```text
Record（完整业务报文，按以下顺序连续编码）
├─ Header 固定头：20 bytes
│  └─ 类型、方法、会话、序号、Payload 长度、结果代码
├─ Payload 业务内容：payload_len bytes
│  └─ 由 kind、method、status 选择的 Protobuf 消息
└─ CRC32C 校验：4 bytes
   └─ 校验前面的完整 Header 和 Payload

总长 = 20 + payload_len + 4 = 24 + payload_len bytes
```

| 概念            | 是什么                                             | 接收时怎么使用                                                       |
| --------------- | -------------------------------------------------- | -------------------------------------------------------------------- |
| Header，固定头  | 每条 Record 开头固定 20 bytes 的控制信息           | 知道这条消息属于哪个会话、哪次请求、哪个方法                         |
| kind            | 消息类别                                           | 区分 Request、Response、Event、Sample，见第 4.3 节                   |
| method          | 具体操作/上报编号                                  | 同为 Request，PING 和 WRITE 是不同 method；据此选择 Payload 解码类型 |
| Payload         | 方法对应的业务字段                                 | WRITE 解码为 WriteRequest；PING 请求没有字段，因此长度为 0           |
| status          | Response 的业务结果代码                            | OK 时按方法成功响应解码；非零时按 ErrorDetail 解码                   |
| CRC             | 根据头和 Payload 算出的损坏检测值                  | 收齐后重新计算并比较；不一致就不执行业务，不是加密或认证             |
| 信封 / Envelope | 本文对承载消息类别、会话等公共信息的外层结构的称呼 | 当前 Record 已承担这个作用；不要再给 Payload 包一层 Envelope         |

所有传输共用如下固定头。固定头所有多字节**整数**为 little-endian；不透明字节字段保持原顺序。

little-endian 即“小端”：低位字节在前，例如固定头中的 u16 数值 `0x0021` 编为 `21 00`。这个规则只管固定头和 Segment 头中的整数，不用于手工改写 Protobuf 内部编码或 ID 原始字节。

|           偏移 |      字节数 | 字段             | 定义                                                    |
| -------------: | ----------: | ---------------- | ------------------------------------------------------- |
|              0 |           1 | `wire_version` | 本新协议首版为 1                                        |
|              1 |           1 | `kind`         | 1=Request，2=Response，3=Event，4=Sample                |
|              2 |           2 | `method`       | 方法或事件编号                                          |
|              4 |           8 | `session_id`   | HELLO 请求为全零，其余见会话规则                        |
|             12 |           4 | `id`           | Request/Response 为 request_id；Event/Sample 为各自序号 |
|             16 |           2 | `payload_len`  | Protobuf 字节数，允许 0                                 |
|             18 |           2 | `status`       | 仅 Response 可非零；其余必须为 0                        |
|             20 | payload_len | `payload`      | 由方法确定的 Protobuf 消息                              |
| 20+payload_len |           4 | `crc32c`       | CRC-32C，小端存储                                       |

`record_len = 24 + payload_len`。最小 Record 24 bytes。单条 Record 硬上限 4096 bytes；双方必须至少支持 512 bytes，默认建议 1024 bytes，BLE 小 MTU 建议使用 512。

方向固定：上位机只发送 Request；设备只发送 Response、Event、Sample。Response 的 method/id 必须与请求一致，普通响应的 session_id 也必须一致；HELLO 成功响应分配新 session_id 是唯一例外。主机只完成当前匹配的请求，迟到的其他 Response 不更新当前操作结果。未知 Event/Sample 方法可丢弃；错误方向或 kind/method 组合是信封错误。

Event 与 Sample 都不要求上位机业务 Response。订阅的开启/关闭仍使用 Request/Response；BLE 的底层确认不等于 UCP 业务响应。

不定义 magic 扫描、可变头、加密标志或任意头扩展。三种承载均有消息/分片边界；坏包按边界丢弃，不能在坏包内部扫描出一条“命令”。`wire_version` 是这个新协议自己的格式编号，不是旧协议版本。

### 4.1 CRC 的精确定义

- 名称：CRC-32C / Castagnoli。
- 正向多项式 `0x1EDC6F41`；反射实现多项式 `0x82F63B78`。
- `init=0xffffffff, refin=true, refout=true, xorout=0xffffffff`。
- 输入为从偏移 0 起的全部固定头与 Payload，不包括 CRC 字段、分片头、Report ID 或 HID padding。
- 校验向量：ASCII `123456789` → `0xe3069283`；写入报文的四字节为 `83 92 06 e3`。

USB、BLE、TCP 自身已经有差错检测。保留统一的 4-byte CRC，是为了检测跨适配器重组或固件缓冲处理造成的 Record 损坏，代价是每条报文多 4 bytes；它不是重传层。

### 4.2 解析顺序

1. 在传输适配器中检查长度上限，重组成有边界的 Record。
2. 检查最小长度、`24 + payload_len == 实际长度`、上限。
3. 校验 CRC，再检查 wire version、kind、status 和会话。
4. 对有效 Request 信封先做序号检查与字节去重；新 ID 先预留缓存。缓存响应可直接重发。
5. 按方法映射严格解码 Protobuf，检查方法字段和资源上限，再进入业务校验与执行。已知方法的 Protobuf 或业务字段错误返回缓存的 INVALID_ARGUMENT，仍消耗本次 request_id。

CRC、长度、kind 等基本信封错误不得触发任何业务动作，也不根据未验证的 ID 返回业务错误。WebSocket 关闭该连接；HID/BLE 丢弃该 Record、清空对应重组器，等待正常重传。连续三条此类错误应终止逻辑会话。CRC 正确且有有效 Request 信封的字段错误返回第 11 节错误。

### 4.3 四种消息，谁发给谁

| kind        | 方向           | 什么时候使用                                   | 接收方要不要回复业务 Response                                 | 例子                                               |
| ----------- | -------------- | ---------------------------------------------- | ------------------------------------------------------------- | -------------------------------------------------- |
| Request，1  | 上位机 → 设备 | 上位机发起查询、修改、保存、加载或订阅操作     | 设备要返回这次请求的最终 Response；传输损坏/断连按第 7 章恢复 | PING、READ_GROUP、WRITE、SUBSCRIBE_STATE           |
| Response，2 | 设备 → 上位机 | 返回对应 Request 的成功或失败结果              | 上位机不再回复 Response                                       | WRITE 成功返回实际值和修订号；失败返回 ErrorDetail |
| Event，3    | 设备 → 上位机 | 已订阅的设备状态发生变化，需要提示缓存可能过期 | 不回复；必要时另外发 READ_GROUP 获取最新值                    | STATE_INVALIDATED；不是 debug 日志                 |
| Sample，4   | 设备 → 上位机 | 已开启电平/频谱订阅，设备提供新的测量结果      | 不回复，不补发过期采样                                        | METER_SAMPLE、SPECTRUM_SAMPLE                      |

Request 和 Response 通过相同的 method、request_id 关联。例如 `kind=Request, method=WRITE, id=18` 的结果是 `kind=Response, method=WRITE, id=18`。Event/Sample 不用这个请求 ID 来等待主机确认。

**“订阅”是上位机请求设备以后按约定主动上报。** 订阅开关自身是一次 Request/Response；订阅成功后的每条上报是独立 Event 或 Sample。三种订阅方法的区别见第 9.6 节。

### 4.4 容量符号速查

| 符号 | 表示什么                                   | 在哪里取得                                            | 如何使用                                                  |
| ---- | ------------------------------------------ | ----------------------------------------------------- | --------------------------------------------------------- |
| L    | 一条完整 Record 的最大字节数，包含头和 CRC | HELLO.max_record，512…4096                           | 任意单条 Record 均须 <=L；Payload 最多 L-24 bytes         |
| M    | BLE 一次 Characteristic value 可用字节数   | HELLO.ble_value_capacity，20…512；启动阶段先用 20    | 每片还要扣除 8-byte Segment 头，因此 chunk 最多 M-8 bytes |
| N    | 当前频谱整条曲线的固定点数                 | SpectrumDescriptor.point_count，1…4096               | 上位机收齐 N 个最终电平后才发布完整曲线                   |
| P    | 当前频谱订阅每块承载的点数                 | SubscribeSpectrumResponse.chunk_points，1…min(128,N) | 一帧按 0、P、2P…下标分块，末块可不足 P 点                |

容量协商不是测速：支持一条 1024-byte Record，不表示链路能在某个固定时间内传完它。字节容量 L/M 与频谱点数 N/P 也不是同一种单位。

## 5. HID/BLE 分片

**Segment 是完整 Record 被拆开后的一片**，加上这片自己的 8-byte 分片头。它解决“一条业务报文放不进一次 HID/BLE 传输”的问题；不定义新的参数操作。

| 方式             | 是什么、在哪里做                                                                             | 接收方怎么恢复                                              |
| ---------------- | -------------------------------------------------------------------------------------------- | ----------------------------------------------------------- |
| 传输分片 Segment | HID/BLE 适配器把一条 Record 的原始字节拆开，每片附 transfer_id、offset、total_len、chunk_len | 先拼回同一条 Record，再统一检查 CRC、解码 Payload、执行业务 |
| 方法分页         | 上位机多次调用 LIST_GROUPS、READ_GROUP 等，每次是独立 Request/Response                       | 按响应游标读下一页；动态状态另外核对修订号                  |
| 频谱分块         | 设备把一整帧 N 个电平拆成多条 SPECTRUM_SAMPLE Record                                         | 用 subscription_id、frame_id、first_bin 组装完整曲线        |
| 页面文件分块     | 上位机按压缩文件 offset 多次调用 READ_UI_CHUNK                                               | 按字节位置拼好整份 gzip，再校验、解压                       |

这些操作可以叠加：一帧频谱有两条 Sample Record，每条 Record 在 BLE 上又分成很多 Segment。**Segment 不能让单条 Record 超过 L**；超大列表/文件/频谱使用各方法自己的分页或分块。

HID 和 BLE 的每个 Report/Characteristic value 包含一个 Segment。WebSocket 不使用本节封装。

这里的“逻辑通道”指要按顺序独立收发/重组的通路。例如 BLE Control TX 和 Sample TX 是两个通道；同一 Sample TX 内，电平和频谱共用通道。一个通道当前拼一条 Record，不能把另一个通道的片段混进去。

| 偏移 |    字节数 | 字段            | 定义                                               |
| ---: | --------: | --------------- | -------------------------------------------------- |
|    0 |         2 | `transfer_id` | 此方向、此逻辑通道的一次 Record 发送编号，1…65535 |
|    2 |         2 | `offset`      | 本片数据在完整 Record 中的字节偏移                 |
|    4 |         2 | `total_len`   | 完整 Record 长度，24…协商上限                     |
|    6 |         2 | `chunk_len`   | 当前有效片段长度，必须 >0                          |
|    8 | chunk_len | `chunk`       | 原始 Record 字节                                   |

所有分片头整数为小端。`offset + chunk_len <= total_len`，计算必须在至少 u32 宽度中进行。

### 5.1 发送规则

- 一个方向、一个逻辑通道同一时刻只发送一条 Record 的分片；不得交错不同 Record。
- 首片 offset=0；后续片严格连续；末片通过 `offset+chunk_len==total_len` 识别。
- 一条 Record 的所有片使用相同 transfer_id 和 total_len。
- 每次发送新 Record，包括 RPC 重传，换一个 transfer_id。递增后允许从 65535 回到 1；编号只服务于当前重组，不用于业务去重。
- 除末片外按该连接有效承载容量填满片段。
- 不实现分片 ACK、NAK 或选择重传。失败时在请求层重传完整 Record；新 transfer_id 不改变 request_id。

### 5.2 接收状态机

```text
IDLE + 合法 offset=0       → 建立固定容量缓冲，复制首片
ASSEMBLING + 连续片       → 追加；接满 total_len 则交付并回到 IDLE
ASSEMBLING + 新编号首片   → 丢弃未完成 Record，开始新 Record
任意状态 + 孤立后续片     → 丢弃
编号/长度/偏移不一致      → 丢弃当前重组，等待新的首片
5 秒无分片进展           → 丢弃当前重组
90 秒仍未重组完成        → 丢弃当前重组并终止逻辑会话
断连/重新 HELLO          → 清空重组状态
```

当前重组中的重复片，只有编号、total_len、offset、chunk_len 和已收到的字节完全一致时才忽略；不能拼接重叠但不相同的数据。重复片不刷新“有进展”计时器。已完成单片 Record 的重复投递由 RPC/事件序号层处理。

接收端不按 transfer_id 建立无限字典，不缓存乱序片。每个逻辑通道最多一个重组缓冲。段头没有独立 CRC，任何段头损坏最多导致本条 Record 丢失，业务 CRC 和会话检查必须在执行前完成。

### 5.3 一个完整拆片例子

假定要经 HID 发送一条 120-byte Record，Record.id=18，本次 transfer_id=43。每个 Report 的 64 bytes 中，8 bytes 放 Segment 头，因此最多放 56 bytes 原始 Record 数据：

| 分片   | transfer_id | offset | total_len | chunk_len | 承载的 Record 字节                 |
| ------ | ----------: | -----: | --------: | --------: | ---------------------------------- |
| 第一片 |          43 |      0 |       120 |        56 | 下标 0…55                         |
| 第二片 |          43 |     56 |       120 |        56 | 下标 56…111                       |
| 第三片 |          43 |    112 |       120 |         8 | 下标 112…119；Report 剩余空间补零 |

```mermaid
flowchart TB
  R[完整 Record：120 bytes] --> A[第一片：56 bytes]
  R --> B[第二片：56 bytes]
  R --> C[第三片：8 bytes]
  A --> J[按 offset 连续拼接]
  B --> J
  C --> J
  J --> V[收齐 120 bytes 后检查 CRC]
  V --> D[解码并处理一次业务报文]
```

最后一片满足 `112+8=120`，所以接收端知道已收齐，不需要额外“结束包”。如果请求需要重传，发送同一条 Record（id 仍为 18、字节不变），但用新的 transfer_id，例如 44，重新从 offset=0 发送所有片段。设备最终通过 request_id 和原始请求字节去重，避免再次执行。

## 6. 三种传输绑定

“传输绑定”就是约定 UCP 字节具体放到某种连接的哪个接口、哪种消息里。下面这些名称属于连接接口，不是 UCP 新增的业务方法：

| 名称                     | 是什么                                                        | 在 UCP 中怎么使用                                                                     |
| ------------------------ | ------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| HID Report               | HID 接口一次收发的数据单元                                    | 本绑定固定 64 bytes，一个 Report 放一个 Segment                                       |
| GATT Service             | BLE 服务，一组相关通信端点的集合                              | 用项目 Service UUID 找到设备控制服务                                                  |
| Characteristic / value   | BLE 特征是服务内的通信端点；value 是该端点一次读写/通知的数据 | 本协议使用 Control RX、Control TX、Sample TX，各 value 放一个 Segment                 |
| RX / TX                  | 接收 / 发送，本文 BLE 名称以设备为观察方向                    | Control RX 接收上位机请求；Control TX 发响应和事件；Sample TX 发采样                  |
| UUID                     | BLE 服务/特征的类型标识                                       | 帮助找到正确端点，不是某台设备的 device_id                                            |
| ATT MTU                  | BLE ATT 层一次可承载的报文大小                                | 扣掉 ATT 开销后得到 value 容量约束；最终以本会话协商的 M 为准                         |
| Notify / Indicate        | BLE 设备主动发送数据的两种底层方式；Indicate 带 ATT 确认      | Sample TX 使用 Notify，Control TX 使用 Indicate；都不等同于 UCP Request/Response 语义 |
| CCCD                     | BLE 中控制客户端是否启用某特征通知/指示的配置                 | 主机通过系统 API 开启接收后，才进行相应 UCP 交互                                      |
| WebSocket binary message | 一条有明确边界的 WebSocket 二进制消息                         | 恰好放一条 Record；底层 WebSocket frame 的分割由适配器/库处理                         |

例如 BLE 的 Write with response 完成，只说明某次底层写操作得到确认；此时设备可能还没收齐完整 Record，更谈不上 EQ 已应用。业务成功仍要等 UCP 的 Response。

### 6.1 USB HID

核心绑定使用一个专用厂商自定义 HID 接口：

- Usage Page=`0xff60`、Usage=`0x0001`，作为本项目建议值；正式 VID/PID 由硬件产品清单给出。
- 一个 Input Report（设备→主机）和一个 Output Report（主机→设备）。
- 本绑定采用**无编号 Report**，Report 数据长度 64 bytes，无 Report ID 描述项；USB interrupt IN/OUT 端点建议各 64 bytes。
- 64 bytes 中最多 8-byte Segment 头 + 56-byte chunk。末尾未使用字节发送为 0，接收方按 chunk_len 忽略 padding，不能裁去有效数据中的零。
- 每次主机写入和每次设备 Input Report 都恰好一个 Segment；不把 Report 当成无限字节流。

主机 API 的缓冲约定由适配器消化：WebHID 使用 `sendReport(0, data64)`；hidapi 的 `hid_write` 需要前置一个 `0x00`，调用缓冲为 65 bytes；这一前导零不是 Record 或 Segment 的字节。普通 hidapi 无编号 Input Report 读取按其 API 返回真实数据；不能机械地将每个读缓冲都删去第一字节。[hidapi API](https://libusb.info/hidapi/group__API.html)

同一 HID 接口只支持一个活动主机会话。应用侧需防止两个本机进程同时打开/写入同一接口。USB 设备通常无法直接感知用户进程关闭 handle，不能只靠 USB 插拔识别会话；session_id 和 HELLO 负责逻辑隔离。

若硬件需要有编号、多接口或其他 Report 长度，应形成明确的产品 HID 描述符绑定并单独验收，不得让两端各自猜测“64 bytes 是否含 Report ID”。

### 6.2 BLE GATT

以下是此设计新分配的项目 UUID 建议值，正式冻结后不得随固件构建变化：

| 项目            | UUID                                     | 属性                |
| --------------- | ---------------------------------------- | ------------------- |
| Service         | `7e8d1000-6f5b-4a21-9c34-2d9b7e816a50` | 自定义服务          |
| Control RX      | `7e8d1001-6f5b-4a21-9c34-2d9b7e816a50` | Write with response |
| Control TX      | `7e8d1002-6f5b-4a21-9c34-2d9b7e816a50` | Indicate，含 CCCD   |
| Sample TX，可选 | `7e8d1003-6f5b-4a21-9c34-2d9b7e816a50` | Notify，含 CCCD     |

Control TX 承载 Response 和 Event；Sample TX 承载电平与频谱 Sample，只要实现 bit 1 或 bit 2 就必须提供。两条 TX 各有独立 Segment 重组器；同一 Sample TX 上的 Record 不交错分片。服务访问不要求认证、绑定或加密权限；不设计配对密码协议。

连接顺序：连接 GATT → 发现服务/特征 → 安装接收回调并启用 Control TX indication → 获取可用容量 → HELLO。**先启用接收，再发 HELLO**。浏览器 API 的 `startNotifications()` 用于启用支持的通知/指示机制，固件的属性和 CCCD 必须与之匹配。

令 `M` 为当前一次 Characteristic value 可发送的字节数，则 `chunk_capacity=M-8`。基线 M=20，即 ATT MTU=23 时可用值容量。通知和指示的值上限受 `ATT_MTU-3` 约束，并须满足本地 API 的实际限制。[Bluetooth ATT 规范](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core-54/out/en/host/attribute-protocol--att-.html)

- 启动和 HELLO 请求/响应均使用 M=20，避免容量协商先有鸡还是先有蛋。
- HELLO 中客户端声明自己**已确认能够收发**的 M；设备取双方与链路限制的最小值。选择范围 20…512。
- Web Bluetooth 通常不提供可移植的 ATT MTU 读取/协商接口：基线声明 20，不能猜测 185/247。原生端使用系统 API 的实际容量。
- HELLO 响应仍按 20 分片。从客户端第一条携带新 session_id 的 Request 开始启用已选 M；设备收到该 Request 后才可按新 M 发数据。
- 重协商 MTU 后，本次会话 M 不增大；若可用容量低于已选 M，重建会话。
- 每次 Control RX write 等待平台 write-with-response 完成，再提交下一片。Control TX 每次 indication 等待 ATT confirmation 后再提交下一片。
- Write 完成和 indication confirmation 都只代表相应传输阶段完成，**不代表 DSP 参数写入成功**；只有 UCP Response 才表达业务结果。
- 基线不启用 write without response，不在没有信用额度/队列协议的情况下开放无线高速灌包。高速批量数据应另立能力配置。

### 6.3 Wi-Fi / WebSocket

- 设备作为 WebSocket server，上位机作为 client；建议端点 `ws://<host>:8080/ucp`。端口允许在发现信息和手动地址中指定，不是硬编码设备身份。
- 子协议为 `ucp.control.1`，HTTP upgrade 时双方必须确认该子协议。连接没有子协议或不匹配时拒绝升级。
- 一个 **WebSocket binary message 恰好一条完整 Record**；不加 Segment 头、不转 Base64、不套 JSON、不混发多条 Record。
- WebSocket continuation frame 由 WebSocket 实现处理；设备库如果逐 frame 回调，适配器必须先按 message 重组。
- 文本消息以 close code 1003 关闭；超过协商上限的 message 以 1009 关闭；其他畸形业务信封以 1002 关闭。
- 对 WebSocket 库本身设置 message 大小上限，不能等库无限收完以后才由 UCP 拒绝。
- 不启用 `permessage-deflate`；不用 TCP ACK 或 WebSocket send 完成推断业务成功。
- 浏览器无法直接发送 WebSocket 原生 Ping 控制帧，所有传输统一使用 UCP PING 检测业务活性。底层 WebSocket Ping/Pong 可以额外存在。
- 上位机检查发送缓冲积压；设备响应优先于事件、事件优先于 Sample。电平与频谱按 Record 边界公平调度，队列有界；合并失效通知、替换未开始的旧采样，不能无限缓存。

WebSocket 提供 message 边界和有序传输；其 frame 不等于业务 message。[RFC 6455](https://www.rfc-editor.org/rfc/rfc6455)

## 7. 会话、序号、重试

本章中的 **RPC（远程过程调用）**就是“上位机发一次 Request，请设备完成一个操作，再接收对应 Response”，不是额外的网络协议或 gRPC 服务。

| 概念            | 是什么                                                                               | 怎么使用                                                              |
| --------------- | ------------------------------------------------------------------------------------ | --------------------------------------------------------------------- |
| 物理/传输连接   | USB 接口、BLE 连接或 WebSocket 连接所提供的收发通路                                  | 先建立通路，再 HELLO；连接成功不代表已完成 UCP 初始化                 |
| 会话 session    | 一轮 HELLO 后，两端共同维护的通信上下文，包含 session_id、能力、容量、请求序号和订阅 | 后续报文使用该会话标识；新会话重新订阅并同步当前状态                  |
| 未完成/在途请求 | 已交给通信层处理，但还没有得到最终结果的请求，包括发送、执行、等响应阶段             | 每会话最多一个；在它结束前不发送第二个新请求                          |
| 请求去重        | 识别“同一请求因响应丢失而重发”，避免重复执行业务                                   | 设备保存最近请求与结果，相同 ID 和完整字节返回原结果                  |
| 超时重传        | 未知请求结果时，再次传输同一份请求                                                   | 同会话保留 ID 和 Record 原字节；HID/BLE 只更换 transfer_id            |
| 业务再次尝试    | 已收到明确结果后，依据最新情况发起另一次操作                                         | 例如 BUSY 后等待再尝试，使用新 request_id；不能误用旧 ID 期待结果改变 |
| RTT             | 一次请求发出到相应响应到达的往返耗时                                                 | 客户端根据实测耗时调整发送节奏；不是每帧音频的处理时间                |

### 7.1 HELLO 与会话

物理连接建立后先 HELLO，wire_version=1、session_id=全零、id=1。设备在成功 Response 头中给出非零 session_id，并在 body 中原样回显客户端 8-byte `hello_nonce`。

`hello_nonce` 是本次打开尝试的关联值，不是安全挑战。重试 HELLO 必须复用完整请求字节；新连接尝试生成新 nonce。

设备必须保证 session_id 在旧报文可能残留的范围内不复用，建议使用持久化启动计数与会话计数组合或可靠的 64-bit 随机值；boot_id 在重启后改变。若无法提供合格随机源，使用持久化单调计数方案，不得每次从固定 session_id=1 开始。

同一物理连接上、同一 nonce、相同 HELLO 请求在未被另一个 HELLO 替换前返回原协商结果，不能创建第二个会话。HELLO 重试响应头仍为原 session_id。客户端依据 id=1、method=HELLO、nonce 一起识别，旧 nonce 响应全部忽略。

HID 收到新 nonce 的 HELLO 时替换该接口旧会话；BLE/WS 每个连接有自己的会话，新 HELLO 重置该连接。旧会话已开始的业务操作不会因为替换会话而“倒退”，其结果通过重新读状态确认。

HELLO 失败使用零 session_id 的 Response，body 含回显 nonce（若能解码）及错误详情；不建立会话。未知 wire version 不进入此 HELLO 格式，关闭/终止该逻辑连接。

### 7.2 基线只允许一个未完成请求

每个会话最多一个未完成 Request。HELLO 成功后下一条 Request 的 id=2，此后每完成一个请求递增 1。所有请求都有一个最终 Response；无“某些字段需要响应，另一些字段不需要”的分支。

选择串行 RPC 是有意的：BLE 的可移植控制路径本身受串行 GATT 操作约束，滑条的过期中间值也不值得排队。单个在途请求把固件去重内存限定为最近一条请求和响应；多客户端并行由设备统一调度器处理。未来确有实测需求再设计请求窗口扩展，不能悄悄放宽此规则。

```mermaid
sequenceDiagram
  participant H as 上位机
  participant D as 设备
  H->>D: Request，id=18，WRITE
  Note over H: UI 可以继续预览；通信只保留最新未发送意图
  D-->>H: Response，id=18，成功或确定失败
  H->>D: Request，id=19，下一次操作
  D-->>H: Response，id=19
```

等待 Response 期间，设备可以按已有订阅发送 Event/Sample，它们不是第二个上位机请求。收到 Event 后若需要 READ_GROUP，先安排到客户端调度器，不能越过当前未完成 RPC 直接发送。

### 7.3 设备去重的强制规则

设备为每个会话保留 `last_id`、完整的最近请求字节、执行状态和完整的最终响应：

| 新请求                                           | 处理                                             |
| ------------------------------------------------ | ------------------------------------------------ |
| `id == last_id + 1` 且上条已结束               | 原子预留请求/响应缓存，推进 last_id，再执行业务  |
| `id == last_id` 且全部请求字节一致、上条已结束 | 返回缓存响应，不再执行                           |
| `id == last_id` 且请求相同、仍在执行           | 合并等待，不再次执行，不产生第二个最终结果       |
| `id == last_id` 但字节不同                     | 终止逻辑会话；这是 ID 复用错误                   |
| `id < last_id`                                 | 不执行，返回 REQUEST_RETIRED；不能将其当作新请求 |
| 跳号或上条未结束就发新 id                        | 终止逻辑会话；客户端违反串行 RPC                 |

这里比较完整原始请求字节，不能仅比较 CRC32C，也不能比较解码后重新序列化的字节。响应缓存不得按短 TTL 在活动会话中悄悄丢弃。接收到下一条合法新请求说明客户端已结束处理上一条，可替换缓存。

无论业务成功还是返回 INVALID_ARGUMENT / CONFLICT / BUSY，都是此 request_id 的最终结果并缓存。收到 BUSY 后等待再试，要用**新 ID**；网络重传才用相同 ID。执行前先确认能够保存结果，不能执行完才发现响应无处保存。

当 request_id 达到 `0xffffffff` 后结束会话，不回绕为 1。Event 与 Sample 序号各自独立，从 1 开始，重复/更旧序号忽略，回绕前重建会话。所有 Sample 方法共用该会话的一个 Sample 序号；开启/关闭电平或频谱不重置它。频谱 Payload 内的 frame_id 另用于跨 Record 组帧。

### 7.4 主机超时和结果不确定

先区分三种结果：

| 上位机观察到什么              | 能确认什么                                                                 | 应当怎样处理                                    |
| ----------------------------- | -------------------------------------------------------------------------- | ----------------------------------------------- |
| 匹配的成功 Response           | 该操作已按方法的成功语义完成；WRITE 是运行值已应用，PRESET_SAVE 是已持久化 | 保存结果，结束当前请求，才发送下一请求          |
| 匹配的失败 Response           | 本次被明确拒绝/失败，不能隐藏部分业务提交                                  | 处理 status 和详情；需要再次操作时使用新请求 ID |
| 没收到最终 Response，等待超时 | 不能确定请求没到、仍在执行，还是已执行但响应丢失                           | 按下面的有限重传流程处理，不能直接认定设备没变  |

```mermaid
flowchart TD
  S[发送请求并缓存完整 Record] --> W[按规定等待最终 Response]
  W --> Q{取得匹配的最终响应?}
  Q -->|是| R[按成功或失败结果结束当前请求]
  Q -->|超时| T{仍可同会话安全重传且少于两次?}
  T -->|是| B[确认本次发送器已结束]
  B --> C[原 ID 和原 Record 重传；Segment 换新编号]
  C --> W
  T -->|否| U[outcomeUnknown：结果不确定，关闭连接]
  U --> H[新 HELLO，重新读取状态和相关存储修订号]
  H --> I[依据读回状态与当前用户意图决定后续操作]
```

这个图概括恢复方向，具体超时、分片总时限和发送器停止条件以下列规则为准。`outcomeUnknown` 是上位机记录的结果状态，不是设备返回的错误码。若发送器无法安全停止，也必须关闭连接。

- 同会话、同一未完成请求允许最多两次自动重传，字节完全一致；Segment transfer_id 每次改变。
- HID/WS 普通响应初始等待建议 3 秒；BLE 建议 `max(5秒, 2秒 + ceil(L/(M-8)) × 250毫秒)`，L 为 Record 上限。这是工程默认值，不是链路时延保证。
- `PRESET_SAVE` 的等待至少 10 秒。响应分片到达后使用 5 秒无进展超时与 90 秒 Record 总超时；请求自身的分片发送也有独立 90 秒总上限。
- 超时后不能在尚未完成的同方向 Record 中间插入重传。先停止本次发送并确认本地发送器已结束；无法确认时关闭连接。
- 两次重传仍未取得最终响应，关闭连接，将请求标记为 `outcomeUnknown`，重新 HELLO 和读状态。不能显示“已失败且设备没变”。
- **跨会话不保证一次执行，也不自动重放写入、保存、加载或重置。** 旧请求可能已经生效，只是响应丢失。先读状态/预设修订号，再由当前操作意图决定是否发起新的事务。
- 查询可以在新会话重新发起；重发历史绝对值写入也可能覆盖别人的新修改，不能用“幂等赋值”掩盖此问题。

这是有边界的同会话“最多执行一次”，不宣称跨断电 exactly-once。

### 7.5 活性与恢复

前台无请求时每 2 秒发送 PING。存在待完成请求时不插入 PING。设备 180 秒无合法收发进展可关闭会话；持续业务执行不能无限延长，核心方法执行应有明确终止时间。

App 后台挂起、浏览器休眠、BLE 断连、USB 拔出或 Wi-Fi 切换时停止发送新写入。恢复时重新建立会话、订阅、读取修订号与状态；界面缓存标记为陈旧，不回放挂起期间的滑条队列。

## 8. 参数模型与状态一致性

### 8.1 参数地址

**组（group）是一起管理状态版本的一组相关参数，属性（property）是其中一个具体参数。** 例如一个 EQ 频段是组 41，其中频率是属性 2、增益是属性 3；另一个 EQ 频段可以是组 42，仍用属性 2、3 表示它自己的频率、增益。所以必须用两个 ID 一起定位，单独 property_id=3 不能说明是哪一段的增益。

参数地址为 `(group_id:u16, property_id:u16)`，两者合法范围 1…65535。组与属性 ID 在同一 `model_id` 下固定。

- 组代表一个有独立修订号的设备状态单元，例如一条输出通道、一个 EQ 频段或一个混音矩阵行。
- 字符串 key/path 是稳定的语义名，用于模型描述、文件导入匹配和本地化；高频报文只携带整数 ID。
- 参数地址不依赖 UI 页面和布局。设备可通过第 9.10 节的独立页面资源描述分区、控件及参数绑定；前端使用内置组件渲染，并保留由参数模型生成的通用界面。
- 数据模型分为静态 `Descriptor` 与动态 `State`；读取当前增益不重复传输它的 min/max/step。
- `model_id` 是 16-byte 不透明模型指纹。任何参数地址、单位、类型、默认值、静态约束，或频谱目录/描述符/固定频率表发生变化都必须改变它；同型号不同固件也不例外。它是缓存失效标识，不是身份凭证。

完整字段定义见 [音频参数模型](MODEL.md)。

#### 8.1.1 模型、描述符、当前值与页面文件

| 概念                 | 是什么                                  | 从哪里取得                                                       | 上位机拿来做什么                                                       |
| -------------------- | --------------------------------------- | ---------------------------------------------------------------- | ---------------------------------------------------------------------- |
| 参数模型 Model       | 当前设备整套参数地址和语义规则          | LIST_GROUPS、DESCRIBE_GROUP、LIST_CHOICES；模型指纹由 HELLO 返回 | 知道设备有哪些参数、允许怎样操作                                       |
| 描述符 Descriptor    | 模型中某个组/属性的说明，不是它的实时值 | GroupDescriptor、PropertyDescriptor 等响应条目                   | 知道增益用什么单位、范围、步进，控件能否编辑                           |
| 默认值 default_value | 模型定义的静态初始/重置目标值           | PropertyDescriptor                                               | RESET_PROPERTIES 时使用；不能直接当成设备当前值                        |
| 当前状态 State       | 设备此时认可的参数实际值及修订号        | READ_GROUP、WRITE 成功响应等                                     | 显示设备确认值、构造后续 guard                                         |
| 上位机缓存 Cache     | 上位机保存的描述符或已读状态副本        | 本地内存/磁盘；内容来自设备和已验证资源                          | 减少重复读取；状态副本可能过期，需同步                                 |
| 设备页面资源         | 布局、控件和参数绑定的声明              | GET_UI_INFO、READ_UI_CHUNK，解压后为 JSON                        | 决定参数放在哪个页面、用什么组件显示；不能覆盖模型的类型、范围或真实值 |

“静态”表示同一个 model_id 内不变；“动态”表示调参、面板操作、自动控制时会改变。`.proto` 定义这些消息**怎么编码**，参数模型定义某个 ID **代表什么**，页面文件定义参数 **怎么展示**，三者分别管理。

#### 8.1.2 scope：这些参数属于哪一种保存范围

scope 是参数组描述符中的分类，不是权限或界面页面编号。同组属性使用同一 scope；能不能写由属性 access 决定。

| scope      | 什么样的内容                                       | 读取/修改方式                               | 保存与加载行为                                                      |
| ---------- | -------------------------------------------------- | ------------------------------------------- | ------------------------------------------------------------------- |
| device，0  | 设备级设置，例如模型发布的可即时生效的设备显示名称 | READ_GROUP；可写项用 WRITE                  | SAVE_SETTINGS 显式保存；PRESET_LOAD 不替换这些设置                  |
| preset，1  | 随调音预设切换的参数，如 EQ、输出增益              | READ_GROUP；可写项用 WRITE/RESET_PROPERTIES | PRESET_SAVE 捕获全部这类参数，PRESET_LOAD 一次应用槽位保存值        |
| runtime，2 | 不保存到预设的运行状态，如当前活动槽位             | READ_GROUP；是否能 WRITE 看 access          | 不由 PRESET_SAVE/SAVE_SETTINGS 保存；活动槽位等状态可由操作结果更新 |
| meter，3   | 实时电平测量结果                                   | 描述符可以发现；值通过 METER_SAMPLE 获取    | 不参与参数修订号，不接受 WRITE/RESET，不通过 READ_GROUP 读取        |

频谱有独立 spectrum_id 和 Sample 格式，不为每个频点创建一个 meter 属性。

### 8.2 修订号

修订号是设备维护的**变化计数**，帮助上位机判断自己看到的是不是旧状态。它不表示保存了几份预设，也不是每个参数各自加一的序号。

一个 boot_id 内，设备 `state_rev` 初始为 1。每次实际改变运行状态的原子提交，state_rev 加 1；所有受影响组的 group_rev 设为该次 state_rev。未变化组保持原值。

- 初始 group_rev=1。读操作、校验操作、纯重复赋值不推进修订号。
- 设备面板、自动场景切换、另一个客户端写入都必须走同一提交路径。
- 实时电平、频谱及其订阅不属于配置状态，不推进 state_rev，也不触发 STATE_INVALIDATED。
- 预设文件存储使用独立 `store_rev` 和 `slot_rev`；纯保存/改名不改变运行参数 state_rev。
- 任一计数器接近 u32 上限时，在溢出前终止全部会话、更新 boot_id 并重新发布状态纪元；不能在同一 boot_id 内直接回绕。

例子假定当前 state_rev=12，组 41 的 group_rev=7，组 42 的 group_rev=8：

| 发生什么                              | state_rev | 组 41 的 group_rev | 组 42 的 group_rev | 为什么                                               |
| ------------------------------------- | --------: | -----------------: | -----------------: | ---------------------------------------------------- |
| 读取两个组，未修改                    |        12 |                  7 |                  8 | 读取不改变状态                                       |
| 一条 WRITE 实际改变组 41 的频率和增益 |        13 |                 13 |                  8 | 一次原子提交只推进一次总版本；实际变化组使用新总版本 |
| 再次给组 41 赋完全相同的值            |        13 |                 13 |                  8 | 合法但无变化，不推进版本                             |
| 设备面板随后改变组 42 的参数          |        14 |                 13 |                 14 | 面板与上位机修改走同一套修订号规则                   |

所以组版本可以从 7 跳到 13，不是必须变成 8。不同组的 group_rev 也不必相同。对同一组比较版本前，先确认它们属于同一 boot_id。

### 8.3 WRITE 是原子小事务

这里的事务是“一组一起成立的参数修改”。下面这些词描述它的执行过程：

| 术语                | 是什么                                                                       | 怎么使用                                                                    |
| ------------------- | ---------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| guard，写入前提     | 客户端带来的预期组版本；含义是“只有这个组仍是我看到的版本，才接受本次修改” | 读到 group_rev=7，就在 guards 中带 7；设备当前已变为 9，则 CONFLICT，先读回 |
| 完整影响集合        | 这次操作显式指向的组，以及设备联动还需要修改的组                             | 每个组都需要 guard，且受 max_write_groups 限制                              |
| 候选状态            | 把此次所有目标值放入暂存后形成的“准备应用的完整结果”                       | 在真正修改前检查频率、增益、Q 及当前模式之间是否兼容                        |
| 原子提交            | 对外只呈现整个事务成功或没有提交，正常失败不能留下半份修改                   | 所有校验通过且 DSP 能应用后，统一提交实际值和修订号                         |
| DSP 控制边界        | 固件允许安全切换控制参数的时点                                               | 在此应用已校验的候选值，不在解码到某个字段时立即改变声音处理                |
| 影子参数 / 影子切换 | 先准备另一份参数，再在合适时点一次切换使用的版本                             | 是设备实现原子应用的一种方式，不是线上额外方法                              |
| 权威状态 / 权威镜像 | 设备认可、与 DSP 已应用结果一致的当前状态                                    | READ_GROUP 从它返回当前值；上位机 confirmed 缓存是它的已确认副本            |

guard 只检查版本，**不会锁住设备**。读取之后、写入之前仍可能有面板或其他客户端修改，因此客户端需要处理 CONFLICT；也不能用 validate_only 成功预订以后一定写入成功。

WRITE 包含 guards（预期组修订号）和 entries（绝对值赋值）：

```text
WriteRequest {
  guards: [{group_id: 100, group_rev: 7}],
  entries: [{group_id: 100, property_id: 1, int_value: -1250}],
  validate_only: false  // 可省略
}
```

例：同时更改一个 EQ 频段的频率、增益、Q，一条 WRITE 提交三个属性；不能逐个字段更新到瞬时不一致状态。

执行必须按如下顺序在统一调度器中完成：

1. 验证地址、数据类型、静态范围、步进、写权限、条目数量和报文容量；同一参数不得重复出现。
2. 计算完整影响集合：包含所有显式目标组（即使赋值与原值相同），以及设备端联动需要修改的组。
3. 检查每个受影响组都有 guard，且与当前 group_rev 一致。缺 guard 返回 GUARD_REQUIRED，过期返回 CONFLICT；不得先写一部分。
4. 在暂存区形成候选状态，检查跨字段和当前模式约束。不能静默截断越界数值。
5. 预留最终响应空间；`validate_only=true` 时到此返回校验结果，不改状态、不写 Flash。
6. 在 DSP 控制边界一起应用候选值，确认 DSP 接受后更新权威状态与修订号。
7. 返回最终 Response，标记订阅状态失效。

响应必须报告提交后的修订号与本次显式写入属性的实际值。若 DSP 量化，返回实际 raw 值；量化规则应固定且在模型中表达。衍生联动组返回最新修订号，客户端按组重新读取。

设备必须让 DSP 应用与权威镜像提交形成一个对外可观察的原子点。若 DSP 接口只能逐项写入，应使用影子参数、一次切换或可验证的回滚。做不到时缩小可原子事务范围并返回 ATOMIC_LIMIT，不能假装成功。

`OK` 表示运行参数已应用，不表示写入非易失存储，也不承诺扬声器在同一微秒听到新效果。Flash 只通过显式保存操作修改。

### 8.4 并发写入与界面交互

多个物理连接各有会话，所有写入在设备统一串行提交。先通过 guard 的事务成功，后到的旧修订事务返回 CONFLICT。

滑条策略：界面按屏幕刷新率本地预览；每个参数最多保留一个未发送的最新意图；收到上一条 Response 后再提交下一条。BLE 可将发送目标限制在 10–20 次/秒，HID/WS 初始目标 30 次/秒，并根据 RTT 降低；这些是待硬件测试的调度起点，不是协议吞吐承诺。

松手时最后一个值必须发送并等待确认。冲突时先读最新组状态；只在用户仍然操作该参数时，按最新意图重新构造事务。不能无限重试整个旧状态块。UI 应区分 `confirmed / pending / conflict / outcomeUnknown / stale`。

| 上位机概念                 | 是什么                                                                | 典型场景                                   | 界面/后台怎样处理                                            |
| -------------------------- | --------------------------------------------------------------------- | ------------------------------------------ | ------------------------------------------------------------ |
| confirmed，已确认值        | 最近由有效读取或写入结果确认的设备值；其有效性仍受修订号/连接状态约束 | 设备确认增益为 -3.00 dB                    | 作为已确认基线保存，不能用“已发送”代替确认                 |
| pending，待确认意图        | 用户想要的值，但尚未获得设备最终确认                                  | 手指已拖到 -3.50 dB，上一请求还未结束      | 本地预览可以显示它；未发送部分合并为最新值，不积压历史拖动点 |
| dirty，需刷新标记          | 已知某组缓存可能过期，尚待核实                                        | Event 提示更高组版本或事件序号缺口         | 记录需刷新的组及已知最高版本，安排 READ_GROUP                |
| stale，陈旧状态            | 不能保证当前显示仍代表设备现在的状态                                  | 断连、恢复同步尚未完成，或长期没有完整采样 | 可保留旧显示并标明陈旧；不把它当成新设备值                   |
| conflict，冲突结果         | 写入依据的版本不再满足                                                | 设备返回 CONFLICT                          | 先刷新，再根据当前用户意图决定是否发新事务                   |
| outcomeUnknown，结果不确定 | 无法确认某次操作最终有没有生效                                        | 同会话有限重传后仍无响应                   | 关闭连接并重新同步，不标成“设备确定没变”                   |

这些是客户端需要表达的不同信息，不是新增 wire 枚举，也不是全部互斥的单一状态机。一个控件可以同时保存 confirmed=-3.00 dB 和 pending=-3.50 dB；Event 读回更新前者，不应把后者的拖动预览突然覆盖。

基线不引入排他控制锁或“主控身份”。防误覆盖由 revision guard 完成，这不是认证机制。需要多人独占编辑时，可以以后单独增加有超时的编辑租约能力。

## 9. 核心方法与 Payload 字段

本章说明每个方法什么时候使用、请求带什么、设备返回什么，以及上位机怎样处理结果。字段号与消息类型对应 [ucp.proto](ucp.proto)，不增加新的封装或交互步骤。

**阅读字段表与示例**

- `{field: value}` 是便于阅读的诊断表示，既不是线上 JSON，也不是 ProtoJSON。实际 Payload 是对应消息的 Protobuf 二进制；不再套 Envelope，也不重复携带 Record 头中的 method、kind、session_id、id、status。
- 表中“字段号”是 Protobuf tag 编号，与参数的 group_id/property_id 无关。`u16` 表示 uint32 字段被业务规则限制在 16 位值域，不表示编码固定占两字节；`u32` 即 uint32，带符号参数使用 sint32。
- 除明确注明“可省略”或“条件出现”外，普通单值字段均业务必填。`0`、`false`、空字符串与字段缺失不同；`.proto` 中的 optional 用来保留这种区别。数组是否允许为空，按各方法规定。
- `Empty` 编码后为零字节 Payload；Record 头和 CRC 仍须发送。不是发送字符串 `{}`。
- 下列 RPC 均由上位机发送 Request，设备返回 Response。成功时 `status=OK`，使用表中成功消息；失败时 `status!=0`，一律改用第 11 章的 `ErrorDetail`，不能继续按成功消息解码。
- Event 和 Sample 是设备主动上报，上位机不回复业务 Response。它们使用各自的 Record 序号规则，不占用上位机的请求 ID；订阅它们的控制方法仍是普通 RPC。
- 每个会话仍最多一个未完成 RPC。超时重试沿用原请求 ID 和原完整字节；收到确定的失败响应后，如需再次尝试，使用新请求 ID。具体超时、去重与断连恢复遵守第 7 章。

**方法索引**

| method     | 名称                      | Request 类型                   | 成功 Response / 上报类型        | 能力  |
| ---------- | ------------------------- | ------------------------------ | ------------------------------- | ----- |
| `0x0001` | HELLO                     | HelloRequest                   | HelloResponse                   | 核心  |
| `0x0002` | PING                      | Empty                          | PingResponse                    | 核心  |
| `0x0003` | GET_INFO                  | Empty                          | GetInfoResponse                 | 核心  |
| `0x0010` | LIST_GROUPS               | ListGroupsRequest              | ListGroupsResponse              | 核心  |
| `0x0011` | DESCRIBE_GROUP            | DescribeGroupRequest           | DescribeGroupResponse           | 核心  |
| `0x0012` | LIST_CHOICES              | ListChoicesRequest             | ListChoicesResponse             | 核心  |
| `0x0020` | READ_GROUP                | ReadGroupRequest               | ReadGroupResponse               | 核心  |
| `0x0021` | WRITE                     | WriteRequest                   | MutationResponse                | 核心  |
| `0x0022` | RESET_PROPERTIES          | ResetPropertiesRequest         | MutationResponse                | 核心  |
| `0x0030` | SUBSCRIBE_STATE           | SubscribeStateRequest          | SubscribeStateResponse          | 核心  |
| `0x0040` | LIST_PRESETS              | ListPresetsRequest             | ListPresetsResponse             | bit 0 |
| `0x0041` | PRESET_SAVE               | PresetSaveRequest              | PresetSaveResponse              | bit 0 |
| `0x0042` | PRESET_LOAD               | PresetLoadRequest              | PresetLoadResponse              | bit 0 |
| `0x0043` | PRESET_RENAME             | PresetRenameRequest            | PresetRenameResponse            | bit 0 |
| `0x0044` | SAVE_SETTINGS             | SaveSettingsRequest            | SaveSettingsResponse            | bit 0 |
| `0x0050` | SUBSCRIBE_METERS          | SubscribeMetersRequest         | SubscribeMetersResponse         | bit 1 |
| `0x0060` | LIST_SPECTRA              | ListSpectraRequest             | ListSpectraResponse             | bit 2 |
| `0x0061` | READ_SPECTRUM_FREQUENCIES | ReadSpectrumFrequenciesRequest | ReadSpectrumFrequenciesResponse | bit 2 |
| `0x0062` | SUBSCRIBE_SPECTRUM        | SubscribeSpectrumRequest       | SubscribeSpectrumResponse       | bit 2 |
| `0x0070` | GET_UI_INFO               | Empty                          | GetUiInfoResponse               | bit 3 |
| `0x0071` | READ_UI_CHUNK             | ReadUiChunkRequest             | ReadUiChunkResponse             | bit 3 |
| `0x8001` | STATE_INVALIDATED         | —                             | StateInvalidated，Event         | 核心  |
| `0x8002` | METER_SAMPLE              | —                             | MeterSample，Sample             | bit 1 |
| `0x8003` | SPECTRUM_SAMPLE           | —                             | SpectrumSample，Sample          | bit 2 |

不支持的方法，或本会话未选中相应能力的方法，返回 `UNSUPPORTED_METHOD`；不支持的能力不能只在 UI 隐藏后仍接受命令。

**共用地址、修订号与参数值**

`GroupRevision` 同时用于写入保护、响应与事件。字段相同，含义由所在位置决定：请求 guards 表示“我基于这个组版本操作”；响应或事件表示“设备此时的组版本”。

| 字段号 | 字段      | 类型/约束与含义         |
| -----: | --------- | ----------------------- |
|      1 | group_id  | u16，1…65535；目标组   |
|      2 | group_rev | u32，非零；该组的修订号 |

`ParameterAddress` 只标识参数，不携带参数值：

| 字段号 | 字段        | 类型/约束与含义            |
| -----: | ----------- | -------------------------- |
|      1 | group_id    | u16，1…65535；参数所属组  |
|      2 | property_id | u16，1…65535；组内属性 ID |

参数值有三种消息布局，避免在已有组地址的位置重复传地址：

| 消息               | 用途                               | 地址字段                                  |
| ------------------ | ---------------------------------- | ----------------------------------------- |
| `ParameterValue` | 描述符中的默认值                   | 无地址                                    |
| `PropertyValue`  | READ_GROUP 返回的组内值            | property_id=字段 1；group_id 来自外层响应 |
| `ParameterEntry` | WRITE 条目、写入实际值、电平采样值 | group_id=字段 1，property_id=字段 2       |

三者的 `value` 都是 oneof，**必须且只能选择一个与描述符 type 一致的成员**。线上值直接放在下列字段中，不再包一层 `{value: {...}}`：

| 值字段      | Protobuf 类型 | ParameterValue 字段号 | PropertyValue 字段号 | ParameterEntry 字段号 | 解释                                                              |
| ----------- | ------------- | --------------------: | -------------------: | --------------------: | ----------------------------------------------------------------- |
| int_value   | sint32        |                     1 |                    2 |                     3 | 原始定点整数；物理值 = raw × 10^decimal_exp，须符合 min/max/step |
| bool_value  | bool          |                     2 |                    3 |                     4 | 真正的 true/false，不能用整数值成员代替                           |
| enum_value  | uint32        |                     3 |                    4 |                     5 | LIST_CHOICES 发布的 u16 代码，可为 0；不是列表下标                |
| text_value  | string        |                     4 |                    5 |                     6 | UTF-8 文本；长度不超过描述符 max_bytes，且最多 128 bytes          |
| bytes_value | bytes         |                     5 |                    6 |                     7 | 原始字节；长度不超过描述符 max_bytes，且最多 128 bytes            |

例如 `{group_id:41, property_id:3, int_value:-250}` 表示给一个参数赋绝对 raw 值 -250。若描述符为 dB、decimal_exp=-2，则表示 -2.50 dB；不表示“在现值上减去 2.50 dB”。默认值、当前值和待写值使用相同单位规则，但默认值不能冒充设备当前值。

### 9.1 HELLO

`method=0x0001`。建立一个新会话，协商报文容量与可选能力，并获取设备、启动纪元和模型标识。它不读取完整参数，也不执行认证。

请求：`HelloRequest`。

| 字段号 | 字段               | 类型/约束与含义                                                                                |
| -----: | ------------------ | ---------------------------------------------------------------------------------------------- |
|      1 | hello_nonce        | bytes，恰好 8 bytes；用于关联本轮 HELLO 请求和响应，重试时保持原值                             |
|      2 | max_record         | u16，512…4096；客户端可收发的完整 Record 上限，包含头和 CRC                                   |
|      3 | requested_features | u32 位图；bit 0=预设与设置持久化，bit 1=电平，bit 2=频谱，bit 3=页面资源；0 表示只请求核心方法 |
|      4 | ble_value_capacity | 条件字段：BLE 必填，u16，20…512；客户端可支持的 GATT value 容量；HID/WS 禁止出现              |

成功响应：`HelloResponse`。

| 字段号 | 字段               | 类型/约束与含义                                                                    |
| -----: | ------------------ | ---------------------------------------------------------------------------------- |
|      1 | hello_nonce        | bytes8；原样回显，客户端据此确认响应属于本轮握手                                   |
|      2 | device_id          | bytes16；物理设备的稳定标识，用于区分具体设备                                      |
|      3 | boot_id            | bytes8；本次启动/状态纪元标识，用于判断旧运行状态缓存能否继续解释                  |
|      4 | model_id           | bytes16；参数与能力模型的不透明指纹，模型缓存按它判断是否有效                      |
|      5 | max_record         | u16；双方可支持值的最小值，记为 L；后续每条 Record 均不得超过它                    |
|      6 | selected_features  | u32；requested_features 与设备支持能力的交集；上位机以这个结果决定可调用的可选方法 |
|      7 | max_write_entries  | u16，1…32；单次 WRITE/RESET 的显式参数条目上限，建议默认 16                       |
|      8 | max_write_groups   | u16，1…16，且不大于 max_write_entries；单次事务的完整影响组数上限                 |
|      9 | state_rev          | u32，非零；设备当前运行状态总修订号，不代表已下载所有参数                          |
|     10 | store_rev          | u32；当前持久化目录修订号，无预设能力时为 0                                        |
|     11 | ble_value_capacity | 条件字段：BLE 返回协商后的 M；HID/WS 省略。它是 GATT value 容量，不是 Record 容量  |

HELLO 请求的 Record 使用全零 session_id、id=1；成功响应在 **Record 头**返回新 session_id。不要在 HelloResponse Payload 中另加 session_id。成功后普通请求从 id=2 开始，遵守第 7 章的会话规则。

HELLO 请求和响应必须放入 512-byte 启动 Record 限制。L 在成功响应后生效；BLE 握手按启动 M=20 分片，再按第 5 章切换到协商 M。L 决定一整条报文的容量，M 决定一次 BLE 传输承载多少字节，两者分别生效。

例如上位机请求 `max_record=1024, requested_features=15`，设备只支持 512-byte Record、电平和频谱，则返回 `max_record=512, selected_features=6`；该会话可使用 bit 1、bit 2 方法，不能调用预设或页面资源方法。这里只列出协商字段，完整报文仍须带齐上表的必填字段。

收到成功响应后保存协商结果，再进行 GET_INFO、模型发现、订阅和状态读取。会话资源不足时按第 7 章返回 BUSY；无额外 finish 消息。

### 9.2 PING 与 GET_INFO

#### 9.2.1 PING：检查会话和状态修订号

`method=0x0002`。请求 Payload 为 `Empty`，没有字段。成功 Payload 为 `PingResponse`：

| 字段号 | 字段      | 类型/约束与含义                             |
| -----: | --------- | ------------------------------------------- |
|      1 | state_rev | u32，非零；设备当前运行状态总修订号         |
|      2 | store_rev | u32；当前持久化目录修订号，无预设能力时为 0 |
|      3 | uptime_ms | u32；设备单调毫秒计数，不是 UTC 时间        |

```text
Request  PING：Payload 长度为 0
Response OK：{state_rev:25, store_rev:4, uptime_ms:123456}
```

上位机对比已观察到的 state_rev/store_rev，发现不一致时刷新相关缓存。PING 本身不会返回参数，也不会替代 READ_GROUP 或 LIST_PRESETS。这样即使最后一条 Event 丢失，也有机会发现状态已变化。

前台无请求时按第 7 章每 2 秒发送；存在未完成请求时不插入 PING。uptime_ms 允许模 2^32 回绕，只用模差计算小于 2^31 ms 的间隔；不能通过计数变小直接推断设备重启，启动纪元由 boot_id 区分。

#### 9.2.2 GET_INFO：获取设备展示信息与资源数量

`method=0x0003`。请求 Payload 为 `Empty`。成功 Payload 为 `GetInfoResponse`：

| 字段号 | 字段              | 类型/约束与含义                                            |
| -----: | ----------------- | ---------------------------------------------------------- |
|      1 | vendor            | string，最多 48 UTF-8 bytes；厂商展示名称                  |
|      2 | product           | string，最多 48 UTF-8 bytes；产品展示名称                  |
|      3 | firmware          | string，最多 48 UTF-8 bytes；固件版本展示文本              |
|      4 | serial            | string，最多 48 UTF-8 bytes；序列号展示文本                |
|      5 | max_sessions      | u32，至少 1；设备允许的同时会话数上限，不是当前在线数量    |
|      6 | group_count       | u32；设备参数组总数，具体 ID 和描述符通过 LIST_GROUPS 获取 |
|      7 | preset_slot_count | u32；设备预设槽位数量，包含尚未保存数据的槽位              |
|      8 | spectrum_count    | u32，0…16；设备频谱实例总数，无频谱时也须显式返回 0       |

```text
Request  GET_INFO：Payload 长度为 0
Response OK：{
  vendor:"Example Audio", product:"DSP Demo", firmware:"1.0.0", serial:"DEMO-001",
  max_sessions:2, group_count:15, preset_slot_count:8, spectrum_count:1
}
```

示例名称和数量仅用于说明。资源数量不保证 ID 连续，不能直接把 `1…group_count` 当成地址表。spectrum_count 描述设备实际能力，独立于本会话是否选中 bit 2；可选方法能否调用仍看 HELLO.selected_features。

这些展示字符串不能替代 HELLO 的 device_id、model_id。设备必须在接纳会话前预留内存；超过 max_sessions 时拒绝新会话并返回 BUSY，不抢占其他 BLE/WS 会话，HID 同接口的新 HELLO 替换规则除外。

### 9.3 通用分页

#### 9.3.1 分页怎样前进

列表不能假定一次读完，也不创建服务器端游标对象。上位机把上一页返回的位置带入下一次普通 Request：

| 分页形式                                                                   | 首次请求       | 后续请求                                                     | 结束条件      |
| -------------------------------------------------------------------------- | -------------- | ------------------------------------------------------------ | ------------- |
| 按 ID：LIST_GROUPS、DESCRIBE_GROUP、READ_GROUP、LIST_PRESETS、LIST_SPECTRA | after 字段为 0 | after 字段取上次 next_after，返回严格大于它的 ID，按 ID 升序 | next_after=0  |
| 按位置：LIST_CHOICES、READ_SPECTRUM_FREQUENCIES                            | offset=0       | offset 取上次 next_offset，它是从零开始的条目下标            | next_offset=0 |

按 ID 分页时，有剩余项才返回 `next_after=本页最后一个 ID`，末页返回 0。ID 可以不连续，上位机不得自行加 1 或按页数推算下一游标。按位置分页的 offset 是条目位置；第 9.10 节文件读取的 offset 则是压缩文件字节位置。

本节三个方法的 limit 均为 1…32，表示“本次最多返回多少项”。设备可因 Record 容量少返回；**少于 limit 不代表结束，只有响应游标为 0 才结束**。存在剩余项时至少返回一项；单项也放不下则返回 RECORD_TOO_LARGE，并用 required_record_bytes 说明需要的容量，不能用空页加非零游标让上位机无限循环。

元数据在一个 model_id 下不可变，不需要运行参数的 revision guard。模型变化必须结束会话、更新 model_id 后重新 HELLO。READ_GROUP 和 LIST_PRESETS 的内容会变，另外遵守各自的分页修订号规则。

#### 9.3.2 LIST_GROUPS：发现有哪些参数组

`method=0x0010`。只返回组的静态描述，不返回组内参数当前值。

请求 Payload：`ListGroupsRequest`。

| 字段号 | 字段           | 类型/约束与含义                          |
| -----: | -------------- | ---------------------------------------- |
|      1 | after_group_id | u16；首次为 0，后续使用上一页 next_after |
|      2 | limit          | u32，1…32；本页组数上限                 |

成功 Payload：`ListGroupsResponse`。

| 字段号 | 字段       | 类型/约束与含义                                          |
| -----: | ---------- | -------------------------------------------------------- |
|      1 | groups     | repeated GroupDescriptor；本页组描述符，按 group_id 升序 |
|      2 | next_after | u16；下一次 after_group_id，0 表示结束                   |

数组中的 `GroupDescriptor`：

| 字段号 | 字段            | 类型/约束与含义                                                             |
| -----: | --------------- | --------------------------------------------------------------------------- |
|      1 | group_id        | u16，1…65535；模型内唯一的组地址                                           |
|      2 | kind            | u16；组的语义类型，例如 6=eq_band；与 Record.kind 无关                      |
|      3 | path            | ASCII string，最多 96 bytes；模型内唯一且固定的语义路径，如 eq/music/band/0 |
|      4 | label_key       | ASCII string，最多 48 bytes；供上位机本地化显示的标签键                     |
|      5 | scope           | Scope；0=device，1=preset，2=runtime，3=meter                               |
|      6 | property_count  | u16，1…65535；组内属性数量，不代表属性 ID 连续                             |
|      7 | parent_group_id | 可省略；u16，指向已存在的其他组，无父组时省略，父子关系不能有环             |

scope 决定参数的保存范围：device 用 SAVE_SETTINGS 保存，preset 用 PRESET_SAVE/LOAD 管理，runtime 不存入预设，meter 的值仅通过 Sample 获取。同组属性使用同一 scope，写权限另外由属性的 access 决定。kind 注册表和 path 语法见 [MODEL.md](MODEL.md)。

例如 `LIST_GROUPS {after_group_id:40, limit:1}` 返回组 41，若后面还有组，则 next_after=41；下一次请求使用 after_group_id=41。取得的组描述可按 model_id 缓存。

#### 9.3.3 DESCRIBE_GROUP：读取属性类型、范围和默认值

`method=0x0011`。用于创建控件、校验输入、解释 raw 值；当前参数值另用 READ_GROUP。

请求 Payload：`DescribeGroupRequest`。

| 字段号 | 字段              | 类型/约束与含义                        |
| -----: | ----------------- | -------------------------------------- |
|      1 | group_id          | u16，1…65535；已发现的目标组          |
|      2 | after_property_id | u16；首次为 0，后续取上一页 next_after |
|      3 | limit             | u32，1…32；本页属性描述符数量上限     |

成功 Payload：`DescribeGroupResponse`。

| 字段号 | 字段       | 类型/约束与含义                                  |
| -----: | ---------- | ------------------------------------------------ |
|      1 | group_id   | u16；回显目标组                                  |
|      2 | properties | repeated PropertyDescriptor；按 property_id 升序 |
|      3 | next_after | u16；下一次 after_property_id，0 表示结束        |

数组中的 `PropertyDescriptor`：

| 字段号 | 字段          | 类型/约束与含义                                                      |
| -----: | ------------- | -------------------------------------------------------------------- |
|      1 | property_id   | u16，1…65535；组内唯一的属性地址                                    |
|      2 | key           | ASCII string，最多 48 bytes；组内唯一的语义名，如 gain               |
|      3 | type          | PropertyType；0=bool，1=int，2=enum，3=text，4=bytes                 |
|      4 | access        | Access；0=read，1=read_write                                         |
|      5 | unit          | 条件字段：仅 int 必填；ASCII string，最多 16 bytes，如 dB、Hz        |
|      6 | decimal_exp   | 条件字段：仅 int 必填；sint32，-6…0；物理值 = raw × 10^decimal_exp |
|      7 | min           | 条件字段：仅 int 必填；sint32，允许的最小 raw 值                     |
|      8 | max           | 条件字段：仅 int 必填；sint32，允许的最大 raw 值，须 >=min           |
|      9 | step          | 条件字段：仅 int 必填；uint32，业务范围为正 int32；raw 值步进        |
|     10 | default_value | ParameterValue；read_write 必填，read 可省略；oneof 必须与 type 匹配 |
|     11 | max_bytes     | 条件字段：仅 text/bytes 必填；u16，1…128；值的字节数上限            |
|     12 | choice_count  | 条件字段：仅 enum 必填；u16，1…128；可选代码数量，具体选项另行分页  |
|     13 | label_key     | ASCII string，最多 48 bytes；属性显示标签键                          |

条件不成立的字段禁止出现，例如 bool 描述符不带 min/max/step。每个描述符最多 232 Protobuf bytes。所有可写属性必须有静态默认值；RESET_PROPERTIES 使用它，读取当前值不能使用它。动态跨参数约束在设备处理候选事务时验证，不能在同一 model_id 下悄悄改静态描述符。

以下例子假定组 41 有五个标准 EQ 属性，设备发布的增益范围为 -12.00…12.00 dB、步进 0.01 dB；这些范围只是示例，不是所有设备的固定能力：

```text
Request DESCRIBE_GROUP：{group_id:41, after_property_id:2, limit:1}
Response OK：{
  group_id:41,
  properties:[{
    property_id:3, key:"gain", type:1, access:1,
    unit:"dB", decimal_exp:-2, min:-1200, max:1200, step:1,
    default_value:{int_value:0}, label_key:"eq.gain"
  }],
  next_after:3
}
```

此时上位机知道增益的格式与默认值，但仍不知道设备当前增益。未知 group_id 返回 UNKNOWN_RESOURCE。

#### 9.3.4 LIST_CHOICES：读取枚举可选项

`method=0x0012`。仅用于 type=enum 的属性，例如某个 EQ 频段支持的滤波器类型。

请求 Payload：`ListChoicesRequest`。

| 字段号 | 字段        | 类型/约束与含义                             |
| -----: | ----------- | ------------------------------------------- |
|      1 | group_id    | u16，1…65535；属性所属组                   |
|      2 | property_id | u16，1…65535；枚举属性                     |
|      3 | offset      | u32；按 code 升序排列后，从零开始的条目位置 |
|      4 | limit       | u32，1…32；本页选项数量上限                |

成功 Payload：`ListChoicesResponse`。

| 字段号 | 字段        | 类型/约束与含义                             |
| -----: | ----------- | ------------------------------------------- |
|      1 | choices     | repeated EnumChoice；本页选项，按 code 升序 |
|      2 | next_offset | u32；下一页条目位置，0 表示结束             |

数组中的 `EnumChoice`：

| 字段号 | 字段      | 类型/约束与含义                                       |
| -----: | --------- | ----------------------------------------------------- |
|      1 | code      | u16，0…65535；实际写入 enum_value 的代码，允许不连续 |
|      2 | label_key | string，最多 48 UTF-8 bytes；选项显示标签键           |

枚举 code 可以是 0，因此这里按条目位置分页，不用 0 哨兵的 ID 分页。不能把 UI 选项下标当作 code，也不能把未知 code 映射为第一个选项。

```text
Request LIST_CHOICES：{group_id:41, property_id:1, offset:0, limit:2}
Response OK：{
  choices:[{code:0, label_key:"eq.peak"}, {code:1, label_key:"eq.low_shelf"}],
  next_offset:2
}
下一次请求：{group_id:41, property_id:1, offset:2, limit:2}
```

例子假定还有后续选项；实际数量以设备描述符和分页结果为准。设备只列出该属性真正支持的代码；未知组或属性返回 UNKNOWN_RESOURCE。

### 9.4 READ_GROUP

`method=0x0020`。读取一个非 meter 组的当前参数值，并取得后续 WRITE 所需的 group_rev。它不重复返回类型、单位和范围。

请求 Payload：`ReadGroupRequest`。

| 字段号 | 字段               | 类型/约束与含义                                                 |
| -----: | ------------------ | --------------------------------------------------------------- |
|      1 | group_id           | u16，1…65535；目标组                                           |
|      2 | after_property_id  | u16；首次为 0，后续取上一页 next_after                          |
|      3 | limit              | u32，1…32；本页参数数量上限，可因容量返回更少                  |
|      4 | expected_group_rev | u32，非零；第一页可省略，后续页必填且使用第一页返回的 group_rev |

成功 Payload：`ReadGroupResponse`。

| 字段号 | 字段       | 类型/约束与含义                                                                 |
| -----: | ---------- | ------------------------------------------------------------------------------- |
|      1 | group_id   | u16；回显目标组                                                                 |
|      2 | group_rev  | u32，非零；与本页参数一起原子采集的组修订号                                     |
|      3 | values     | repeated PropertyValue；按 property_id 升序，只带属性 ID 和一个类型匹配的值成员 |
|      4 | next_after | u16；下一次 after_property_id，0 表示该组读取结束                               |
|      5 | state_rev  | u32，非零；采集本页时的设备运行状态总修订号                                     |

第一页省略 expected_group_rev 表示读取当时的状态，不表示读取 revision=0。第一页也可以显式指定预期版本；设备当前 group_rev 不相等时返回 CONFLICT。

分页示例，假定组 41 的属性 1…5 分别是滤波器、频率、增益、Q、启用状态，且读取期间该组保持 revision=7：

```text
Request：{group_id:41, after_property_id:0, limit:3}
Response OK：{
  group_id:41, group_rev:7,
  values:[
    {property_id:1, enum_value:0},
    {property_id:2, int_value:1000},
    {property_id:3, int_value:-250}
  ],
  next_after:3, state_rev:12
}

Request：{group_id:41, after_property_id:3, limit:3, expected_group_rev:7}
Response OK：{
  group_id:41, group_rev:7,
  values:[{property_id:4, int_value:707}, {property_id:5, bool_value:true}],
  next_after:0, state_rev:13
}
```

例中总 state_rev 从 12 变为 13，可以是其他组发生变化；组 41 的 group_rev 没变，两页仍可合成该组快照。若组 41 在两页间改变，第二页返回 CONFLICT，上位机丢弃这次未完成的组快照，从第一页重新读取，不能拼接不同 group_rev 的值。

组快照齐全后更新 confirmed 缓存并保存 group_rev。读取期间若 Event 已提示更高组修订号，继续刷新；用户仍在拖动的 pending 预览按第 9.6 节单独保存。不同组分别读完，并不自动形成同一时刻的全设备快照。

常见失败：组不存在为 UNKNOWN_RESOURCE；meter 组为 INVALID_STATE；分页版本不符为 CONFLICT；单项响应也装不进 L 时为 RECORD_TOO_LARGE。

### 9.5 WRITE 与 RESET_PROPERTIES

#### 9.5.1 WRITE：提交一个或多个参数的绝对值

`method=0x0021`。普通设置、滑条和拖动 EQ 点都使用这个方法。只携带本次需要改变的参数；未列出的属性保留当前值，设备另有模型明确的联动规则时按完整影响集合处理。

请求 Payload：`WriteRequest`。

| 字段号 | 字段          | 类型/约束与含义                                                                                                     |
| -----: | ------------- | ------------------------------------------------------------------------------------------------------------------- |
|      1 | guards        | repeated GroupRevision；非空，最多 max_write_groups；按 group_id 升序且无重复，表示客户端据以提交的组版本           |
|      2 | entries       | repeated ParameterEntry；非空，最多 max_write_entries；按 (group_id,property_id) 升序且无重复，每项只选择一个值成员 |
|      3 | validate_only | bool，可省略，默认 false；true 时仅构造和校验候选状态，不应用到 DSP，不修改运行值或 Flash                           |

guards 必须**恰好覆盖完整影响集合**：所有显式目标组，即使赋值与现值相同，也要带 guard；设备端联动需要改变的其他组也要带 guard。不接受无关 guard。一个组写三个属性只带一个该组 guard，不按属性重复携带。

设备按第 8.3 节依次检查地址、权限、类型、范围、影响集合和 guard，形成完整候选状态，检查跨字段约束并预留响应容量，然后在 DSP 控制边界一次应用。不能把多条目请求解释成逐条执行、遇错停止。

#### 9.5.2 成功结果：MutationResponse

WRITE 和 RESET_PROPERTIES 共用 `MutationResponse`：

| 字段号 | 字段          | 类型/约束与含义                                                                        |
| -----: | ------------- | -------------------------------------------------------------------------------------- |
|      1 | state_rev     | u32，非零；提交后的总修订号；仅校验时为当前总修订号                                    |
|      2 | groups        | repeated GroupRevision；完整影响组的结果修订号，包括衍生联动组；仅校验时仍为当前修订号 |
|      3 | actual_values | repeated ParameterEntry；本次显式写入/重置属性的实际值；仅校验时是候选值，不是已生效值 |
|      4 | applied       | bool；普通成功为 true，validate_only 成功为 false                                      |

`applied=true` 表示运行参数已应用，合法的无变化赋值也返回 true；无变化赋值不推进修订号。它不表示参数已经写入 Flash。发生实际变化时，总 state_rev 加 1，实际变化组的 group_rev 设为该次 state_rev，未变化组保留原修订号。

若 DSP 有模型已说明的量化，actual_values 返回实际 raw 值，上位机据此更新 confirmed。衍生联动组通过 groups 告知修订号，再按组读取实际参数；actual_values 不是全设备参数快照。

`validate_only=true` 成功只说明当次候选状态通过校验，不预留未来提交资格。上位机不能把候选值标成已确认设备值；之后真正 WRITE 时仍检查 guard。

#### 9.5.3 EQ 拖动示例

假定组 41 是 EQ 频段，property_id=2 为频率 Hz、decimal_exp=0，property_id=3 为增益 dB、decimal_exp=-2；所用数值满足设备发布的范围和步进。客户端已确认 group_rev=7，设备当前总 state_rev=12。

```text
Request WRITE，id=18：{
  guards:[{group_id:41, group_rev:7}],
  entries:[
    {group_id:41, property_id:2, int_value:1250},
    {group_id:41, property_id:3, int_value:-350}
  ]
}

Response OK，id=18：{
  state_rev:13,
  groups:[{group_id:41, group_rev:13}],
  actual_values:[
    {group_id:41, property_id:2, int_value:1250},
    {group_id:41, property_id:3, int_value:-350}
  ],
  applied:true
}
```

这次操作将该点设为 1250 Hz、-3.50 dB；未修改的 filter、Q、enabled 不必发送。如果只垂直拖动增益，entries 只需保留 property_id=3，guard 仍需携带。

**设备每条 WRITE 都需要 Response，包括拖动过程中。** UI 可以继续本地预览，通信后台等待当前请求结束，并对尚未发送的意图只保留最新值。下一次写入使用响应中的最新 group_rev；最后一次意图仍要等到确认。不能把大量鼠标事件直接排成待发报文队列，也不能为了追最新值，在未完成请求的重传中改掉 Payload。

#### 9.5.4 RESET_PROPERTIES：把指定参数恢复为模型默认值

`method=0x0022`。请求 Payload 为 `ResetPropertiesRequest`：

| 字段号 | 字段          | 类型/约束与含义                                                                                   |
| -----: | ------------- | ------------------------------------------------------------------------------------------------- |
|      1 | guards        | repeated GroupRevision；与 WRITE 相同，覆盖完整影响集合                                           |
|      2 | targets       | repeated ParameterAddress；非空，最多 max_write_entries；按地址升序且无重复，只指定要重置哪些参数 |
|      3 | validate_only | bool，可省略，默认 false；true 时仅校验恢复默认值后的候选状态                                     |

成功 Payload 为上面的 MutationResponse。默认值由当前 model_id 的 PropertyDescriptor.default_value 决定，请求不携带新值。重置仍须通过权限、guard、跨字段约束和原子容量检查。

```text
Request RESET_PROPERTIES：{
  guards:[{group_id:41, group_rev:13}],
  targets:[{group_id:41, property_id:3}]
}
Response OK：{
  state_rev:14, groups:[{group_id:41, group_rev:14}],
  actual_values:[{group_id:41, property_id:3, int_value:0}], applied:true
}
```

此例假定增益默认值为 0；仅重置该增益，频率和 Q 保留。重置整个 EQ 频段时显式列出需要恢复的属性；重置整个 EQ bank 时也要列出各目标，band 重置不会自动改变 bank.bypass。空 targets 不表示“全部重置”。

#### 9.5.5 失败、容量与重试

| 情况                                       | 结果                         | 上位机处理                                                                   |
| ------------------------------------------ | ---------------------------- | ---------------------------------------------------------------------------- |
| 组或属性不存在、属性只读                   | UNKNOWN_RESOURCE / READ_ONLY | 根据模型定位问题，不能把失败当成已应用                                       |
| 值成员不匹配、字段缺失或组合非法           | INVALID_ARGUMENT             | 修正请求结构                                                                 |
| 数值、步进、长度或枚举代码不合法           | OUT_OF_RANGE                 | 根据描述符与错误位置修正输入，不反复发送同一非法值                           |
| 未覆盖完整影响组                           | GUARD_REQUIRED               | 获取所需组状态，再构造具有完整 guard 的新事务                                |
| guard 已过期                               | CONFLICT                     | 读取最新组；仅在用户仍操作该参数时按最新意图构造新事务，不自动重放整块旧状态 |
| 当前资源不能接纳                           | BUSY                         | 本次未提交；按 retry_after_ms（如有）和交互状态决定后续尝试                  |
| 条目数、影响组数或完整结果响应超出原子能力 | ATOMIC_LIMIT                 | 缩小本次事务；多批提交只能承诺各批原子，不能假装整体原子                     |

这些是确定的业务失败，不能隐藏部分提交。预估 actual_values 或联动组列表放不进 L 时，设备必须在应用前返回 ATOMIC_LIMIT，不能先应用再截断响应。

**超时与失败响应不同**：超时可能是请求没到，也可能是设备已提交但响应丢失。按第 7 章在同一会话重传原请求 ID 和原完整字节，设备去重并返回原结果；多次超时后进入 outcomeUnknown 并重新同步，不能自动跨会话重放写入。松手后的最后一次失败或超时同样不能标为“已同步”。

### 9.6 SUBSCRIBE_STATE

**SUBSCRIBE_STATE 的作用是让设备主动告诉当前上位机“参数状态变了，请检查你的缓存”，不是开启 debug 日志。** 这是事件订阅；电平和频谱是另外两种采样订阅：

| 上位机发起的订阅方法 | 后续由谁发送什么                       | 什么时候发送                                                 | 上位机收到后做什么                                |
| -------------------- | -------------------------------------- | ------------------------------------------------------------ | ------------------------------------------------- |
| SUBSCRIBE_STATE      | 设备发送 STATE_INVALIDATED，kind=Event | 订阅范围内的状态变化时，按间隔合并通知；不是无变化也定时发送 | 对照组/总修订号检查缓存，需要时再读当前参数或目录 |
| SUBSCRIBE_METERS     | 设备发送 METER_SAMPLE，kind=Sample     | 开启后按实际采样发送节奏提供电平                             | 解码最终值并更新电平表，不再逐条询问当前电平      |
| SUBSCRIBE_SPECTRUM   | 设备发送 SPECTRUM_SAMPLE，kind=Sample  | 开启后按实际节奏发送完整频谱帧的各块                         | 按固定频率表组帧并显示，不再为每个频点请求参数    |

三种订阅开关都要等待设备的 Response；后续每条 Event/Sample 都不需要上位机 Response。订阅属于当前会话，重连后按界面需要重新建立；它不自动保存到设备预设。

#### 9.6.1 开启、替换和关闭状态订阅

`method=0x0030`。订阅设备状态的失效通知，便于发现设备面板、自动控制、其他客户端等来源造成的变化。每次成功调用替换当前会话原订阅，不累加组列表，也不改变其他会话的订阅。

请求 Payload：`SubscribeStateRequest`。

| 字段号 | 字段            | 类型/约束与含义                                                                                                |
| -----: | --------------- | -------------------------------------------------------------------------------------------------------------- |
|      1 | enabled         | bool；true 开启/替换订阅，false 关闭                                                                           |
|      2 | group_ids       | packed repeated uint32，业务值域 1…65535，最多 32 个且无重复；启用时空数组表示所有非 meter 组，关闭时必须为空 |
|      3 | min_interval_ms | u32，100…5000；请求的最小通知间隔，窗口内可合并变化；关闭时必须给 100                                         |

成功 Payload：`SubscribeStateResponse`。

| 字段号 | 字段               | 类型/约束与含义                                 |
| -----: | ------------------ | ----------------------------------------------- |
|      1 | state_rev          | u32，非零；订阅响应逻辑时点的运行状态总修订号   |
|      2 | store_rev          | u32；该时点的持久化目录修订号，无预设能力时为 0 |
|      3 | actual_interval_ms | u32；设备采用的通知间隔，不得小于请求值         |

设备在产生成功响应的逻辑时点之前完成订阅安装。这个响应确认订阅结果并给出修订号，**不包含全量参数，也不把本地缓存自动变成有效**。

```text
订阅所有非 meter 组：{enabled:true, group_ids:[], min_interval_ms:100}
成功响应：{state_rev:14, store_rev:4, actual_interval_ms:100}

替换为只订阅两个组：{enabled:true, group_ids:[41,42], min_interval_ms:200}
关闭：{enabled:false, group_ids:[], min_interval_ms:100}
```

“所有组”排除 meter scope。显式订阅 meter 组返回 INVALID_ARGUMENT；读取其值应使用 SUBSCRIBE_METERS，不使用状态订阅或 READ_GROUP。

#### 9.6.2 STATE_INVALIDATED：设备上报缓存失效

`kind=Event，method=0x8001`。Payload 为 `StateInvalidated`，上位机不回复 Response：

| 字段号 | 字段                  | 类型/约束与含义                                                                                       |
| -----: | --------------------- | ----------------------------------------------------------------------------------------------------- |
|      1 | state_rev             | u32，非零；通知所反映的运行状态总修订号                                                               |
|      2 | groups                | repeated GroupRevision，最多 16 组；需要刷新的订阅组及其最新修订号；all_subscribed_groups=true 时为空 |
|      3 | all_subscribed_groups | bool；true 表示全部订阅组的缓存需要检查/刷新，不能只处理 groups                                       |
|      4 | store_rev             | u32；持久化目录修订号，供上位机发现预设目录/保存状态变化                                              |

```text
Event：{
  state_rev:15, groups:[{group_id:41, group_rev:15}],
  all_subscribed_groups:false, store_rev:4
}
→ 组 41 的已知版本较旧时，安排 READ_GROUP 获取当前值。

Event：{
  state_rev:16, groups:[], all_subscribed_groups:true, store_rev:4
}
→ 将全部订阅组标为需要刷新；空 groups 不表示没有变化。
```

Event 不携带新的参数值。这里的“刷新”是上位机另发正常 READ_GROUP 请求，不是对 Event 的 Response；如果已有 RPC 未完成，就交给统一调度器排程。store_rev 更新时还应刷新相应持久化缓存，预设目录通过 LIST_PRESETS 获取。

这是**状态失效提示**，不是必须逐条重放的增量日志：

- 窗口内可合并多次改变，每组只保留最新修订号；最多携带 16 组。超出容量直接置 all_subscribed_groups=true，组数组为空。
- 事件重复/旧序号忽略；发现事件序号缺口，将全部订阅组标脏。
- 主机根据事件中的组修订号读最新值；事件可以晚于其对应 WRITE Response 到达，较旧事件不能使缓存倒退。
- 不因事件丢失重做 WRITE。每次 PING 对比 state_rev/store_rev，若与已观察值不符，主动刷新相关缓存；不能只靠下一个事件发现最后一次丢包。
- 首次连接必须**先订阅，再读状态**；读取期间记录每组最高脏修订号。读到的 group_rev 达不到该值就继续刷新。
- 同步确认后保存 confirmed 值；用户拖动中的 pending 预览单独存放，不能用异步读回把手指下的值突然覆盖。

实现可以每个会话只保存一个 pending-all 标志和最新总修订号，不需要为每次状态变化分配事件对象。失效通知不是审计日志。

#### 9.6.3 从设备变化到界面刷新的流程

以下例子假定上位机已订阅组 41，并完整读过该组，缓存 group_rev=7；随后设备面板修改该组，设备组修订号变为 9：

```mermaid
sequenceDiagram
  participant P as 设备面板或自动控制
  participant D as 设备
  participant H as 上位机通信后台
  participant U as 上位机界面
  P->>D: 修改组 41 的参数
  D->>D: 应用新值并更新组修订号为 9
  D-->>H: Event：STATE_INVALIDATED，组 41，group_rev=9
  H->>H: 缓存版本 7 较旧，标记组 41 需要刷新
  Note over H: 等当前未完成 RPC 结束；无需回复 Event
  H->>D: READ_GROUP，从第一页读取组 41
  D-->>H: 当前参数值和 group_rev；需要时继续分页
  H->>H: 收齐同组版本快照，检查读取期间有无更新通知
  H->>U: 更新 confirmed 值；保留仍在拖动的 pending 预览
```

READ_GROUP 是新的一次普通请求，不是 Event 的应答。多条通知可以合并成一次刷新需求，无需收到一个 Event 就立即排一整套重复读取。

如果本地所需参数已确认、缓存完整有效，且组版本已等于或新于通知版本，可以跳过重复读取。**只有一个较新的 group_rev，却没有相应参数值，不代表该组缓存已同步。** 例如 WRITE 响应只返回显式修改项的实际值，不能借此把原本缺失的其他属性标成已读。

### 9.7 预设能力（feature bit 0）

本节操作的是**设备中的固定预设槽位和设备设置持久化**。上位机本地数据库及导出文件的管理不属于这些方法的 Payload；设备槽位 ID 也不是本地预设 ID。

**槽位（slot）就是设备提供的一个预设保存位置，可以理解为一个带固定编号的“存档格”。** slot_id 是逻辑编号，不是 Flash 物理地址；槽位名称可以改，编号保持不变。例如槽位 1 保存“人声”，槽位 2 保存“重低音”，空槽位也有编号。

| 对象/动作               | 数据在哪里                      | 做什么、使用哪个方法                                                     |
| ----------------------- | ------------------------------- | ------------------------------------------------------------------------ |
| 当前运行参数            | 设备当前运行状态                | WRITE 修改后生效，READ_GROUP 读取；不因普通写入自动保存到槽位            |
| 保存到设备槽位          | 设备 Flash 中指定 slot_id       | PRESET_SAVE 捕获当前全部 preset scope 参数；已有内容则覆盖该槽位         |
| 加载设备槽位            | 从设备 Flash 读取到设备运行状态 | PRESET_LOAD 一次应用该槽位的 preset scope 参数，成功后上位机读回更新界面 |
| 保存设备设置            | 设备 Flash 中的设备设置存储     | SAVE_SETTINGS 保存 device scope，不选预设槽位                            |
| 上位机本地预设/分享文件 | 上位机本地存储或导出文件        | 文件导入按第 10.3 节校验、分批 WRITE；它不天然对应某个设备 slot_id       |

```mermaid
flowchart TB
  H[上位机调参意图] -->|WRITE| R[设备当前运行参数]
  R -->|READ_GROUP| C[上位机已确认参数缓存]
  R -->|PRESET_SAVE：捕获 preset 参数| S[设备 Flash 预设槽位]
  S -->|PRESET_LOAD：一次应用 preset 参数| R
  R -->|SAVE_SETTINGS：捕获 device 参数| D[设备 Flash 设置存储]
```

“保存”使以后可以恢复这套值；“加载”使设备现在开始使用已保存的值。PRESET_SAVE 不等于 PRESET_LOAD，修改普通参数成功也不等于上述两种持久化保存成功。

slot_id 为 1…65535，名称与槽位 ID 分离。每个槽位从 slot_rev=1 开始，store_rev 从 1 开始；未保存槽位仍有描述和修订号。三个修订号分别保护不同对象：

| 修订号    | 保护对象                               | 常见来源                                 |
| --------- | -------------------------------------- | ---------------------------------------- |
| state_rev | 当前运行参数整套状态                   | PING、READ_GROUP、MutationResponse 等    |
| slot_rev  | 某个预设槽位的内容/名称                | LIST_PRESETS、PRESET_SAVE、PRESET_RENAME |
| store_rev | 整个持久化目录，包括预设和设备设置提交 | PING、LIST_PRESETS、保存响应等           |

#### 9.7.1 LIST_PRESETS：读取设备预设目录

`method=0x0040`。请求 Payload 为 `ListPresetsRequest`：

| 字段号 | 字段               | 类型/约束与含义                                                 |
| -----: | ------------------ | --------------------------------------------------------------- |
|      1 | after_slot_id      | u16；第一页为 0，后续取上一页 next_after                        |
|      2 | limit              | u32，1…32；本页槽位数量上限                                    |
|      3 | expected_store_rev | u32，非零；第一页可省略，后续页必填且使用第一页返回的 store_rev |

成功 Payload：`ListPresetsResponse`。

| 字段号 | 字段       | 类型/约束与含义                                        |
| -----: | ---------- | ------------------------------------------------------ |
|      1 | store_rev  | u32，非零；本页对应的持久化目录修订号                  |
|      2 | slots      | repeated PresetDescriptor；按 slot_id 升序，包括空槽位 |
|      3 | next_after | u16；下一次 after_slot_id，0 表示目录结束              |

数组中的 `PresetDescriptor`：

| 字段号 | 字段     | 类型/约束与含义                                      |
| -----: | -------- | ---------------------------------------------------- |
|      1 | slot_id  | u16，1…65535；设备固定槽位 ID                       |
|      2 | slot_rev | u32，非零；此槽位的当前修订号，空槽位也有            |
|      3 | name     | string，最多 48 UTF-8 bytes；显示名称，不用作地址    |
|      4 | has_data | bool；是否已经保存预设数据，false 时不能 PRESET_LOAD |

```text
Request：{after_slot_id:0, limit:2}
Response OK：{
  store_rev:4,
  slots:[
    {slot_id:1, slot_rev:2, name:"人声", has_data:true},
    {slot_id:2, slot_rev:1, name:"", has_data:false}
  ],
  next_after:2
}
下一页请求：{after_slot_id:2, limit:2, expected_store_rev:4}
```

例子假定还有后续槽位。分页期间目录发生变化，预期修订号不符时返回 CONFLICT；上位机从第一页重新获取，不能混合不同 store_rev 的目录。该方法只读名称、是否有数据等元信息，不下载槽位里的参数快照。

#### 9.7.2 PRESET_SAVE：把当前调音结果保存到槽位

`method=0x0041`。先通过 WRITE 完成并确认调音，再调用本方法。保存请求不重复携带整套参数，设备从自己的当前运行状态捕获快照。

请求 Payload：`PresetSaveRequest`。

| 字段号 | 字段               | 类型/约束与含义                                                     |
| -----: | ------------------ | ------------------------------------------------------------------- |
|      1 | slot_id            | u16，1…65535；要保存/覆盖的已有槽位                                |
|      2 | expected_slot_rev  | u32，非零；客户端确认的目标槽位版本，防止覆盖期间槽位已被他人修改   |
|      3 | expected_state_rev | u32，非零；客户端希望保存的运行状态版本，防止保存到另一套已变化参数 |
|      4 | name               | string，最多 48 UTF-8 bytes；保存后使用的槽位名称                   |

成功 Payload：`PresetSaveResponse`。

| 字段号 | 字段            | 类型/约束与含义                                                            |
| -----: | --------------- | -------------------------------------------------------------------------- |
|      1 | slot_id         | u16；已保存的槽位                                                          |
|      2 | slot_rev        | u32，非零；保存提交后的槽位修订号                                          |
|      3 | store_rev       | u32，非零；保存提交后的持久化目录修订号                                    |
|      4 | saved_state_rev | u32，非零；实际捕获并保存的运行状态版本，成功时对应请求 expected_state_rev |

```text
Request：{slot_id:2, expected_slot_rev:1, expected_state_rev:14, name:"我的调音"}
Response OK：{slot_id:2, slot_rev:2, store_rev:5, saved_state_rev:14}
```

只有收到 OK 才可显示“已保存到设备”。saved_state_rev 表示快照捕获版本；设备若在保存期间允许继续调参，响应到达时当前 state_rev 可能已经更高，不能把它当成“此刻设备仍处于该版本”。保存本身不改变运行参数 state_rev。

设备保存流程：

- 在接受保存的原子点检查两个预期修订号，并捕获全部 preset scope 参数；保存捕获的确切状态，不是在 Flash 写完时再读取一遍活动参数。
- 若 MCU 不能为完整快照提供暂存，允许在最多 5 秒保存窗口内对运行参数提交返回 BUSY；面板/自动控制也必须遵守同一快照一致性约束。不能一边保存一边混入新值。
- 对同一个预设槽位的变更串行；不能在保存中途允许另一个会话改名/覆盖该槽位。
- 采用双槽/日志与完整性校验，最后写提交标记；上电只选择完整有效记录。旧有效记录必须保持到新记录完成提交。
- `OK` 仅在数据已持久化且校验通过后返回；此时 slot_rev/store_rev 加 1。掉电只能得到旧完整预设或新完整预设，不能得到半份。
- store_rev 和 slot_rev 与预设内容一起持久化。boot_id 改变后仍按新会话重新获取，不能凭旧缓存重试。

#### 9.7.3 PRESET_LOAD：原子切换整套预设参数

`method=0x0042`。让设备加载某个已保存槽位，而不是由上位机读出槽位再逐条 WRITE。

请求 Payload：`PresetLoadRequest`。

| 字段号 | 字段               | 类型/约束与含义                                   |
| -----: | ------------------ | ------------------------------------------------- |
|      1 | slot_id            | u16，1…65535；要加载的槽位                       |
|      2 | expected_slot_rev  | u32，非零；确认加载的是客户端已知版本的槽位       |
|      3 | expected_state_rev | u32，非零；确认即将替换的运行状态没有在此期间变化 |

成功 Payload：`PresetLoadResponse`。

| 字段号 | 字段      | 类型/约束与含义                                 |
| -----: | --------- | ----------------------------------------------- |
|      1 | state_rev | u32，非零；加载完成后的运行状态总修订号         |
|      2 | slot_id   | u16；已加载的槽位                               |
|      3 | slot_rev  | u32，非零；本次加载的槽位版本，加载不改写该槽位 |

```text
Request：{slot_id:2, expected_slot_rev:2, expected_state_rev:20}
Response OK：{state_rev:21, slot_id:2, slot_rev:2}
```

例子假定加载确实改变了运行状态。响应没有整套实际参数，客户端应重新读取受影响状态，再更新参数页面；不需要重新下载未改变的模型或 UI 资源。加载不保存 device scope 设置，也不改写预设存储。

设备加载流程：

- 校验模型、预设完整性和两个 guard 后，一次应用全部 preset scope 参数；设备 scope 参数保留。
- 活动槽位状态一起更新。向所有状态订阅者发送 all_subscribed_groups=true 的失效提示。
- 设备必须具备一次应用/影子切换能力才可宣告预设能力；不能把逐条 WRITE 冒充原子 PRESET_LOAD。
- 未保存槽位返回 INVALID_STATE；preset 中 model_id 与当前模型不匹配返回 MODEL_MISMATCH，不猜测旧参数含义。

正常加载成功后的完整交互：

```mermaid
sequenceDiagram
  participant H as 上位机
  participant D as 设备调度器
  participant F as 设备 Flash
  participant A as DSP
  Note over H: 建议先结束当前调参请求，清除被加载意图取代的未发送拖动值
  H->>D: PRESET_LOAD，槽位 2 与预期修订号
  D->>F: 读取槽位 2 的预设
  F-->>D: 保存的模型信息和整套 preset 参数
  D->>D: 校验完整性、模型和预期修订号
  D->>A: 在控制边界一次应用整套参数
  A-->>D: 确认应用结果
  D->>D: 更新运行状态、活动槽位及修订号
  D-->>H: 成功 Response：state_rev、slot_id、slot_rev
  H->>D: READ_GROUP，读取需刷新的参数组
  D-->>H: 最新实际值和组修订号；必要时分页
  H->>H: 更新 EQ 曲线、滑条、开关等确认显示
```

成功响应后上位机即可安排读回，不必等待 Event。设备仍按原规则向状态订阅者发全部组失效提示，其他客户端也据此刷新；同一客户端把通知与已有读回需求合并。图中没有额外“加载完成确认”方法，底层消息到达时序也不改变正常的 RPC/事件处理规则。

#### 9.7.4 PRESET_RENAME：只修改槽位名称

`method=0x0043`。请求 Payload 为 `PresetRenameRequest`：

| 字段号 | 字段              | 类型/约束与含义                     |
| -----: | ----------------- | ----------------------------------- |
|      1 | slot_id           | u16，1…65535；要改名的槽位         |
|      2 | expected_slot_rev | u32，非零；槽位预期版本             |
|      3 | name              | string，最多 48 UTF-8 bytes；新名称 |

成功 Payload：`PresetRenameResponse`。

| 字段号 | 字段      | 类型/约束与含义                     |
| -----: | --------- | ----------------------------------- |
|      1 | slot_id   | u16；已处理的槽位                   |
|      2 | slot_rev  | u32，非零；提交后的槽位修订号       |
|      3 | store_rev | u32，非零；提交后的持久化目录修订号 |

```text
Request：{slot_id:2, expected_slot_rev:2, name:"演出调音"}
Response OK：{slot_id:2, slot_rev:3, store_rev:6}
```

该操作只改变名称，不重新捕获当前参数，不加载槽位，也不改变运行 state_rev。持久化、掉电保护和成功确认规则与 PRESET_SAVE 相同；上位机成功后更新目录中的名称与修订号。

#### 9.7.5 SAVE_SETTINGS：显式保存设备级设置

`method=0x0044`。捕获并持久化全部 device scope 参数。它没有 slot_id，不保存 preset/runtime/meter scope。

请求 Payload：`SaveSettingsRequest`。

| 字段号 | 字段               | 类型/约束与含义                           |
| -----: | ------------------ | ----------------------------------------- |
|      1 | expected_state_rev | u32，非零；希望捕获的当前运行状态版本     |
|      2 | expected_store_rev | u32，非零；希望基于其提交的持久化目录版本 |

成功 Payload：`SaveSettingsResponse`。

| 字段号 | 字段            | 类型/约束与含义                         |
| -----: | --------------- | --------------------------------------- |
|      1 | store_rev       | u32，非零；提交后的持久化目录修订号     |
|      2 | saved_state_rev | u32，非零；本次捕获并保存的运行状态版本 |

```text
Request：{expected_state_rev:22, expected_store_rev:6}
Response OK：{store_rev:7, saved_state_rev:22}
```

采用与 PRESET_SAVE 相同的快照捕获、最长 5 秒窗口、掉电恢复与成功确认规则；提交后 store_rev 加 1，slot_rev 不变，保存本身不改变运行 state_rev。保存设置与预设目录提交须串行校验/更新共同的 store_rev。

没有选中 bit 0 时，device scope 的 WRITE 仍只修改当前运行值，上位机不得显示“已永久保存”。需要重启或断开链路才能生效的名称/网络设置不能伪装成普通即时 WRITE 属性；本基线只发布能符合 WRITE 已应用语义的属性。延迟生效配置需以后单独定义，不能在本方法里隐含重启或 Apply。

#### 9.7.6 持久化操作的失败与确认

槽位不存在返回 UNKNOWN_RESOURCE；预期修订号不符返回 CONFLICT；名称超出字节上限返回 OUT_OF_RANGE；资源暂时不能接纳返回 BUSY。加载空槽位返回 INVALID_STATE，预设模型不匹配返回 MODEL_MISMATCH。持久化失败且旧有效数据保持时返回 STORAGE_FAILURE。

保存/改名正常执行上限 5 秒，加载/普通写入执行上限 500 ms，均不含传输。上位机不能把 5 秒执行上限直接当作包含传输的响应超时，保存等待按第 7 章至少预留 10 秒。超过执行限制且尚未提交时应失败并保留旧状态；如果硬件故障导致无法确认提交结果，终止会话，由客户端按 outcomeUnknown 恢复，不能返回“确定无变化”的错误。

同一会话丢响应时仍只重试原请求；设备重发缓存结果，不能再次保存、加载或推进修订号。断连后先重新获取状态和预设目录，不能自动跨会话重复最后一次保存或加载。

### 9.8 电平能力（feature bit 1）

每个电平由只读 `meter` 类型组的描述符给出，可用 `(group_id,property_id)` 标识；它们不出现在 READ_GROUP 配置快照中，也不参与 group_rev/state_rev。

#### 9.8.1 SUBSCRIBE_METERS：选择电平项和发送周期

`method=0x0050`。请求 Payload 为 `SubscribeMetersRequest`：

| 字段号 | 字段        | 类型/约束与含义                                                         |
| -----: | ----------- | ----------------------------------------------------------------------- |
|      1 | enabled     | bool；true 启用，false 关闭当前会话电平订阅                             |
|      2 | addresses   | repeated ParameterAddress；启用时为 1…16 个 meter 参数地址；关闭时为空 |
|      3 | interval_ms | u32；启用时为 20…1000 ms，关闭时必须给 1000                            |

成功 Payload：`SubscribeMetersResponse`。

| 字段号 | 字段               | 类型/约束与含义                                                       |
| -----: | ------------------ | --------------------------------------------------------------------- |
|      1 | actual_interval_ms | u32；设备采用的采样发送间隔，不得小于请求值；关闭响应不表示采样仍继续 |

```text
Request：{
  enabled:true,
  addresses:[{group_id:500, property_id:1}, {group_id:500, property_id:2}],
  interval_ms:50
}
Response OK：{actual_interval_ms:100}

关闭 Request：{enabled:false, addresses:[], interval_ms:1000}
```

例子选择组 500 的 peak 和 rms，地址与类型以设备模型为准。上位机依据实际间隔安排显示和陈旧状态检测，不能把请求 50 ms 当成设备承诺每秒到达 20 次。

#### 9.8.2 METER_SAMPLE：上报一份完整电平快照

`kind=Sample，method=0x8002`。Payload 为 `MeterSample`：

| 字段号 | 字段      | 类型/约束与含义                                                                 |
| -----: | --------- | ------------------------------------------------------------------------------- |
|      1 | uptime_ms | u32；采样完成时刻，使用设备单调毫秒时基，回绕规则同 PING                        |
|      2 | values    | repeated ParameterEntry；本次订阅全部地址的完整采样值，类型和单位来自属性描述符 |

```text
Sample：{
  uptime_ms:123456,
  values:[
    {group_id:500, property_id:1, int_value:-1200},
    {group_id:500, property_id:2, int_value:-1800}
  ]
}
```

若两个属性均为 dBFS、decimal_exp=-2，则分别显示 -12.00 dBFS、-18.00 dBFS。低于量程的值按描述符 min 表示，不发送负无穷。每条都是完整订阅快照，丢失一条不会破坏下一条的解释。

**订阅请求要 Response，每条 METER_SAMPLE 不要 Response，也不做业务重传。** Record.id 使用第 7.3 节会话内电平与频谱共用的 Sample 序号，不是某个地址的计数器。

#### 9.8.3 容量与发送调度

- BLE 必须先订阅 Sample TX，再启用业务订阅；否则返回 INVALID_STATE。
- 每个会话最多保留一条待发电平采样；新电平替换未开始的旧电平，不覆盖发送中的 Record。整条重组失败就丢弃，不重传；频谱使用第 9.9 节的整帧规则。
- BLE 小 MTU 下不承诺 50 Hz 或 16 通道。设备根据实际分片数/连接参数降低速率；完整采样无法放入 L 时在订阅阶段返回 RECORD_TOO_LARGE。
- HID/WS 共用发送通道时，一条采样不能越过当前 Record，采样发送结束后优先处理控制响应；严禁用长采样队列堵塞参数控制。
- meter 组不接收 WRITE/RESET，不提供 READ_GROUP 分页。描述符可发现，实时值从 Sample 获得。

### 9.9 频谱能力（feature bit 2）

频谱有独立的 spectrum_id，不为每个频点分配 group_id/property_id。**设备完成 FFT、窗函数、频带合并、平均及 dBFS 归一化，上位机只管理传输、解释定点数、组帧和绘图。** Payload 不要求上位机获取或设置上述算法细节。

使用顺序：初始化时 LIST_SPECTRA → READ_SPECTRUM_FREQUENCIES 读完固定频率表；需要显示时 SUBSCRIBE_SPECTRUM 开启 → 接收 SPECTRUM_SAMPLE；不再显示时关闭订阅。描述符和完整频率表可按 model_id 复用缓存，不必每次开启都重新读取。

```mermaid
flowchart TD
  F[设备发布固定点数、频率表和单位精度] -->|初始化读取并验证| X[上位机缓存固定频率坐标]
  E[上位机开启频谱订阅] --> D[设备完成 FFT、窗函数、合并、平均和归一化]
  D -->|Sample：各频点最终电平| B[上位机按帧和块接收]
  B --> V[收齐 N 点；只做定点数解释]
  X --> P[按频率和最终电平绘制整条曲线]
  V --> P
```

此图表示通信与显示职责，设备内部计算是否一直运行由设备实现决定。上位机的“组帧”只是把同一帧的各块按下标放回数组，不是 FFT、频带合并或平均运算；“定点数解释”只是把 raw=-635、exp=-1 显示为 -63.5 dBFS。

#### 9.9.1 LIST_SPECTRA：发现设备提供的频谱

`method=0x0060`。请求 Payload 为 `ListSpectraRequest`：

| 字段号 | 字段              | 类型/约束与含义                                            |
| -----: | ----------------- | ---------------------------------------------------------- |
|      1 | after_spectrum_id | u16；首次为 0，后续取上一页 next_after                     |
|      2 | limit             | u32，1…16；本页频谱实例数量上限，小于通用分页的 32 项上限 |

成功 Payload：`ListSpectraResponse`。

| 字段号 | 字段       | 类型/约束与含义                                                      |
| -----: | ---------- | -------------------------------------------------------------------- |
|      1 | spectra    | repeated SpectrumDescriptor；按 spectrum_id 升序，设备可因容量少返回 |
|      2 | next_after | u16；还有数据时为本页最后一个 ID，结束为 0                           |

数组中的 `SpectrumDescriptor`：

| 字段号 | 字段            | 类型/约束与含义                                                     |
| -----: | --------------- | ------------------------------------------------------------------- |
|      1 | spectrum_id     | u16，1…65535；频谱实例 ID，命名空间独立于 group_id                 |
|      2 | path            | ASCII string，最多 96 bytes；固定的测量位置语义路径                 |
|      3 | label_key       | ASCII string，最多 48 bytes；显示标签键                             |
|      4 | point_count     | u32，1…4096；整条曲线的固定点数 N，由设备决定                      |
|      5 | unit            | string；本能力固定为 dBFS，值已由设备归一化                         |
|      6 | decimal_exp     | sint32，-6…0；显示值 = raw × 10^decimal_exp                       |
|      7 | min             | sint32；最终电平 raw 值的有限下限                                   |
|      8 | max             | sint32，严格大于 min；最终电平 raw 值的有限上限                     |
|      9 | min_interval_ms | u32，20…5000；设备计算能力允许的最小发送间隔，不是当前链路吞吐承诺 |

描述符所有单值字段必填，单个描述符最多 232 Protobuf bytes。目录总数须与 GET_INFO.spectrum_count 一致；空目录或游标超过末尾时返回空 spectra、next_after=0。

```text
Request：{after_spectrum_id:0, limit:16}
Response OK：{
  spectra:[{
    spectrum_id:1, path:"spectrum/output/main/left/post_eq", label_key:"spectrum.main_left",
    point_count:256, unit:"dBFS", decimal_exp:-1, min:-1200, max:0, min_interval_ms:20
  }],
  next_after:0
}
```

示例是一条 256 点、0.1 dB 精度、-120.0…0.0 dBFS 量程的频谱。实际点数和精度必须读取设备能力；上位机不能按示例硬编码，也不能请求临时改变点数。

#### 9.9.2 READ_SPECTRUM_FREQUENCIES：读取固定横坐标

`method=0x0061`。读取该频谱每个点的固定频率，后续 Sample 只发送对应电平。

请求 Payload：`ReadSpectrumFrequenciesRequest`。

| 字段号 | 字段        | 类型/约束与含义                                     |
| -----: | ----------- | --------------------------------------------------- |
|      1 | spectrum_id | u16，1…65535；已存在的频谱实例                     |
|      2 | offset      | u32，0…point_count-1；本页首个频点在完整表中的下标 |
|      3 | limit       | u32，1…128；本页最多读取的频点数                   |

成功 Payload：`ReadSpectrumFrequenciesResponse`。

| 字段号 | 字段                | 类型/约束与含义                                                               |
| -----: | ------------------- | ----------------------------------------------------------------------------- |
|      1 | spectrum_id         | u16；原样回显                                                                 |
|      2 | offset              | u32；原样回显，本页在完整频率表中的起点                                       |
|      3 | frequencies_millihz | packed repeated uint32；连续 1…limit 个频率，单位毫赫兹，例如 31250=31.25 Hz |
|      4 | next_offset         | u32；还有数据时为 offset+实际返回数量，末页为 0                               |

设备可按实际 Protobuf 编码长度缩短页面以满足 Record<=L，但不能返回没有进展的空页。整个频率表必须恰有 N 项，并跨页严格递增；0 Hz 只可能出现在首点。上位机读完并验证后才把频率表标为可用。

```text
Request：{spectrum_id:1, offset:0, limit:4}
Response OK：{
  spectrum_id:1, offset:0,
  frequencies_millihz:[20000,25000,31500,40000], next_offset:4
}
下一页请求：{spectrum_id:1, offset:4, limit:128}
```

这里的四个频率仅示意设备预置表的开头；客户端使用设备返回的后续频率，不通过采样率、FFT 长度或示例公式推算其余点。同一 model_id 下点数、频率、顺序、测量位置、单位和量化范围固定；链路拥塞可以降速或丢帧，不能静默删掉频点。

#### 9.9.3 SUBSCRIBE_SPECTRUM：开启、调整或关闭频谱

`method=0x0062`。每个会话最多一条活动频谱，与电平订阅独立。更换频谱或调整周期使用新的启用请求，成功后原子替换旧订阅。

请求 Payload：`SubscribeSpectrumRequest`。

| 字段号 | 字段        | 类型/约束与含义                                      |
| -----: | ----------- | ---------------------------------------------------- |
|      1 | spectrum_id | u16，1…65535；要启用或关闭的已存在频谱实例          |
|      2 | enabled     | bool；true 启用/替换，false 关闭                     |
|      3 | interval_ms | u32；启用时 20…5000，关闭时必须为 0；三个字段都必填 |

成功 Payload：`SubscribeSpectrumResponse`。

| 字段号 | 字段               | 类型/约束与含义                                                          |
| -----: | ------------------ | ------------------------------------------------------------------------ |
|      1 | spectrum_id        | u16；原样回显                                                            |
|      2 | enabled            | bool；订阅操作完成后的启用状态                                           |
|      3 | actual_interval_ms | u32；启用时满足 max(请求间隔,描述符最小间隔)<=实际间隔<=5000；关闭时为 0 |
|      4 | subscription_id    | u32；启用时等于本次成功请求的 Record.id，区分订阅代次；关闭时为 0        |
|      5 | chunk_points       | u32；启用时为 1…min(128,N)，记为 P，本订阅期间固定；关闭时为 0          |

上位机先准备好完整频率表和接收处理；BLE 还须先启用 Sample TX Notify，否则返回 INVALID_STATE。设备预算当前链路、电平、其他会话与控制流量，无法接纳时返回 BUSY，保留原订阅。

成功启用时，新 subscription_id 生效，frame_id 从 1 开始，旧待发帧丢弃。相同请求 ID、相同完整字节的重试只重发原响应，不能再次创建订阅或重置 frame_id。

actual_interval_ms 是相邻频谱帧开始发送的最小间隔；设备可以更慢或跳过帧，不能补发积压帧追赶帧率。P 根据最坏合法值编码长度、L 和控制延迟预算选取，不能只按当前接近零的测量值估算。

关闭时，当前没有订阅或订阅的 spectrum_id 与请求一致，均成功；如果当前订阅的是其他 spectrum_id，则返回 INVALID_STATE，并保留那条订阅。关闭成功后停止生成/排队新块，清除待发帧；已提交底层的旧块可能迟到，上位机按订阅代次过滤。

```text
开启 Request，id=23：{spectrum_id:1, enabled:true, interval_ms:50}
Response OK，id=23：{
  spectrum_id:1, enabled:true, actual_interval_ms:100, subscription_id:23, chunk_points:128
}

关闭 Request，id=24：{spectrum_id:1, enabled:false, interval_ms:0}
Response OK，id=24：{
  spectrum_id:1, enabled:false, actual_interval_ms:0, subscription_id:0, chunk_points:0
}
```

启停/调整不改变 state_rev/store_rev，也不保存到 Flash。断连或新 HELLO 释放本会话订阅，不停止其他会话的订阅。BLE 回调可能先交付 Sample、后交付成功响应；响应处理前的 Sample 允许丢弃，收到后续完整帧即可恢复。

#### 9.9.4 SPECTRUM_SAMPLE：上报一帧中的连续电平块

`kind=Sample，method=0x8003`。Payload 为 `SpectrumSample`：

| 字段号 | 字段            | 类型/约束与含义                                                                              |
| -----: | --------------- | -------------------------------------------------------------------------------------------- |
|      1 | spectrum_id     | u16；当前订阅的频谱 ID                                                                       |
|      2 | subscription_id | u32；当前成功启用请求的 Record.id，旧订阅的块直接丢弃                                        |
|      3 | frame_id        | u32，1…0xffffffff；当前订阅内的帧号，同一帧的各块相同，不回绕                               |
|      4 | captured_at_ms  | u32；设备本次频谱采样窗口结束时刻，同一帧的各块相同，时基与 uptime_ms 相同                   |
|      5 | first_bin       | u32；本块在完整频率表中的起始下标，从 0 开始                                                 |
|      6 | levels          | packed repeated sint32，1…128 项；设备处理完成的最终电平 raw 值，均在描述符 min…max 范围内 |

对应关系为 `levels[i] → frequencies_millihz[first_bin+i]`。例如 raw=-635、decimal_exp=-1 表示 -63.5 dBFS。每块不重复传频率、单位、范围或逐点参数地址。

一帧的块起点为 `0,P,2P,…`，每块数量恰为 `min(P,N-first_bin)`；除末块外均为 P 点，不能省略未变化的点。N 可以超过 128，因为 128 限制的是单条 Sample 的数组长度。

```text
以下数组用说明文字代替具体数值；线上各块必须带齐约定数量的值。

Sample，Record.id=105：{
  spectrum_id:1, subscription_id:23, frame_id:1, captured_at_ms:123456,
  first_bin:0, levels:[前 128 点的最终电平]
}
Sample，Record.id=106：{
  spectrum_id:1, subscription_id:23, frame_id:1, captured_at_ms:123456,
  first_bin:128, levels:[后 128 点的最终电平]
}
→ 收齐 256 点，按已缓存频率表一次更新整条曲线；不回复 Response。
```

Record.id 是电平与频谱共用的 Sample 序号，subscription_id 区分订阅，frame_id 区分完整曲线；三者不能混用。中间插入电平 Sample 时，两个频谱块的 Record.id 可以不连续，并不因此证明频谱缺块。

频谱分块和底层 Segment 分片也不同：这里把整帧拆成多个独立合法 Record；HID/BLE 再把每个 Record 分成 Segment。每个 Record 单独检查 CRC，所有块必须来自同一个不可变的设备计算结果。

#### 9.9.5 丢帧与恢复

上位机按 first_bin 顺序组装，只在收齐 N 个有效值后发布整帧。首块缺失、块位置不连续、块长不符、时间戳不一致或值越界时丢弃该帧，等待更大的 frame_id，不能混合相邻帧的半幅曲线。

组帧时限为 `T=max(2000 ms,3×actual_interval_ms)`，从首块开始计时；超时未完成则丢弃。超过 T 没收到完整新帧时，界面标记陈旧/暂停，可保留旧图，但不能把缺失值补成零。

Sample 无业务 Response、ACK/NAK 或重传请求。设备最多保留一帧发送中的不可变快照和一帧最新待发快照；新值只替换未开始发送的帧。控制响应优先，在 Record 边界与事件、电平调度，不能让频谱积压阻塞调参。

三种传输使用相同 Payload，BLE 使用 Sample TX Notify。完整容量计算、计数器耗尽、严格组帧和恢复规则见 **[SPECTRUM.md](SPECTRUM.md)**；该文仍是本协议的规范组成部分。

### 9.10 设备页面资源（feature bit 3）

设备在 Flash 提供一个经过校验的紧凑 JSON gzip 文件。开发源使用 JSONC，构建时移除注释、紧凑化并校验页面/组件/模型绑定，再压缩烧录；上位机下载并解压后得到标准 UTF-8 JSON。

本能力只有读取元信息和读取字节块两个方法。它是一个固定的只读页面资源，不是任意文件系统，也不使用 Sample 推送文件。

```mermaid
flowchart TB
  A[开发时编辑 JSONC] --> B[构建时去注释、校验、紧凑化]
  B --> C[gzip 压缩后烧录到设备 Flash]
  C --> D[上位机用 GET_UI_INFO 和 READ_UI_CHUNK 下载]
  D --> E[校验压缩文件哈希并有界解压]
  E --> F[校验 JSON、页面 schema 和模型绑定]
  F --> G[Flutter 内置组件渲染页面]
```

JSONC 是带注释的开发源文件；页面 schema 是描述 JSON 允许哪些组件和字段的结构规则；模型绑定是把控件连接到已存在的 group_id/property_id 或 spectrum_id。运行时获取页面不等于获取当前参数值，挂载控件前还要按其依赖读取设备状态。

#### 9.10.1 GET_UI_INFO：读取页面资源元信息

`method=0x0070`。请求 Payload 为 `Empty`，成功 Payload 为 `GetUiInfoResponse`：

| 字段号 | 字段              | 类型/约束与含义                                                             |
| -----: | ----------------- | --------------------------------------------------------------------------- |
|      1 | ui_schema_version | u32，非零；当前页面格式版本为 1，上位机先检查自己是否支持                   |
|      2 | model_id          | bytes16；必须等于 HELLO.model_id，并与页面 JSON 声明的模型一致              |
|      3 | ui_id             | bytes32；完整 gzip 压缩字节的 SHA-256，用于内容识别和完整性校验，不用于认证 |
|      4 | compression       | u32；当前固定为 1，表示 gzip                                                |
|      5 | compressed_size   | u32，1…65536；完整压缩文件的字节数，后续 offset/length 针对此文件          |
|      6 | uncompressed_size | u32，1…524288；解压后 UTF-8 JSON 的精确字节数，不是字符数                  |
|      7 | max_chunk_bytes   | u32，1…min(1024,L-72)；本会话允许 READ_UI_CHUNK 请求的最大字节数           |

七个字段全部必填。ui_id 和 model_id 各有用途：纯页面布局变化可只改变 ui_id；参数地址、类型、单位等模型内容变化须改变 model_id。资源和元信息在会话内固定，更换资源须先结束旧会话，再重新 HELLO。

上位机收到元信息后，先检查版本、模型、大小、压缩方式和已验证缓存。缓存命中即可复用文件；未命中再下载。不支持页面版本时可以直接回退到参数模型生成的基础界面。

#### 9.10.2 READ_UI_CHUNK：按压缩文件字节位置读取

`method=0x0071`。请求 Payload 为 `ReadUiChunkRequest`：

| 字段号 | 字段   | 类型/约束与含义                                         |
| -----: | ------ | ------------------------------------------------------- |
|      1 | ui_id  | bytes32；GET_UI_INFO 返回的资源标识，防止读到另一份文件 |
|      2 | offset | u32，0…compressed_size-1；压缩文件中的起始字节位置     |
|      3 | length | u32，1…max_chunk_bytes；本次希望读取的字节数           |

成功 Payload：`ReadUiChunkResponse`。

| 字段号 | 字段   | 类型/约束与含义                                                                       |
| -----: | ------ | ------------------------------------------------------------------------------------- |
|      1 | ui_id  | bytes32；原样回显                                                                     |
|      2 | offset | u32；原样回显                                                                         |
|      3 | data   | bytes；压缩文件该位置的原始字节，数量恰为 min(length,compressed_size-offset)，1…1024 |

data 是普通参数 bytes 最大 128 bytes 规则的明确例外；只有这个资源字段扩大了容量，ParameterEntry.bytes_value 等限制不变。每条完整响应 Record 仍须 <=L。

设备不维护下载任务或服务器端文件游标。上位机验证响应关联、ui_id、offset 和精确 data 长度后，将字节放入文件对应位置，再用新请求 ID 读取下一块。这里没有 next_offset 字段，上位机计算 `下一 offset=本次 offset+data 字节数`，到 compressed_size 即完成。

例如压缩文件 893 bytes、L=512，设备公布 max_chunk_bytes=440；下表的 `U` 代表已取得的同一份 32-byte ui_id，线上须发送实际 bytes，不能发送字母 U：

| 请求顺序 | Request 的字段                  | Response 的字段                             | 下一步               |
| -------- | ------------------------------- | ------------------------------------------- | -------------------- |
| 第一块   | ui_id=U，offset=0，length=440   | ui_id=U，offset=0，data 恰为 440 bytes      | 下一 offset=440      |
| 第二块   | ui_id=U，offset=440，length=440 | ui_id=U，offset=440，data 恰为 440 bytes    | 下一 offset=880      |
| 末块     | ui_id=U，offset=880，length=440 | ui_id=U，offset=880，data 恰为剩余 13 bytes | 累计 893 bytes，结束 |

末块短于请求 length 是正常的文件结尾。不要再发 offset=893 来探测结束，也不需要设备发送空块、EOF 包或额外完成通知。

ui_id 不匹配返回 CONFLICT，ErrorDetail.field_path="ui_id"；offset==compressed_size、offset 越界或 length 超出允许范围返回 OUT_OF_RANGE；缺字段或格式非法返回 INVALID_ARGUMENT。

#### 9.10.3 下载校验、缓存与断线续读

1. 按普通 RPC 逐块读取，同会话最多一个在途；超时重传原请求 ID 和原完整字节。成功后再读取下一 offset，不新增文件级确认协议。
2. 收齐 compressed_size 后，校验**整份压缩字节**的 SHA-256 等于 ui_id；不是对单块或解压后的文本计算这个标识。
3. 对完整 gzip 字节流有界解压，检查唯一 member、完整性和精确 uncompressed_size。各块只是 gzip 文件切片，不能把每块当作独立 gzip 文件分别解压。
4. 解析标准 JSON，验证页面 schema、模型标识及参数绑定，全部成功后才将资源标为已验证并缓存、渲染。限制细节见 UI.md。

缓存键为 `(device_id,model_id,ui_id,ui_schema_version)`。断线后允许复用已下载前缀，但必须先新 HELLO、GET_UI_INFO，确认 model_id、ui_id、页面版本、压缩算法和两个大小均一致；max_chunk_bytes 可随新会话改变。随后使用新会话的请求序列继续读取，最后仍须校验整份文件。

没有选中 bit 3、页面版本不支持、资源损坏或绑定校验失败时，显示原因并回退基础参数界面；不能加载旧模型的页面，也不能把半份下载标为有效。页面控件仍通过统一客户端执行 WRITE/guard/Response，实时频谱仍由设备计算；页面文件不另建参数修改或 Event 规则。

完整页面语言、组件注册表、构建工具、渲染器契约和资源限制见 **[UI.md](UI.md)**。

## 10. 全设备同步、导入与导出

### 10.1 初始同步

```mermaid
sequenceDiagram
  participant H as Flutter 上位机
  participant D as 设备
  H->>D: HELLO，容量与可选能力
  D-->>H: session / boot / model / 限制
  H->>D: SUBSCRIBE_STATE
  D-->>H: 当前修订号，订阅已安装
  H->>D: LIST_GROUPS / DESCRIBE_GROUP（按需缓存）
  D-->>H: 静态模型
  H->>D: READ_GROUP（逐页带组修订号）
  D-->>H: 权威运行值
  D-->>H: STATE_INVALIDATED（期间可能出现）
  H->>D: 刷新仍然脏的组
```

使用设备页面时先 GET_UI_INFO 并检查同模型/同 ui_id 缓存；未命中则按块获取，验证页面后按依赖获取模型/状态。页面资源故障回退基础界面，不能阻断核心连接能力。

频谱 UI 初始化时额外读取 GET_INFO.spectrum_count、LIST_SPECTRA 与分页频率表；读取完整/命中同模型缓存后，用户开启显示才发 SUBSCRIBE_SPECTRUM，关闭显示则取消订阅。

model_id 相同可复用磁盘上的描述符和完整频率表；boot_id 或 session 改变时，运行值、订阅、待完成请求和旧序号必须重新建立。

### 10.2 一致的配置导出

基线不要求 MCU 同时复制整份数据库。全设备一致性由读取前后总修订号验证：

1. PING 得到 state_rev=R。
2. 读取全部所需组，各组分页仍遵守组修订号规则，排除 meter。
3. 再 PING，只有 boot_id 未变且 state_rev 仍为 R，才可以导出为“一致快照”。
4. 若变化，丢弃该次导出结果并有限重试（建议 3 次）。持续变化时明确报告无法取得一致快照；不能导出一份伪称一致的混合状态。

此方法在持续写入时可能无法完成。若产品必须在持续控制期间随时导出一致快照，应另做具备明确 RAM 预算的快照/暂存能力；不能以“分页”冒充 MVCC。

这里的“快照”是一份明确版本的参数集合；“一致”要求它们能代表同一运行状态，而不是把修改前的第一页和修改后的第二页混在一起。MVCC 指保存并读取多个历史版本的机制，本稿没有这种能力；当前做法是用读取前后修订号检查整次读取期间状态是否保持不变。

### 10.3 导入文件与线协议分离

配置文件应包含自身格式名、model_id、工程单位、稳定语义 key 和参数值。它不是抓取某条通信 Response 后直接保存的内存镜像。

导入流程：解析 → 按模型校验 → 给出不支持项和单位差异 → 读取最新 guards → 明确按小事务应用 → 回读确认 → 用户需要时再保存到预设。

基线分批导入可能中途失败，客户端必须显示已完成范围。要求全配置原子导入时，需要设备支持完整暂存、校验和一次提交；这项能力没有在本稿中被虚假宣告为已实现。

## 11. 错误与反馈

status 仅存在于 Response。成功 Payload 使用方法响应消息；失败一律为 ErrorDetail。以下字段均可省略；没有详情时 Payload 长度为 0。

| 字段号 | 字段                  | 类型/约束                                              |
| -----: | --------------------- | ------------------------------------------------------ |
|      1 | field_path            | string，最多 64 UTF-8 bytes，例如 entries[2].value     |
|      2 | groups                | repeated GroupRevision，最多 16 组                     |
|      3 | retry_after_ms        | uint32，仅 BUSY 等适用错误                             |
|      4 | detail_code           | uint32，业务值域 u16，产品子原因                       |
|      5 | required_record_bytes | uint32，业务值域 u16                                   |
|      6 | hello_nonce           | bytes8，仅 HELLO 错误允许，能恢复请求 nonce 时必须回显 |

| status | 名称               | 意义                                   |
| -----: | ------------------ | -------------------------------------- |
|      0 | OK                 | 按具体方法约定成功                     |
|      1 | UNSUPPORTED_METHOD | 无此方法或本会话未选中对应能力         |
|      2 | INVALID_ARGUMENT   | 缺字段、未知字段、类型/组合错误        |
|      3 | UNKNOWN_RESOURCE   | 组、属性或预设槽位不存在               |
|      4 | READ_ONLY          | 参数不可写                             |
|      5 | OUT_OF_RANGE       | 数值、步进、长度或枚举值无效           |
|      6 | CONFLICT           | guard / 分页修订号 / ui_id 过期        |
|      7 | GUARD_REQUIRED     | 未覆盖完整影响组                       |
|      8 | BUSY               | 当前资源不能接纳此操作，未发生业务提交 |
|      9 | INVALID_STATE      | 当前状态无法执行                       |
|     10 | RECORD_TOO_LARGE   | 所需数据超过会话 Record 容量           |
|     11 | ATOMIC_LIMIT       | 条目/影响组/响应容量超出原子提交能力   |
|     12 | STORAGE_FAILURE    | 持久化失败，旧有效存储保持             |
|     13 | MODEL_MISMATCH     | 预设/文件模型不匹配                    |
|     14 | REQUEST_RETIRED    | 旧请求已离开当前单项缓存，不再执行     |
|     15 | DEVICE_FAILURE     | 设备执行失败，确认未提交               |

所有正常失败响应均不得隐藏部分业务提交。不能确认是否提交时，关闭会话并让客户端重新同步。已失效或未知 session_id 的 Record 直接丢弃，不为其创建会话或执行请求。

错误详情供诊断和定位；用户文案由上位机本地化，不直接显示固件内部字符串。传输超时、CRC 丢弃和 outcomeUnknown 是客户端连接状态，不冒充设备返回的 status。

## 12. 容量、调度与固件实现

### 12.1 最小实现与预算

建议第一批固件采用 L=1024、max_write_entries=16、max_write_groups=8；资源更少或 BLE M=20 时使用 L=512。必须对每个会话预算：

| 存储                                        |                                                                                                            上限量级 |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------: |
| 控制 RX 重组 + 最近请求                     |                                                    可复用的 L 缓冲；要接收重传时保留原请求并另设接收缓冲，总计约 2L |
| 最近最终响应缓存                            |                                                                                                                   L |
| 发送事件暂存                                |                                                                                最多 L，或按需编码短 all-invalidated |
| 元信息、订阅集合、计时器、原 HELLO 协商结果 |                                               固定结构，按实际 C 布局测量；HELLO 重试所需信息独立于最近普通请求缓存 |
| 可选电平                                    |                                                                                            独立有界采样缓冲，最多 L |
| 可选频谱                                    | 每订阅最多一帧发送快照和一帧最新待发快照；每帧 N 个 int32 为 4N bytes，另有最多 L 的编码/重组区；按实际共享方式计量 |
| 可选页面资源                                |                                 固件直接读取 Flash，另需一条有界响应编码区；主机解压/解析/渲染内存按 UI.md 单独预算 |
| 原子写入暂存 / 预设快照                     |                                                                                        按参数模型另行预算，不能遗漏 |

无电平/频谱、使用约 3L…4L 通信缓冲只是粗略起点，不含 BLE/TCP/IP 栈、USB 栈、RTOS、DSP 镜像和 Flash 工作区。多会话资源基本按会话数增长，不能把单会话的预算当作整机预算。

协议解析器可以增量读取已重组数据，但不能在 CRC 完成前执行任何参数操作。实时音频线程不得做 Protobuf 解码、动态内存分配、Flash 擦写或等待 USB/BLE。

### 12.2 队列规则

| 术语            | 是什么                                     | 本协议中怎么使用                                                      |
| --------------- | ------------------------------------------ | --------------------------------------------------------------------- |
| 有界队列/缓冲   | 明确限制最多排多少项或占多少字节           | 设备慢时不能把所有历史拖动值或采样无限存起来                          |
| 背压            | 接收或底层发送能力不足时，让上游减慢提交   | BLE 提示资源不足就等发送完成回调，不高速反复提交                      |
| 合并 coalescing | 多个尚未处理的需求只保留仍有意义的最新内容 | 同一参数尚未发送的拖动意图只留最新值；Event 合并失效组                |
| FIFO            | 按先入先出顺序处理的队列                   | 不用无限 FIFO 排每个滑条中间值；保存/加载等操作不能随意当成可合并采样 |
| Record 边界调度 | 完成当前整条报文后，再选择下一条报文       | 控制响应优先；不在一个通道的某条 Record 分片中间插入另一条            |

- Host RPC 队列有界；读操作可以合并，滑条按参数覆盖未发送值，预设操作不自动合并。
- Device 不为正常 RPC 再建无限 FIFO；一个会话只允许一个在执行请求，不能接纳时立即生成缓存的 BUSY 响应。
- 控制响应不能被丢弃；保留在最近响应缓存中，传输失败可由同 ID 重试获取。
- Event 只保留合并后的最新失效信息；电平只保留最新待发快照；频谱保留当前不可变发送帧和一帧最新待发数据，严格遵守 SPECTRUM.md 的块间调度与背压规则。
- BLE 系统 TX 返回资源不足时等待完成回调/信用恢复；不在循环里高速重试，也不能丢弃仍需发送的响应片段。

### 12.3 业务覆盖与本稿不做的扩展

系统设置、音量、路由、输入增益、EQ、音调、降噪门、压缩、混响、回声、输出增益/延时/相位、场景混音、预设保存加载与 EQ 重置，都由参数模型和上述通用方法表达，详见 MODEL.md。

频谱显示由第 9.9 节定义，设备输出固定坐标上的最终电平，上位机不参与信号处理。

固件升级尚未确认需求，因此未分配 OTA 方法，也未把哈希、分块上传、断点续传、Bootloader 切换写成貌似可用的半套协议。若需要，应另定义有 offset、总长、完整性校验、暂存、最终提交和断电恢复的独立 bulk 能力；不改变控制事务语义，不加入认证或加密。

## 13. Flutter 工程边界

建议独立纯 Dart 包，核心不依赖 Flutter Widget 或某个 BLE 插件：

```text
packages/
  ucp_core/          Record、Protobuf 分派/校验、CRC、Segment、会话、错误类型
  ucp_model/         描述符、定点数、参数地址、配置文件模型
  ucp_client/        RPC 调度、状态缓存、订阅、重连、用户意图合并
  ucp_ui_schema/     页面 JSON 校验、模型绑定和依赖集合
  ucp_ui_renderer/   Flutter 组件注册、响应式布局及交互意图
  ucp_transport/     平台接口；HID / BLE / WebSocket 实现
app/                 Flutter UI、连接选择、可视化、交互预览
```

适配器向核心暴露完整有边界的 Record，而不是 `Stream<List<int>>` 含义不明的“任意字节流”：

```dart
abstract interface class RecordTransport {
  Stream<Uint8List> get records;
  Future<void> sendRecord(Uint8List bytes); // 本地提交完成，不是业务成功
  Future<void> close();
}
```

实际接口还需显式暴露关闭/错误事件、容量协商结果和底层 transport kind。HID/BLE Segment 重组可以复用一个纯 Dart 实现，但生命周期由各自连接管理。

- `Uint8List` / `ByteData` 编码固定头；CRC 结果明确截断为 32-bit unsigned。
- Protobuf bytes 使用生成代码支持的字节类型；用 has-field/which-oneof 检查存在性，不能用 getter 的默认值推断字段是否出现。
- 设备真值使用 raw int；到显示层才做十进制定点格式化，避免浮点 round-trip 改变步进。
- 描述符缓存以 `(device_id, model_id)` 为键；状态缓存再带 boot_id 和 session_id。频谱描述符/完整频率表同样纳入模型缓存，按 subscription_id 与 frame_id 有界组帧，收齐后直接绘制；Flutter 无需 FFT、窗函数、频带合并、平均或 dBFS 归一化实现。
- Web 用条件导入隔离 `dart:io` 与 FFI；原生 BLE/HID 插件只存在于适配器。插件支持矩阵是实现选择，需要实际平台验证。
- 接收循环、超时/去重/事件处理必须与 UI 重建解耦。首版不必为低速控制盲目引入多 isolate，只有测到解析阻塞才迁移。

### 13.1 代码生成与内存配置

```text
protoc -I docs/ucp --dart_out=<Dart生成目录> docs/ucp/ucp.proto
protoc -I docs/ucp --nanopb_out=<C生成目录> docs/ucp/ucp.proto
```

命令要求对应 protoc 插件已安装。ucp.proto 不依赖 nanopb 专用类型；硬件相关 `.options` 随固件管理。消息结构由 `.proto` 生成，产品地址/描述符内容由 MODEL.md 约定的产品模型生成，两者不是同一个命名空间。

nanopb 的 string/bytes/repeated 默认可能使用回调。产品 profile 必须明确 max_length/max_size/max_count，或使用有界回调；不能将未配置的生成结构当作已有固定容量。ParameterEntry 的 oneof 含最长 128-byte 值，静态 repeated 结构的 sizeof 可能远大于报文长度；描述符分页可按项回调编码，写入暂存必须单独预算。ReadUiChunkResponse.data 单独配置 max_size<=1024 且符合实际 max_chunk_bytes；不要扩大所有参数 bytes 缓冲。频谱每块 levels/frequencies_millihz 的 max_count 仍不超过 128，完整频率表/曲线最多 4096 点的缓存另行预算，不能把所有点塞进一个 repeated 字段。

HELLO 公布的容量不得超过真实生成配置和缓冲。`.proto` 不自动限制 u16、文本长度、数组项数或参数范围；这些仍由业务校验负责。参考程序依赖 Python protobuf 与 grpcio-tools，在临时目录编译 ucp.proto，不手写替代的 Payload 序列化器。

## 14. 报文示例与验收

[reference_codec.py](reference_codec.py)、[protobuf_payload.py](protobuf_payload.py)、[spectrum_reference.py](spectrum_reference.py) 与 [ui_reference.py](ui_reference.py) 是格式参考和故障用例，不是生产固件或完整 Flutter SDK。运行后生成 [wire_vectors.json](wire_vectors.json)，并同步本节与 SPECTRUM.md 的报文统计。检查覆盖 schema 编译、Protobuf 编解码/存在性/严格字段检查、固定头、CRC、HID padding、BLE 分片、频率表分页、有界频谱组帧及设备页面构建/读取，不替代全部参数范围、DSP、调度与持久化业务校验。

```text
python docs/ucp/reference_codec.py
```

示例事务：组 100、属性 1 的增益设为 -12.50 dB，预期组修订号 7：

```text
kind=Request，method=0x0021，session=0102030405060708，id=2
payload message = ucp.WriteRequest
{guards: [{group_id: 100, group_rev: 7}],
 entries: [{group_id: 100, property_id: 1, int_value: -1250}]}
```

Protobuf Payload 为 15 bytes，完整 Record 为 39 bytes。精确 CRC 和传输分片从 ucp.proto 重新生成，不能沿用先前 Payload 的 CRC。

```text
payload_hex = 0a040864100712070864100118c313
```

<!-- WIRE_EXAMPLE_BEGIN -->

完整 Record（39 bytes）：

```text
010121000102030405060708020000000f0000000a040864100712070864100118c313b16c43ed
```

成功响应为 43 bytes。

| 绑定                     |   请求分片数 |             请求与成功响应合计 |
| ------------------------ | -----------: | -----------------------------: |
| HID，64-byte Report 数据 |            1 |                    2 份 Report |
| BLE，M=20                |            4 | 8 次 Characteristic value 传输 |
| BLE，M=185               |            1 | 2 次 Characteristic value 传输 |
| WebSocket                | 无应用层分片 |            2 条 binary message |

<!-- WIRE_EXAMPLE_END -->

默认 M=20 的 BLE 路径明显更慢；每片的 Write Response/Indication Confirmation 还会增加时延。在这种条件下不能承诺 10–20 Hz 的完整控制往返。优先减少过期滑条值、用一次事务写相关参数，并在原生端使用已验证的较大 M；若实测仍达不到产品交互要求，再定义独立的有信用额度高速配置。

字节示例是上述新参数模型的演示设备，不是现有硬件地址表。正式产品必须冻结自己的 group/property 清单和 DSP 映射后联调。

除字节格式测试外，固件与 Flutter 联调必须通过以下有行为意义的用例：

1. 在 HID 64-byte、BLE M=20/185/244、WS 下，同一业务 Record 解出相同结果。
2. 首片/中片/末片丢失、重复、乱序、HID 尾部零填充、CRC 错误均不执行残缺命令；下条首片可恢复。
3. WRITE 已提交但响应丢失：同 ID 重传只返回原结果，提交次数严格为 1；请求内容改变但 ID 相同必须断开。
4. 去重缓存被下一请求替换后，更旧请求不得再次执行；BUSY 用新 ID 重试，网络超时用原 ID 重传。
5. 双客户端持有相同 guard 写同一组，只有一个成功；面板改变也使旧 guard 冲突。
6. 一条 WRITE 中某项非法、跨字段非法、缺少联动 guard、响应放不下，整条零提交。
7. 事件先于/晚于读响应、丢失最后一次事件、连续合并事件，PING 和组修订号仍能使 UI 收敛。
8. 分页中途改值必须冲突；导出期间 state_rev 变化不能交付“一致快照”。
9. 保存过程中各个 Flash 写入点断电，重启只加载旧完整或新完整预设；原会话请求不能跨重启自动重放。
10. BLE indication 堵塞、WS 慢接收端、电平满速运行时，缓冲占用不越界，控制响应保持可恢复。
11. App 后台挂起后返回，旧会话/旧响应/旧滑条意图不会污染新会话。
12. 用发布网址验证目标浏览器的 WebHID、Web Bluetooth、明文 WS 和本地网络权限，不能只验证开发机 localhost。
13. 频谱分页频率表完整且有序；关闭重开、首/中/末块丢失、混合帧、超时、旧订阅和时间戳回绕均不发布错误曲线；频谱与电平并发时控制仍可用，详见 SPECTRUM.md。
14. 页面 JSONC 构建、gzip 上限、文件续传、模型绑定和回退遵守 UI.md；页面加载和条件改变不自动写入设备。

这些是实现验收标准。本设计稿附带的脚本验证线格式、频谱有界组帧、页面构建/校验/读取及部分状态机边界，**尚未实现 Flutter 页面渲染器，也未在真实 HID/BLE/Wi-Fi 设备、DSP 或 Flutter 全平台上实测**。

## 15. 冻结与实施顺序

1. 冻结本规范的 Record、Segment、核心字段与错误语义；同时冻结产品 HID 描述符和 GATT UUID。
2. 从一个音量组和一个 EQ 频段开始，实现 HELLO → 描述符 → READ → WRITE → 冲突/重传 → 状态失效。
3. 用相同 golden vectors 分别验证 C 固件与纯 Dart codec，再连接三种真实传输。
4. 扩展完整音频模型、预设掉电恢复和多客户端测试；测 RAM 高水位、BLE RTT、滑条最终值收敛。
5. 按 UI.md 的标准组件、绑定与状态契约实现 Flutter 渲染器，使用已验证页面资源联调窄屏/桌面布局和回退路径。
6. 实现已确认的频谱显示，按 SPECTRUM.md 验收三种传输的完整帧率、内存和控制延迟；电平按产品需要启用。整体原子导入或 OTA 仍需另行确认需求。

待硬件确认的内容只有实际资源与产品绑定：主控/RAM、DSP 原子应用接口、真实参数范围和默认值、VID/PID/描述符、BLE 栈能力、网络模式、实时电平规模、频谱固定点数/频率表/量程及实测帧率、是否需要 OTA。它们不能用文档假设冒充已验证事实。
