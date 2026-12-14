# UCP 设备页面描述

> UCP 1.0-draft 的规范组成部分，2026-09-09。页面格式 `ui_schema_version=1`，文件传输使用 feature bit 3。主协议见 [PROTOCOL.md](PROTOCOL.md)，结构约束见 [ui.schema.json](ui.schema.json)，消息见 [ucp.proto](ucp.proto)。

## 1. 职责与生命周期

设备在 Flash 提供一个只读页面资源：**JSONC 源文件 → 校验 → 紧凑 UTF-8 JSON → gzip**。上位机取得文件、校验和解压后，由内置 Flutter 组件注册表渲染。设备运行时只需按偏移读取压缩字节，无需解析 JSON、执行压缩或提供通用文件系统。

页面文件决定页面、分组、布局意图、组件、文案与资源绑定。参数的类型、读写权限、范围、步进、单位、枚举和默认值来自现有参数描述符；当前值和修订号来自状态同步。页面不能重复定义或覆盖这些信息，也不嵌入运行值。

slider/switch 等产生的用户操作进入统一 UCP 客户端，遵守 WRITE、guard、响应、重试和最终值确认。**Event 保持当前 STATE_INVALIDATED → 按需 READ_GROUP 的机制**，不增加直接推送参数的 Event。UI 没有另一套通信入口。

频谱组件只显示设备提供的最终电平；FFT、加窗、频带合并、平均、dBFS 归一化全部由设备完成。UI 描述文件不传滤波器公式或分析程序，不改变 [SPECTRUM.md](SPECTRUM.md) 的职责。

App 自己管理连接页、设备发现、权限提示、下载进度、错误反馈和通用参数回退界面。设备页面在连接与资源校验完成后挂载。增加页面、排列和既有组件绑定可以只改页面资源；新增组件语义或未知主版本需要升级渲染器。

## 2. JSONC 源文件与烧录产物

### 2.1 输入约束

首版 JSONC 明确定义为标准 JSON 加 `//` 行注释和 `/* ... */` 块注释；不支持尾随逗号、单引号、未加引号的键或嵌套注释。字符串中的 `//`、`/*` 必须原样保留。重复对象键一律拒绝，不采用“最后一个覆盖”。

源文件为无 BOM 的有效 UTF-8，最多 1 MiB（含注释）。所有数值使用 JSON 整数字面量，范围 -2147483648…4294967295；不使用小数、指数、NaN/Infinity。无效 Unicode、控制字符、解析错误或绑定错误必须使构建失败，不生成可烧录产物。

构建工具先按词法识别注释，再使用标准 JSON 解析器处理结构和字符串，不用正则删除注释。[build_ui.py](build_ui.py) / [ui_reference.py](ui_reference.py) 是可运行参考；JSON Schema 校验由 [ui_validate.cjs](ui_validate.cjs) 调用 Ajv 完成。

### 2.2 输出约束

- `ui.json`：紧凑 UTF-8 标准 JSON，无注释、BOM、尾随换行；参考构建器按键排序以稳定输出，数组顺序保持不变。键序不是客户端合法性要求。
- `ui.json.gz`：对完整 ui.json 编码的一个 gzip member，校验 trailer CRC/ISIZE；不接受多 member、拼接其他数据或尾部填充。设备原样存储、按压缩字节偏移读取。
- `ui.meta.json`：构建期诊断元信息，model_id/ui_id 用十六进制字符串保存；线上必须分别转成 bytes16/bytes32。max_chunk_bytes 是会话值，由设备根据 L 和真实编码缓冲计算，不固化在文件内容中。
- `ui.dependencies.json`：构建检查结果，列出引用的组、电平和频谱；是调试产物，不是下载页面时必须传输的第二份协议。

压缩输出最多 64 KiB，解压后最多 512 KiB。固定构建工具版本、压缩参数和 gzip 时间/文件名元信息可使同一构建环境输出可重复；不承诺不同压缩器产生相同字节。ui_id 始终按实际压缩产物计算，不把逻辑等价的 JSON 当成相同文件。

压缩上限只约束文件，不改变单条 Record 的 4096-byte 硬上限。固件构建/烧录要把固件参数模型、页面资源及元信息作为一致的一组产物发布；不能先切换模型再继续提供旧绑定文件。参考脚本本身不执行烧录或设备更新。

## 3. 页面格式与组件注册表

### 3.1 根对象、页面与公共字段

根对象只有三个必填字段：

| 字段              | 规则                                                   |
| ----------------- | ------------------------------------------------------ |
| ui_schema_version | 固定为 1，与 wire_version 独立                         |
| model_id          | 32 个小写十六进制字符，对应 HELLO.model_id 的 16 bytes |
| pages             | 1…32 个页面，数组顺序为导航顺序                       |

页面包含 `id, title, children`，可选 `visible_when`。所有页面和组件的 id 在整个文件内唯一，格式 `[a-z][a-z0-9_]{0,47}`，用于 Widget key 和本地展示状态；不是参数地址。

组件必填 `id, type`，可选 `label, visible_when, enabled_when`，再加注册表规定的专用字段。title/label 是 1…192 UTF-8 bytes，text 是 1…2048 bytes。标签省略时，绑定组件使用模型 label_key 的主机本地化文本；无法解析时显示资源 path/key。首版页面自带文案使用 UTF-8 字符串，不定义另一套翻译资源下载机制。

每个 children 为 1…128 项；页面和组件合计最多 1024 个节点；页面算第 1 层，组件树最多 16 层。完整 JSON 的对象/数组结构深度最多 40。`ui.schema.json` 约束局部结构，跨节点唯一性、UTF-8 字节数、全局数量/深度和模型引用另做语义校验。

首版拒绝未知字段、未知组件 type 和非法属性组合。渲染器必须支持版本 1 的全部注册组件；不能因为忽略了一个未知控件而把不完整页面宣告为完整支持。版本不支持或校验失败时使用第 7 节回退路径。

### 3.2 组件

| type          | 专用字段                                   | 绑定与行为                                                            |
| ------------- | ------------------------------------------ | --------------------------------------------------------------------- |
| section       | title, children                            | 带标题的纵向分区                                                      |
| grid          | children；可选 max_columns、min_item_width | 自适应等宽网格，按行排列                                              |
| text          | text                                       | 显示纯文本，不解析 HTML、Markdown 或可执行链接                        |
| slider        | binding；可选 scale                        | 可写 int；连续拖动，scale=linear/log，缺省 linear；log 要求模型 min>0 |
| number        | binding                                    | 可写 int；按模型单位显示与输入，确认输入后提交                        |
| switch        | binding                                    | 可写 bool                                                             |
| select        | binding                                    | 可写 enum；从 LIST_CHOICES 获取 code/标签，不按选项下标写入           |
| text_input    | binding                                    | 可写 text；按模型 max_bytes 检查 UTF-8 长度，用户确认后提交           |
| value         | binding                                    | 显示 bool/int/enum/text 的当前值；只读展示，也可绑定可写属性          |
| meter         | binding                                    | meter scope 的 int，要求 bit 1；使用电平订阅                          |
| eq            | bank_group_id, band_group_ids              | 使用标准 EQ 组，见第 3.4 节                                           |
| spectrum      | spectrum_id；可选 interval_ms              | 使用固定频率表和最终频谱 Sample，要求 bit 2；默认请求间隔 100 ms      |
| presets       | 无                                         | 内置预设列表、加载、保存、改名流程，要求 bit 0                        |
| action_button | label, action                              | 有限操作按钮，见第 3.5 节                                             |

`binding` 只有 `{group_id, property_id}`，两者 1…65535。普通绑定与条件不得引用 meter scope；meter 控件只引用 meter scope。除 meter 外的标量编辑组件要求 access=read_write，value 可展示 read 或 read_write。bytes 参数首版没有可编辑页面组件；页面不得把任意 bytes 当文本处理。

UI 只引用地址，不能写 min/max/step/unit/current_value/enum_options。上下限、整数定点转换、量化步进均使用权威模型。slider 的线性/对数仅指手势位置到参数值的显示映射，最终写入仍为合法 raw int。

### 3.3 响应式布局

页面和 section 按数组顺序纵向排列，布局从当前可用的逻辑宽度计算。grid 的 max_columns 范围 1…4，缺省 2；min_item_width 范围 160…640 逻辑像素，缺省 240。

渲染器使用自己的统一间距/主题。在满足最小期望宽度的前提下尽量增加列数，最多 max_columns；空间不足时降为单列，允许控件收缩至可用宽度，不强制产生横向溢出。标题换行、大字号、键盘和系统安全区域由主机处理。页面描述不指定绝对坐标、平台名、Flutter 类名或设备物理像素。

### 3.4 EQ 与频谱

eq_bank 必须为 kind=5，并提供可写 bool 属性 1（bypass）。band_group_ids 为 1…32 个不重复 ID，按数组顺序显示，每个组为 kind=6，parent_group_id 指向该 bank；必须提供 MODEL.md 的可写属性 1…5，类型、单位和定点指数符合注册表。缺少某些标准属性的设备可以使用基础组件描述其实际参数，不伪造完整 EQ 能力。

内置 EQ 组件显示设备支持的滤波器选项以及频率、增益、Q、启用状态；同一次编辑涉及多个字段时用一个原子 WRITE。页面不提供滤波器公式，首版不要求上位机计算理论频响曲线。band 数量与单次原子写入容量是两个不同限制。

spectrum 绑定已存在的 spectrum_id，不在 UI 中重复点数、频率表或量程。提供本地开启/关闭操作，默认关闭；挂载页面本身不自动开启频谱。interval_ms 范围 20…5000，设备响应的实际间隔为准。

页面切换/条件隐藏/组件销毁/断连时释放频谱需求。每会话仍只支持一条活动频谱：主机统一管理；开启另一条时明确切换，不能让多个 Widget 各自订阅并反复覆盖。多个控件引用同一个频谱时可共享已开启数据。自动释放后再次显示默认保持关闭。

可见 meter 控件由主机合并为一份电平订阅，重复地址去重。最多同时订阅 16 个不同地址，优先按当前页面控件顺序选取；超额控件明确显示未订阅，不伪造零值。隐藏控件释放引用。meter 和频谱不参与配置 Event。

### 3.5 有限操作

action 首版支持两种结构：

```json
{"op":"reset_properties","targets":[{"group_id":41,"property_id":3}]}
```

```json
{"op":"save_settings"}
```

reset_properties 的 targets 为 1…32 个不重复、可写且有默认值的普通参数地址。主机获取最新 guard，再执行 RESET_PROPERTIES；按 HELLO.max_write_entries/max_write_groups 和完整请求/响应大小检查容量。放不下时显示无法一次重置，不自动拆成多次且不完整的操作。设备仍校验联动 guard 和最终约束。

save_settings 要求 bit 0，读取当前 state_rev/store_rev 后执行 SAVE_SETTINGS；显示持久化完成/失败结果。presets 组件从 LIST_PRESETS 获取目录，用户选择槽位后执行既有保存/加载/改名方法，包含原有 revision guard；页面不定义这些操作的原始 method 编号、请求字节或自动执行脚本。

任何动作都由显式用户交互触发。页面挂载、条件变为 true、读取新状态或资源下载完成，不执行参数写入/重置/保存/加载。不得在 UI 文件中嵌入 Dart/JavaScript、表达式 eval、网络 URL 动作或任意原始 RPC。

## 4. 条件与状态同步

visible_when / enabled_when 首版各支持一个原子条件：

```json
{"binding":{"group_id":300,"property_id":1},"op":"eq","value":1}
```

op 只能为 eq/ne；value 必须与模型的 bool/int/enum/text 类型严格一致，不做字符串/数字/布尔强制转换。enum 值必须存在，int 在模型范围内，text 符合字节上限。首版不定义嵌套逻辑、算术表达式或程序执行。

父子条件逐层组合：有效可见性为父可见且自身 visible_when 为 true；有效可操作性还要求父 enabled、自身 enabled_when 为 true、绑定状态已确认、会话有效且读写能力允许。条件缺省表示 true。

条件读取 **confirmed 状态**。缺值、过期或断连为 unknown，不等于 false 或零；主机显示等待/陈旧占位并禁用操作，先刷新条件引用。即使节点当前隐藏，也要保留其条件依赖的状态订阅/刷新，才能在条件改变时重新显示。

多个控件绑定同一参数时共享 confirmed/pending 状态。拖动中的本地 pending 预览与设备确认值分开；Event 使组标脏并触发 READ_GROUP，读回不能覆盖手指下的预览。提交前重新检查当前条件和连接状态；设备的业务校验始终是最终依据。界面条件是展示与交互规则，不是设备认证或权限机制。

## 5. 文件传输与缓存

### 5.1 能力发现与 GET_UI_INFO，0x0070

HELLO 使用 bit 3 表示页面资源能力；设备支持时提供一个文件，客户端是否使用设备页面由自己决定。bit 3 与预设/电平/频谱独立。未选中 bit 3 返回 UNSUPPORTED_METHOD，核心参数协议和通用界面仍可用。

Request 为 Empty；成功 Response 为 GetUiInfoResponse：

| 字段号 | 字段              | 类型和约束                                        |
| -----: | ----------------- | ------------------------------------------------- |
|      1 | ui_schema_version | uint32，非零；本稿为 1，主机不支持时不必下载文件  |
|      2 | model_id          | bytes16，与 HELLO.model_id 及文件根 model_id 一致 |
|      3 | ui_id             | bytes32，完整压缩文件精确字节的 SHA-256           |
|      4 | compression       | uint32，1=gzip                                    |
|      5 | compressed_size   | uint32，1…65536                                  |
|      6 | uncompressed_size | uint32，1…524288，解压后 UTF-8 字节数            |
|      7 | max_chunk_bytes   | uint32，1…min(1024,L-72)，按实际缓冲确定         |

所有字段业务必填。L-72 为本稿选取的保守封装预算，覆盖 bytes32 ID、最大文件偏移、bytes 长度标签以及 Record 头/CRC；固件若还有其他实现限制可返回更小值。不是所有设备都必须提供 1024-byte 数据块。

ui_id 仅用于缓存标识与完整性检查，不是认证、签名或密钥。布局或文案变化可以只改变 ui_id 而不改变 model_id；参数/频谱模型变化仍按既有规则改变 model_id，页面必须重新绑定正确模型。

一个会话中的页面文件与上述元信息（含 max_chunk_bytes）保持不变。发布新页面前结束旧会话，由新 HELLO 重新发现，不引入 UI_CHANGED Event。型号相同也不能跳过 model_id/ui_id 检查。

### 5.2 READ_UI_CHUNK，0x0071

Request 为 ReadUiChunkRequest：

| 字段号 | 字段   | 类型和约束                                 |
| -----: | ------ | ------------------------------------------ |
|      1 | ui_id  | bytes32，必须与本会话文件匹配              |
|      2 | offset | uint32，压缩文件偏移，0…compressed_size-1 |
|      3 | length | uint32，1…max_chunk_bytes                 |

Response 为 ReadUiChunkResponse：

| 字段号 | 字段   | 类型和约束                                                  |
| -----: | ------ | ----------------------------------------------------------- |
|      1 | ui_id  | bytes32，原样回显                                           |
|      2 | offset | uint32，原样回显                                            |
|      3 | data   | bytes，数量恰为 min(length,compressed_size-offset)，1…1024 |

data 是**普通参数 bytes 最大 128 字节规则的明确例外**，只有该消息字段允许扩大。实际 Record 仍 <= L；元信息足以计算结尾，不增加模糊的空块/结束包。offset==compressed_size 或 length 超过公布上限返回 OUT_OF_RANGE；ui_id 不匹配返回 CONFLICT，ErrorDetail.field_path="ui_id"。缺字段/非法格式返回 INVALID_ARGUMENT；方法错误遵守主协议缓存规则。

读取使用普通 Request/Response，最多一个在途；超时重传原 request_id 和原完整字节。成功后用新 ID 读取下一 offset。设备不维护文件游标或下载任务，不把读取请求变成 Sample；所有三种传输采用相同方法。频谱/电平按原调度低于控制响应优先级。

### 5.3 初次连接、缓存与恢复

```mermaid
sequenceDiagram
  participant H as Flutter 上位机
  participant D as 设备
  H->>D: HELLO（请求所需能力，含 bit 3）
  D-->>H: model_id / L / selected_features
  H->>D: GET_UI_INFO
  D-->>H: ui_id / schema / 大小 / 块容量
  H->>H: 检查已验证缓存
  opt 未命中
    loop 读取压缩文件的连续块
      H->>D: READ_UI_CHUNK(ui_id, offset, length)
      D-->>H: 同 ID/offset 的精确文件字节
    end
    H->>H: SHA-256 → 有界gzip解压 → JSON结构校验
  end
  H->>D: 获取/复用模型描述符，订阅状态并读取所需组
  H->>H: 校验绑定 → 挂载页面 → 接受用户操作
```

缓存键采用 `(device_id, model_id, ui_id, ui_schema_version)`。只在完整哈希、解压、结构和模型绑定检查全部成功后把文件标为已验证并原子替换旧缓存。失败不得把半份文件标为有效，也不得借用其他 model_id 的页面继续操作。

只读文件允许按 offset 续传，但重连后必须先新 HELLO/GET_UI_INFO，确认 model_id、ui_id、压缩算法、schema 和两个大小均一致，才可复用旧前缀；max_chunk_bytes 可随新会话改变。新会话使用新的 request_id 序列，不重放旧请求。完整下载后仍校验整文件哈希；旧前缀不是可信的已完成文件。

当 ui_schema_version 不支持时直接进入回退路径。主机解析支持版本时使用严格字段校验；新增不兼容语义必须增加 UI 版本，不把未知动作悄悄当成已有动作。wire_version 不因页面布局变更而改变。

## 6. Flutter 渲染器契约

建议在现有分层旁增加纯数据层 `ucp_ui_schema`（解析、校验、依赖分析），以及 Flutter 层 `ucp_ui_renderer`（组件注册、布局和用户交互）。文件下载属于 ucp_client 的普通 RPC 调度，缓存/解压完成后才把已验证的数据树交给渲染器。

渲染器接收 `ValidatedUiDocument + ModelRegistry + StateStore + DeviceClient`，而非把 transport 直接传给 Widget。节点 id 是稳定 Widget key；组件只向 DeviceClient 提交类型化意图，不能自行分配请求 ID、写入底层链路或绕过 guard。

挂载过程要先构建依赖集合，获取所需描述符/枚举和初始状态。同一 model_id 的模型缓存可以复用；订阅状态仍遵循先订阅、再读、记录最高脏修订号。确认状态到达前显示加载态，禁止把默认值当作设备当前值。

设备页面中用到的功能在 selected_features 中未选中时，相应组件显示不可用原因并禁用；缺失真实模型地址/类型则属于绑定失败，应回退整个设备页面。预设目录、频谱和电平由各自统一管理器调度，避免多个 Widget 相互覆盖订阅。

文本输入/数字输入提供明确提交动作，滑条采用已有的未发送意图覆盖及松手最终确认；错误映射使用主机本地化。加载预设/重置后的状态通过原协议同步，不重新下载 UI 文件。App 后台/断连时撤销组件的实时订阅需求，恢复后先重新建会话和同步，不自动执行挂起期间的按钮或写入。

gzip 解码要选用 Web 和原生均可用的实现；`dart:io` 只适用于非 Web，`package:archive/archive.dart` 提供两者可用的接口。无论使用哪种库，都要在输出过程中执行大小限制，而非全部解压后再检查。[Dart 平台约束](https://dart.dev/libraries/dart-io)、[archive](https://pub.dev/packages/archive)

## 7. 资源上限与回退

下载前检查本地支持版本、模型匹配、压缩/解压长度上限和块容量；下载过程中检查每条响应的请求关联、ui_id、offset、精确 data 长度和累计长度。完成后先验证完整压缩文件 SHA-256，再有界解压，检查实际解压字节数、gzip 完整性及唯一 member；之后才解析 JSON、做结构和绑定检查。

生产解码器要在词法扫描/解析时限制 40 层 JSON 结构深度，再限制 16 层 UI 树、1024 节点及每个列表/文本长度。不能先创建无限大的对象树后才校验。缓存与渲染期间可能同时存在压缩字节、解压字节、JSON 对象和 Widget 状态，主机需预算真实峰值；文件大小不等于全部内存开销。

没有 bit 3、页面版本不支持、资源损坏或绑定失败时，连接能力继续可用；主机展示明确的页面加载原因并回退到参数模型生成的基础界面。回退界面仍遵守描述符、guard 和原协议语义。不得加载旧模型页面，或把缺失控件/解析失败当作参数零值。允许用户重试读取资源，但不自动进行无界下载循环。

## 8. 构建示例、校验和实施顺序

示例文件 [examples/ui.jsonc](examples/ui.jsonc) 含输出、EQ/频谱、设备/预设三个页面。构建时的 [ui-model.fixture.json](examples/ui-model.fixture.json) 是**已验证描述符的示例投影**，用于检查地址、类型、单位、默认值和能力；不是实际硬件参数清单，也不是另一份线上模型。正式产品应从同一产品模型生成该投影和固件描述符，保持 model_id 一致；不要手工维护相互独立的地址表。

投影根字段：model_id、features（设备能力位图）、groups 和 spectra。groups 包含 group_id/kind/scope/parent_group_id 及 properties；properties 保留 property_id/type/access、相关 min/max/unit/decimal_exp/max_bytes、enum choices 代码和 default_value。spectra 只需包含 spectrum_id。构建参考假定这份投影来自已验证模型，不替代 MODEL.md 的完整模型检查。

依赖：Python、protobuf、grpcio-tools、Node.js、Ajv 6.12.6。仓库已有 Ajv 时可直接运行；独立使用本目录时可执行 `npm install --prefix docs/ucp` 安装 [package.json](package.json) 的构建依赖。

```text
python docs/ucp/build_ui.py --source docs/ucp/examples/ui.jsonc --model docs/ucp/examples/ui-model.fixture.json --out docs/ucp/examples/ui-built
python docs/ucp/reference_codec.py
```

示例输出目录 [examples/ui-built](examples/ui-built) 包含可烧录 gzip、紧凑 JSON、元信息和依赖报告。元信息配合固件常量/资源索引使用，本步骤没有写入真实设备。

验收至少覆盖：

1. 注释/转义字符串/重复键/非法 UTF-8/尾随逗号；JSON 深度、节点和字节上限。
2. 未知组件/字段、只读参数误绑定、枚举和条件类型错误、EQ 父组/单位错误、未声明频谱。
3. gzip 损坏、截断、多 member、尾随数据、哈希/解压长度不匹配，全部在渲染前拒绝。
4. 512-byte Record 下大于 128 bytes 的文件块，三种承载重组后内容一致；原参数 bytes 仍限制 128。
5. 丢响应后同 ID 重试、错 offset/ui_id、续传、资源变化、旧模型缓存均不混入文件。
6. 首次加载/条件变更/页面销毁不产生意外参数写入；条件未知时禁用，隐藏节点仍观察条件依赖。
7. 桌面/窄屏、大字号、文本键盘、UI失效回退，以及频谱/电平共享订阅需要 Flutter 真机验收。

本步骤交付页面语言、schema、构建/读取参考、示例及协议集成；**尚未实现 Flutter Widget 渲染器，也未烧录或联调真实设备**。实施时先让标准组件消费已验证数据树，再连接真实 DeviceClient，无需重做文件格式或引入脚本执行。
