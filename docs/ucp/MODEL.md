# UCP 音频参数模型

> 与 [PROTOCOL.md](PROTOCOL.md) 配套的规范性数据模型。这里定义全新的资源组织方式；不建立旧命令或旧字段的兼容映射。

## 1. 描述符的线格式

### 1.1 GroupDescriptor

LIST_GROUPS 返回 `ucp.GroupDescriptor`，定义见 [ucp.proto](ucp.proto)。下表是 Protobuf 字段号，与 group_id/property_id 的业务编号独立。未标为可选/条件的 singular 字段业务必填，即使值为 0。

| 字段号 | 名称 | 类型/规则 |
|---:|---|---|
| 1 | group_id | u16，1…65535 |
| 2 | kind | u16，见组类型表 |
| 3 | path | ASCII，最多 96 bytes，设备模型内唯一、固定 |
| 4 | label_key | ASCII，最多 48 bytes，本地化标识 |
| 5 | scope | 0=device，1=preset，2=runtime，3=meter |
| 6 | property_count | u16，1…65535 |
| 7，可选 | parent_group_id | 已存在的其他组，不能有环 |

- device：设备级配置，不随预设加载改变。WRITE 只改运行值，通过持久化能力的 SAVE_SETTINGS 显式保存，不能暗中每次写 Flash。
- preset：预设管理的运行参数，PRESET_SAVE/LOAD 覆盖此 scope 的全部值。
- runtime：运行状态/瞬时选择。可写与否由属性决定，不保存到预设。设备自动决定的状态通常只读。
- meter：实时采样，与配置修订号完全分离；只能通过 Sample 获取值。

同组属性使用相同 scope，需要不同保存行为时拆组。group_id 稳定，但不要求连续；不以数组下标计算地址。

path 语法：以小写字母、数字、`_`、`-` 组成的非空段，用 `/` 分隔，无开头/末尾 `/`，数字实例从 0 开始。例如 `input/music`、`output/main/left`、`scene/sing/mix/main`、`eq/music/band/0`。path 表达设备能力，不能使用 UI 页签索引。

### 1.2 PropertyDescriptor

DESCRIBE_GROUP 返回 `ucp.PropertyDescriptor`：

| 字段号 | 名称 | 类型/规则 |
|---:|---|---|
| 1 | property_id | u16，1…65535，组内唯一 |
| 2 | key | ASCII，最多 48 bytes，组内唯一语义名 |
| 3 | type | 0=bool，1=int，2=enum，3=text，4=bytes |
| 4 | access | 0=read，1=read_write |
| 5，可选 | unit | ASCII，最多 16 bytes；int 必填 |
| 6，可选 | decimal_exp | -6…0；int 必填 |
| 7，可选 | min | int32；int 必填 |
| 8，可选 | max | int32；int 必填且 >=min |
| 9，可选 | step | 正 int32；int 必填 |
| 10，可选 | default_value | ParameterValue，oneof 与 type 一致，read_write 必填 |
| 11，可选 | max_bytes | u16，1…128；text/bytes 必填 |
| 12，可选 | choice_count | u16，1…128；enum 必填 |
| 13 | label_key | ASCII，最多 48 bytes |

描述符最大长度必须 <=232 Protobuf bytes，让它能装入最小 L=512 的单项分页响应。组合字符串过长时使用较短的稳定 key；枚举标签经 LIST_CHOICES 分页，不能全部塞入一个描述符。

参数值：bool 必须是真布尔，0/1 不能替代；int 必须为 -2147483648…2147483647；enum 为 LIST_CHOICES 列出的非负 u16 代码；text 为 UTF-8；bytes 为 Protobuf bytes。除 int 外禁止出现 min/max/step/unit/decimal_exp；text/bytes 以外禁止 max_bytes；非 enum 禁止 choice_count。

unknown enum code 不映射为第一个选项。空文本/空 bytes 是有效值还是非法值由产品约束说明；默认允许空值，产品拒绝时返回 OUT_OF_RANGE/detail_code。字段缺省不表示写空值。

模型所有可写属性都必须有静态默认值，RESET_PROPERTIES 使用此默认值。若某功能没有合理的可重置默认值，应使用独立操作方法而非伪装成可写属性。

静态范围描述硬件允许的全集。当前输入/模式/其他参数形成的动态约束由设备在候选事务上验证；描述符不能随模式变化而静默改变。设备返回字段定位及机器可读原因，UI 可根据已知组类型提供更早的提示。

默认值使用 ParameterValue，读取项使用 PropertyValue，写入/实际值/采样项使用 ParameterEntry。三者均有 oneof value：bool_value / int_value(sint32) / enum_value(uint32) / text_value / bytes_value。必须选择一个与描述符 type 匹配的成员；未选中不得当作零值，default_value 存在但其 oneof 为空也非法。

min/max/decimal_exp 使用 sint32，step/max_bytes/choice_count 使用 uint32，继续受本表范围限制。条件字段也须检查 presence：int 的 decimal_exp=0、枚举 code=0、scope=device(0)、access=read(0)、type=bool(0) 均须显式出现。

## 2. 组类型与属性注册表

下列 kind 和 property_id 是此音频模型的标准语义。设备可省略不支持的属性，但不能改变已存在标准属性的含义、单位或类型。厂商新增组 kind / property_id 使用 `0x8000…0xffff` 范围并在模型中声明。group_id 由产品分配，不从 kind 推导。

表中的 `int(dB,-2)` 表示 type=int、unit=dB、decimal_exp=-2。min/max/step/default 均由实际硬件提供；表内没有给定实际范围，不能在 Flutter 中硬编码示例设备的上下限。

### 2.1 基本设备与运行控制

| kind | 类型 | property_id : key : type | 说明 |
|---:|---|---|---|
| 1 | device_settings | 1:display_name:text；2:ble_name:text；3:panel_locked:bool | 通常 scope=device；panel_locked 只控制设备面板，不作为远程认证 |
| 2 | bus_level | 1:level:int(step,0)；2:mute:bool；3:max_level:int(step,0)；4:startup_level:int(step,0)；5:use_startup_level:bool | music/mic/effect 分别实例化；若音量是真实 dB，则使用 kind=11 或厂商显式属性，不能改变 level 单位 |
| 3 | input | 1:source:enum；2:gain:int(dB,-2)；3:mute:bool；4:pitch:int(semitone,-2) | 每个独立输入/源一个实例；避免把来源编号当作音量属性 |
| 4 | tone | 1:bass_gain:int(dB,-2)；2:mid_gain:int(dB,-2)；3:mid_frequency:int(Hz,0)；4:treble_gain:int(dB,-2) | 简单音调处理，与精细 EQ 独立 |
| 13 | scene_control | 1:mode:enum；2:selected_scene:enum；3:active_scene:enum，只读；4:detect_threshold:int(dBFS,-2)；5:detect_time:int(ms,0) | manual/automatic 等枚举由设备发布 |
| 14 | mic_control | 1:feedback_suppression:enum | A/B 麦克风音量由各自 bus/input 实例表达 |
| 15 | preset_runtime | 1:active_slot:int(slot,0)，只读 | 0 表示启动后尚无活动预设；其他值对应 slot_id；scope=runtime |

设备上电默认值与“保存到某个预设”的值是两种概念，不能把保存预设当作保存设备名称。SAVE_SETTINGS 只保存 device scope；PRESET_SAVE 只保存 preset scope。只有能立即满足 WRITE 已应用语义的设置才发布为普通属性；需要重启/重建广播才能应用的设置需另行定义待应用操作。

scene 的各套参数作为固定组同时存在，例如 `scene/sing/...` 与 `scene/dance/...`。切换 active_scene 是选择 DSP 使用哪套已存在的参数，不改写那些存储组的参数值；其 group_rev 不因纯选择改变。只有实际值被自动控制算法改写时才推进对应组修订号。

UI 的“双麦 EQ 联调”如果只是一次用户操作同时编辑两个通道，可在 Flutter 中形成一个带两个 guard 的 WRITE，不必成为设备持久化布尔参数。若硬件本身实现持续联动，需发布厂商扩展的联动属性并按完整影响集合校验 guard。

### 2.2 EQ

| kind | 类型 | property_id : key : type |
|---:|---|---|
| 5 | eq_bank | 1:bypass:bool |
| 6 | eq_band | 1:filter:enum；2:frequency:int(Hz,0)；3:gain:int(dB,-2)；4:q:int(1,-3)；5:enabled:bool |

eq_bank 是若干 eq_band 的 parent。每个可编辑频段是独立 group，避免拖动一个频段导致整个几十段 EQ 的编辑都冲突。修改一个频段的 type/frequency/gain/q 必须作为一个候选状态校验。

标准 filter enum：0=peak，1=low_shelf，2=high_shelf，3=high_pass，4=low_pass，5=notch，6=all_pass；设备只列出它真正支持的子集。不同 band 可以支持不同子集。

q 始终表示该滤波器模型中的 Q，不能随着选择类型改成无说明的“斜率”。需要 dB/oct 阶数、shelf slope 或独立带宽时使用明确厂商属性，并在 model_id 中固定含义。不得让两个名称不同的 Q 字段隐含保存/恢复规则。

不适用于当前滤波器类型的 gain/q 值可保留，DSP 不使用；设备应允许在同一事务先切 type 再给新类型相关值，校验的是最终候选状态。UI 根据 filter 隐藏无效控件。

RESET_PROPERTIES 显式选定一个 band 的所有需要恢复属性；eq_bank.bypass 不自动随 band reset 改变。需要一键全 EQ 重置时，由客户端读取目标列表和 defaults，检查事务上限后提交；多批次时明确部分完成语义。

### 2.3 动态处理

| kind | 类型 | property_id : key : type |
|---:|---|---|
| 7 | noise_gate | 1:enabled:bool；2:threshold:int(dBFS,-2)；3:detector_window:int(ms,0)；4:attack:int(ms,0)；5:hold:int(ms,0)；6:release:int(ms,0) |
| 8 | compressor | 1:enabled:bool；2:threshold:int(dBFS,-2)；3:ratio:int(1,-3)；4:attack:int(ms,0)；5:release:int(ms,0)；6:knee:int(dB,-2)；7:makeup_gain:int(dB,-2) |

ratio=4000 表示 4:1。若有 limiter 模式，定义独立厂商枚举/模式属性，不用“0=无限大”或某个随意超大数冒充无限压缩比。滤波/门限使用 dBFS 还是 dBu 必须与真正 DSP 信号标定一致；硬件不是 dBFS 时用新的明确属性，不能复用本表单位。

### 2.4 效果器

| kind | 类型 | property_id : key : type |
|---:|---|---|
| 9 | reverb | 1:enabled:bool；2:wet_level:int(step,0)；3:dry_level:int(step,0)；4:predelay:int(ms,0)；5:decay:int(ms,0)；6:wet_invert:bool；7:dry_invert:bool |
| 10 | echo | 1:enabled:bool；2:wet_level:int(step,0)；3:dry_level:int(step,0)；4:predelay:int(ms,0)；5:delay:int(ms,0)；6:feedback:int(percent,-2)；7:right_predelay:int(ms,0)；8:right_offset:int(ms,0)；9:wet_invert:bool；10:dry_invert:bool |

wet/dry level 这里明确为硬件档位；反馈 percent raw=1250 表示 12.50%。若硬件只提供“重复次数”而非反馈比例，不做虚假换算：新增厂商属性 `repeat_count`，使用 unit=count、exp=0，并省略不支持的 feedback。

right_offset 是相对于基础 delay 的有符号偏移；候选 `delay+right_offset` 必须仍在实际延时范围内。负偏移不是负物理延时。

### 2.5 输出与混音

| kind | 类型 | property_id : key : type |
|---:|---|---|
| 11 | output_channel | 1:gain:int(dB,-2)；2:delay:int(ms,-3)；3:mute:bool；4:invert:bool |
| 12 | mixer_row | 1:mic_level:int(step,0)；2:music_level:int(step,0)；3:reverb_level:int(step,0)；4:echo_level:int(step,0)；5:mic_invert:bool；6:music_invert:bool；7:reverb_invert:bool；8:echo_invert:bool |

output_channel 一组对应一个物理声道：main/left、main/right、sub、center、surround/left、surround/right 等。不以协议字段固定“只有两个立体声输出”。需要左右联动时在一条 WRITE 中同时写两个组。

output delay 采用 0.001 ms 的工程表达，但 step 必须反映实际 DSP 分辨率，不能声称硬件真的支持 1 µs。若实际延时严格以 sample 为单位且采样率可变，应采用明确的 sample 属性和采样率信息，避免无法准确表达的固定小数伪精度。

mixer_row 是一个输出在某个场景中的输入混合。未来任意矩阵可用新的矩阵组类型，不需要增加 `SetCenter`、`SetSurround` 一类特定输出命令。

### 2.6 实时测量

kind=16，scope=meter，所有属性 read-only：

| property_id | key | type / unit | 语义 |
|---:|---|---|---|
| 1 | peak | int(dBFS,-2) | 采样窗口峰值 |
| 2 | rms | int(dBFS,-2) | 采样窗口 RMS |
| 3 | clipping | bool | 采样窗口发生削波 |
| 4 | reduction | int(dB,-2) | 动态处理衰减量，非负 |

数值低于量程时输出描述符 min，不发负无穷。峰值/RMS 的窗口由实际设备定义并固定在产品模型说明中。uptime_ms 标记采样完成时刻；这里不提供跨多设备的高精度时钟同步。

### 2.7 最终频谱

频谱是独立的可选能力（feature bit 2），不为每个频点分配 group_id/property_id，不属于可写参数组。SpectrumDescriptor、固定频率表和实时块字段见 [SPECTRUM.md](SPECTRUM.md)。频谱目录和表纳入 model_id，固定点数由设备决定，频率表按需分页到上位机缓存。

设备完成 FFT、窗函数、频带合并、平均和 dBFS 归一化，Sample.levels 是可直接显示的最终电平。上位机仅解码单位/定点精度，按已有频率表组帧和绘图。协议不要求上报或设置任何上述算法细节。

spectrum_id 的命名空间独立于 group_id。示例 spectrum_id=1、path=spectrum/output/main/left/post_eq 表示主输出左声道 EQ 后的最终频谱；point_count/频率表/量程由产品发布。开关只影响当前会话订阅，不改变 state_rev，不保存到预设/Flash。

## 3. 一个新模型的实例

以下地址只用于说明资源结构和 wire vectors；量产产品需在独立、可生成代码的模型清单中冻结所有实际实例。

| group_id | path | kind | scope |
|---:|---|---:|---|
| 1 | device/settings | 1 | device |
| 10 | bus/music | 2 | preset |
| 11 | bus/mic | 2 | preset |
| 12 | bus/effect | 2 | preset |
| 30 | input/music | 3 | preset |
| 40 | eq/music | 5 | preset |
| 41 | eq/music/band/0 | 6 | preset |
| 42 | eq/music/band/1 | 6 | preset |
| 100 | output/main/left | 11 | preset |
| 101 | output/main/right | 11 | preset |
| 200 | scene/sing/mix/main | 12 | preset |
| 201 | scene/dance/mix/main | 12 | preset |
| 300 | runtime/scene | 13 | runtime |
| 301 | runtime/preset | 15 | runtime |
| 500 | meter/output/main/left | 16 | meter |

wire vectors 使用本示例组 100 的 property_id=1 表达输出增益，遵守 kind=11 的标准语义。示例地址不构成对现有硬件实例数量和地址的确认。

### 3.1 页面绑定

设备页面语言见 [UI.md](UI.md)。JSONC 页面只引用本模型的 group_id/property_id 或独立 spectrum_id，不能覆盖类型、范围、单位、枚举或默认值。页面条件依赖已确认的运行值，控件提交继续遵守原事务规则，Event 仍为失效通知。

ui_id 是页面压缩资源的内容标识，独立于 model_id；纯页面布局变化不强制改变参数模型。页面文件根 model_id、GET_UI_INFO.model_id 与 HELLO.model_id 必须一致。构建绑定校验输入必须从本产品模型生成，示例 fixture 只是测试投影。

## 4. 模型生成与验证约束

建议以一个机器可读 YAML/JSON 文件作为产品地址表的唯一来源，从同一文件生成 C 地址常量、固件参数描述符、Dart 常量和文档；运行时线格式统一使用 ucp.proto 的 Protobuf 消息。

生成器至少检查：

- group_id、property_id、path、key 唯一；parent 无环。
- type 所需字段完整，非法组合被拒绝；枚举有非重复 code，default 在 choices 中。
- min<=default<=max、step>0、默认值满足步进；缩放后不会溢出 int32。
- 标准 kind/property 语义、单位、缩放与本注册表一致。
- 描述符长度 <=232；每个标量连同 READ_GROUP 的单项响应能放入 512-byte Record。
- 参数到 DSP 读写函数的映射完整，read-only 参数没有意外写入口。
- 被 PRESET_LOAD 覆盖的全部 preset 参数都有初始化和持久化表示。
- 频谱实例 ID/path 唯一，描述符长度 <=232 bytes，point_count 为 1…4096，完整频率表长度恰好等于点数且严格递增；分页和最坏取值的实时块均可装入协商 Record。
- 模型内容（含频谱描述符和固定频率表）变更必然改变 model_id，且固件报告与生成产物相同。

本稿定义了资源语义和描述符线格式，未读取或修改 DSP 固件，因此不声称已经知道硬件的真实 min/max/default、滤波器公式、Flash 布局或原子应用接口。
