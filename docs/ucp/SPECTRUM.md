# UCP 频谱能力

> UCP 1.0-draft 的规范组成部分，2026-09-08。主协议见 [PROTOCOL.md](PROTOCOL.md)，消息字段以 [ucp.proto](ucp.proto) 为准。本能力使用 feature bit 2。

## 1. 设备与上位机的职责

**设备提供可直接绘制的最终频谱。FFT、窗函数、频带合并、平均和 dBFS 归一化全部由设备端完成。** 上位机只负责发现能力、获取固定频率表、开启/关闭订阅、验证并组装报文、解码定点数和绘制曲线。

协议不传 PCM、复数 FFT 结果或待归一化功率，也不要求上位机获取、选择或配置 FFT 长度、窗函数、合并规则、平均系数。不得让上位机通过补做信号处理才能正确显示数据。设备内部算法属于固件实现。

一个 `spectrum_id` 表示一个固定测量位置的一条最终曲线，例如 `spectrum/output/main/left/post_eq`。左右声道是不同实例；产品也可提供设备计算完成的混合曲线。本基线每会话最多开启一条频谱，电平订阅可同时存在；不同会话互不覆盖。

频点不是可写参数，不为每个点创建 group/property；频谱开关属于会话订阅，不进入预设、Flash 或参数修订号。频谱和电平 Sample 都不需要上位机 Response，也不占用主机的在途 RPC 名额。

## 2. 能力发现和固定描述符

HELLO 的 requested_features / selected_features 使用 bit 2 表示本能力，独立于 bit 1 电平能力。`GET_INFO.spectrum_count` 是设备固定频谱实例数量，范围 0…16，与客户端是否选中 bit 2 无关。无频谱设备返回 0；有实例的设备必须实现 bit 2。未选中 bit 2 的会话不能调用频谱方法。

### 2.1 SpectrumDescriptor

| 字段号 | 字段 | 类型和规则 |
|---:|---|---|
| 1 | spectrum_id | uint32，业务值域 1…65535；独立于 group_id |
| 2 | path | ASCII，最多 96 bytes；采用 MODEL.md 的 path 语法，固定标识测量位置，频谱目录内唯一 |
| 3 | label_key | ASCII，最多 48 bytes；供上位机本地化 |
| 4 | point_count | uint32，1…4096；设备决定的完整曲线点数 |
| 5 | unit | string；本能力固定为 `dBFS`，值已经由设备归一化 |
| 6 | decimal_exp | sint32，-6…0；显示值 = raw × 10^decimal_exp |
| 7 | min | sint32；最终电平的有限下限 |
| 8 | max | sint32，严格大于 min；最终电平的有限上限 |
| 9 | min_interval_ms | uint32，20…5000；设备计算能力允许的最小发送间隔，不是当前链路吞吐承诺 |

以上 singular 字段均为业务必填，即使为零也必须显式编码。单个描述符最多 232 Protobuf bytes。推荐显示量化为 0.1 dB，例如 min=-1200、max=0、decimal_exp=-1；产品必须按真实能力发布，不能硬编码该例。

上位机读取单位与 decimal_exp 只为解释数值。例如 -635、exp=-1 表示 -63.5 dBFS，这不是 FFT 或归一化。设备把低于下限/静音的测量结果输出为 min，高于上限输出为 max；不传 NaN、正负无穷或无说明哨兵。测量源暂不可用时暂停产生完整帧，上位机按第 5 节显示陈旧状态，不能伪造一帧零电平。

### 2.2 LIST_SPECTRA，0x0060

Request：`ListSpectraRequest {after_spectrum_id, limit}`。

- after_spectrum_id 为 u16，首次为 0；按 spectrum_id 严格升序返回大于该游标的实例。
- limit 为 1…16；设备可因 Record 容量返回更少项，存在剩余实例时至少返回一项。

Response：`ListSpectraResponse {spectra:[SpectrumDescriptor...], next_after}`。还有下一页时 next_after 为本页最后一个 ID，结束为 0。空目录/游标已越过末尾时 spectra 为空、next_after=0。目录总数与 spectrum_count 相符。

### 2.3 READ_SPECTRUM_FREQUENCIES，0x0061

Request：`ReadSpectrumFrequenciesRequest {spectrum_id, offset, limit}`。

- spectrum_id 必须存在；offset 从 0 开始，必须小于 point_count。
- limit 为 1…128。每个频率是 uint32 毫赫兹，例如 31250 表示 31.25 Hz；0 只可能出现在首点。

Response：`ReadSpectrumFrequenciesResponse {spectrum_id, offset, frequencies_millihz:[uint32...], next_offset}`。

- spectrum_id、offset 原样回显，返回从 offset 开始的连续 1…limit 项。设备根据实际编码长度缩短页面，确保 Record <= L。
- 尚有数据时 next_offset=offset+返回数量；最后一页 next_offset=0。不得返回没有进展的空页。
- 完整频率表长度必须恰好为 point_count，频率在整个表上严格递增，包括页面边界。频点顺序直接决定后续 levels 的对应位置。

频率表只在初始化/缓存失效时读取，Sample 不重复发送频率。客户端只按频率定位横坐标，不从采样率或 FFT 长度反推频率。

### 2.4 缓存和固定性

频谱目录、描述符、频率表纳入设备 `model_id`。缓存键为 `(device_id, model_id, spectrum_id)`；相同 model_id 可以复用完整且已验证的缓存。分页未完成的频率表不得标为可用。

同一 model_id 下，点数、频率、顺序、测量位置、单位、量化和范围均固定；上位机不能请求改变点数或频率。链路拥塞只能降低发送频率/丢弃帧，不能静默抽掉频点。设备内部采样率等条件改变时仍须输出相同固定坐标；若做不到，则在发布新模型前结束全部现有会话、改变 model_id，由新 HELLO 重新发现。

## 3. 开启、关闭和发送间隔

### 3.1 SUBSCRIBE_SPECTRUM，0x0062

Request：`SubscribeSpectrumRequest {spectrum_id, enabled, interval_ms}`。

- spectrum_id 是已存在实例；enabled=true 时 interval_ms 为 20…5000。
- enabled=false 时 interval_ms 必须为 0。
- 所有字段必填；不接受未声明的字段或用省略字段表达关闭。

成功 Response：`SubscribeSpectrumResponse {spectrum_id, enabled, actual_interval_ms, subscription_id, chunk_points}`。

启用时：

1. 检查能力、地址、资源和当前链路；BLE 还必须已启用 Sample TX Notify，否则 INVALID_STATE。
2. 返回 actual_interval_ms，满足 `max(interval_ms, min_interval_ms) <= actual_interval_ms <= 5000`。设备须同时预算现有电平/其他会话与控制流量，不能按频谱独占链路估算。不能接纳则返回 BUSY，不改变原订阅。
3. subscription_id 等于这次成功启用请求的 Record.id；它只是订阅代次标识，不是认证令牌。chunk_points 为 1…min(128, point_count)，整个订阅期间固定，计算规则见第 4 节。
4. 在产生成功响应的逻辑时点原子替换该会话原频谱订阅。更换频谱或更新间隔也使用 enabled=true 的新请求；成功后新 subscription_id 生效、frame_id 从 1 开始，旧待发帧丢弃。

关闭时：

- 当前无订阅，或订阅的 spectrum_id 与请求一致：成功；Response 回显 spectrum_id、enabled=false，actual_interval_ms/subscription_id/chunk_points 全部显式为 0。
- 当前订阅的是其他 spectrum_id：返回 INVALID_STATE，不影响另一条订阅。这样迟到的关闭意图不会关闭后来选择的其他频谱。
- 成功响应产生前停止为被关闭订阅生成/排队新块，清理待发帧。已提交到底层的片段可能继续到达；它们保留原 subscription_id，上位机按当前订阅过滤。

遵守主协议 RPC 去重：相同 request_id/完整字节的重试只重发原响应，不能再次创建订阅或重置 frame_id。业务失败保留原订阅；订阅开关/周期调整均不改变 state_rev/store_rev。断连、新 HELLO 自动释放本会话订阅，不能停止其他会话的测量；设备可共享内部计算并按订阅引用管理资源。

### 3.2 接收准备和速率语义

上位机先获取频率表、安装接收处理、在 BLE 上启用 Sample TX，再发启用请求。只有与成功 Response 匹配的 subscription_id 才作为当前订阅；响应处理前到达的 Sample 允许直接丢弃，下一完整帧可恢复。BLE 的控制指示与采样通知之间不保证主机回调先后，不能以“先到 Sample”推断订阅失败。

actual_interval_ms 是相邻频谱帧开始发送的最小间隔，设备允许更慢或跳过帧，不允许补发积压帧来追赶原定帧率。设备算法可以自行连续计算；协议周期不要求上位机参与算法调度。改变协商目标需新的订阅请求，短期拥塞下实际帧率降低不改变 subscription_id。

## 4. SPECTRUM_SAMPLE，0x8003，kind=4

每条 Record 承载一帧频谱的一块，Payload 类型为 `SpectrumSample`：

| 字段号 | 字段 | 类型和规则 |
|---:|---|---|
| 1 | spectrum_id | uint32，当前订阅的频谱 ID |
| 2 | subscription_id | uint32，当前成功启用请求的 request_id |
| 3 | frame_id | uint32，1…0xffffffff；每订阅独立递增，不回绕 |
| 4 | captured_at_ms | uint32，设备本次频谱采样窗口结束时刻，与 uptime_ms 使用同一单调毫秒时基 |
| 5 | first_bin | uint32，本块在完整频率表中的起始下标，从 0 开始 |
| 6 | levels | packed repeated sint32，1…128 个设备计算完成的最终电平 |

普通 singular 字段全部业务必填，含 first_bin=0/captured_at_ms=0。每个值必须在描述符 [min,max] 内；`levels[i]` 对应 `frequencies_millihz[first_bin+i]`。除定点解码和画图坐标变换外，上位机不对这些值做信号处理。

### 4.1 三种编号各司其职

- Record.id 是会话内所有 Sample Record 共用的序号，电平与频谱共同递增；启停订阅不重置它。
- subscription_id 区分一次启用/调整操作，防止关闭再开启时旧帧污染新显示。
- frame_id 把多条 Sample 归入同一完整频谱；只给实际开始发送的快照分配，待发快照被替换时不必消耗 frame_id。同帧所有块具有相同 captured_at_ms。

Record.id 用于忽略重复/旧 Record，但其缺口可能来自电平或其他频谱块，不能直接当作频谱帧号。frame_id 或 Sample 序号用尽前结束会话，重新 HELLO；captured_at_ms 与 uptime_ms 一样允许模 2^32 回绕，不能当 UTC 或跨设备同步时间。

### 4.2 块大小、Record 容量和顺序

令 N=point_count，P=chunk_points。每帧块起点必须为 `0, P, 2P, ...`；每块数量为 `min(P, N-first_bin)`。末块外必须填满 P 点。不允许空块、重叠、越界、自行改变 P 或省略无变化频点。N 可以大于 128，因为 128 是每条 Payload 的数组上限，不是整条曲线的上限。

设备在订阅时选择 P：按描述符 min/max 的最大 varint 长度、各 ID/时间戳的最坏编码长度以及全部固定头/CRC 开销，确保所有合法取值下每块 Record 都能装入 L。不能只按当前接近零的测量值估算。P 上限为 128，可以因容量或控制延迟预算选择更小值；一旦响应确定，本订阅固定。

底层 Segment 分片只解决一个 Record 的传输，不能突破 Record 上限。频谱按本节分为多个独立合法 Record；每个 Record 单独 CRC，全部块来自同一个不可变的设备计算结果。上位机必须收到 N 个有效值后一次发布整帧，不能混用相邻帧的半幅曲线。

同一帧按 first_bin 升序发送，不交错两帧的频谱块。HID/WS 可在频谱块之间发送控制响应/事件；BLE 所有 Sample 共用 Sample TX，同一 Record 的 Segment 不交错，电平可以在频谱块之间发送。任一方向的底层重组规则保持不变。

## 5. 丢帧、背压和有界接收

Sample 不需要业务 Response、ACK/NAK 或补发请求。HID、BLE、WebSocket 自身可能提供传输层可靠性，但 UCP 不重传过期频谱。

设备每个频谱订阅最多保留一个发送中的不可变帧和一个最新待发帧。新计算结果只替换未开始发送的帧，不覆盖发送中的帧；否则慢链路可能永远传不完一帧。按实际背压节流，禁止提前把所有待发帧塞进 HID/BLE/TCP 队列。正常情况下先完成已开始帧；关闭/替换订阅、断连或无法继续发送时可中止，接收端按下述规则恢复。

控制响应优先于状态事件；Sample 只使用剩余发送机会。电平与频谱在 Record 边界公平调度，不能被另一条连续 Sample 流永久饿死。底层已提交的包不能撤回，须限制提交窗口并测量最坏控制延迟。

上位机对当前订阅只保留一帧组装缓冲，最多 N 个 int32，以及一帧已发布显示值。处理顺序：

1. 先验证 Record/CRC/会话及公共 Sample 序号，再检查频谱 ID、subscription_id；旧订阅直接丢弃，不分配新缓冲。
2. 新的更大 frame_id 到达时丢弃旧未完成帧。新帧必须从 first_bin=0 开始；若首块缺失，整帧丢弃，等待更大 frame_id。
3. 同帧只接受恰好接续的位置、约定的块长、相同 captured_at_ms 和有效值域；缺块、重叠、乱序、时间戳变化或越界使整帧失效。公共层过滤完全重复 Record 后，无需在这里维护乱序片字典。
4. `T = max(2000 ms, 3 × actual_interval_ms)`。从首块起经过 T 仍未收齐则丢弃整帧；同 frame_id 的迟到块不能让它重新开始。新首块不能无限延长同帧期限。
5. 收齐 N 点才发布；更旧/已完成/已作废的 frame_id 忽略。收到新帧可恢复，无需请求重传或回读参数。
6. 距最后一帧完整接收超过 T，将图形标记为陈旧/暂停；UI 可以保留旧图，但不能标成当前测量，也不能把缺帧填成零。刚开启尚无完整帧时显示等待状态。

以上 T 是主机的展示与组装时限，不保证设备在 T 内交付；非常慢的链路可以导致全部帧被丢弃，设备订阅时须根据实测条件选择更低速率或拒绝接纳。资源预算必须覆盖 N 点快照，不能用“每块 <= L”掩盖整帧 RAM；N=4096 时一帧 int32 就是 16 KiB，资源较少的产品应发布更小的固定 N。

## 6. 完整交互示例

以下是诊断表示，在线传输仍是 Protobuf 二进制。示例设备发布 256 点频谱、量化 0.1 dBFS、范围 -120.0…0.0 dBFS；频率表长度恰为 256，由设备初始化提供，上位机不计算它。

```text
初始化：HELLO 选中 bit 2 → GET_INFO → LIST_SPECTRA
        → READ_SPECTRUM_FREQUENCIES 分页读完/复用同模型缓存

开启 Request，method=0x0062，id=23：
{spectrum_id:1, enabled:true, interval_ms:50}

成功 Response，method=0x0062，id=23：
{spectrum_id:1, enabled:true, actual_interval_ms:100,
 subscription_id:23, chunk_points:128}

Sample，method=0x8003，Record.id=105：
{spectrum_id:1, subscription_id:23, frame_id:1,
 captured_at_ms:123456, first_bin:0, levels:[前128点最终电平]}

Sample，method=0x8003，Record.id=106：
{spectrum_id:1, subscription_id:23, frame_id:1,
 captured_at_ms:123456, first_bin:128, levels:[后128点最终电平]}
→ 上位机收齐256点后，按固定频率表直接绘制；不回复Response。

关闭 Request，method=0x0062，id=24：
{spectrum_id:1, enabled:false, interval_ms:0}

成功 Response，method=0x0062，id=24：
{spectrum_id:1, enabled:false, actual_interval_ms:0,
 subscription_id:0, chunk_points:0}
```

256 点、每点按 2 bytes、20 帧/秒，仅数值约 10 KB/s，还需计入 Protobuf/Record/Segment/底层开销。该估算不是 BLE 吞吐承诺；应在控制操作和电平同时启用时测量可接受的实际帧率。

<!-- SPECTRUM_WIRE_BEGIN -->

以下统计由参考脚本从 ucp.proto 生成；完整 Payload/Record/CRC 见 wire_vectors.json。

| 示例 | Payload bytes | Record bytes | HID Reports | BLE M=20 分片 |
|---|---:|---:|---:|---:|
| spectrum_start_request | 6 | 30 | 1 | 3 |
| spectrum_start_response | 11 | 35 | 1 | 3 |
| spectrum_sample_first | 271 | 295 | 6 | 25 |
| spectrum_sample_last | 272 | 296 | 6 | 25 |
| spectrum_stop_response | 10 | 34 | 1 | 3 |

示例频率表为 256 个设备预置频率（20…19910 Hz），vectors 包含所有分页；仅作为演示数据，产品上位机从设备读取，不按该示例公式计算频率。

<!-- SPECTRUM_WIRE_END -->

## 7. 验收

- 初始化分页覆盖首点/末点、跨页单调性、最大频率值和短页；缓存改变 model_id 后失效。
- 1、128、129、256、4096 点，以及 int32 极值范围，在 L=512 下每块合法；不提高全局 repeated 上限。
- 丢首块/中块/末块、重复、乱序、超时、跨帧时间戳不一致，均不发布混合/残缺曲线；下一完整帧恢复。
- 订阅响应丢失重试不重新启用；关闭再开启后的旧 token、旧会话和旧帧不能污染新显示。
- 成功响应处理前到达采样、Sample 序号中穿插电平、毫秒时间戳回绕，处理结果正确。
- 慢接收端和频谱/电平并发时，内存有界，控制响应保持可恢复，关闭后不再生成新频谱块。
- 固件输出最终值；Flutter 工程无需 FFT、窗函数、频带合并、平均或 dBFS 归一化实现，即可准确显示频率和电平。

[reference_codec.py](reference_codec.py) 提供部分线格式/组帧故障验证与 vectors；实际 DSP 数值、三种物理链路吞吐和 Flutter 界面仍需真机验收。
