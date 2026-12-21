# 开盘啦 TLS / Protobuf 行情通道（w47）

来源：`开盘啦行情数据接口分析报告_分享版.pdf`（V1.0，2026-08-04，用户提供的另一份抓包分析）。
该报告刻意不含任何真实 Token、签名、设备标识、UserID 与本机路径，本文件保持同样口径。

**与 `api.md` 的关系**：`api.md` 记录的是 HTTP `index.php` 表单接口（w40/w44，来自
`E:/WYTrader/download/kplapi.py`）；本文件记录的是**另一套通道**——
行情页板块列表与打板页涨停列表走的 TLS 长连接 + Protobuf。两者不是同一批接口，
不要混用参数，也不要拿本文件的命令号去调 HTTP 入口。

## 1. 版本快照对照（重要）

| 项 | HTTP 抓包代码（`kplapi.py`） | 本报告 |
|---|---|---|
| 客户端版本 | `5.19.0.0` / `5.23.0.1` | `6.2.30.2` |
| API 协议 | `w40` / `w44` | `w47` |
| 观测时间 | 约 2025 年 | 2026-08-04 |
| 通道 | HTTP POST 表单 | TLS 1.3 + 自定义消息头 + Protobuf |
| 覆盖数据 | 板块排名/盘口、个股题材、龙虎榜 | 板块列表、涨停列表（实时行情） |

**2026-12-03 实测修正**：现有 7 个 HTTP 接口（w40/w44）**逐个调用 9/9 全部成功**，
返回 2026-12-03 当日快照。版本确实差一个大版本，但这**不是替代关系，而是并行分工**：

- 旧版 HTTP = 当日快照 + 可回溯历史（`GetNewOneStockInfo` 的 `Time` 参数实测有效、
  `OnTimeList` 给出全部历史上榜日）；2026-12-05 起还有第 4 个 HTTP 子域
  `apphis.kaipanla.com` 专门提供**板块历史全景**（`Date` 生效，无需 Token，见 `api.md` §1/§9）
  （全部 HTTP 子域主域已于同日 18:10 统一迁至 `kaipanla.com`，旧域可回退，见 `api.md` §0）
- 新版 w47 长连接 = 盘中实时推送（心跳、雷达订阅、`timestamp` 快照）

报告里"HTTP 主要承担其他模块数据"的说法与实测一致：HTTP 侧承载板块强度/盘口、
个股题材、龙虎榜、板块历史，而实时板块列表与涨停列表走长连接。
**不要凭推测把 `apiv` 改成 w47**，也不要以为**主行情域** `plate_info` 的 `Date` 能取历史（实测被忽略）；
取板块历史请用独立的 `plate_history` 接口。
完整实测记录见 `api.md` §9，字段核对见 `field-audit.md` §1/§1.1。

## 2. 数据链路

没有可直接 `requests.get()` 的固定 URL。完整流程五步：

```
1 节点发现   https://getsockip.kaipanla.com/getIPList   → 可用行情节点列表（旧域 longhuvip.com 可回退）
2 TLS 连接   动态 IP:8080，服务端证书 CN = socket.kaipan.com
3 会话认证   Cmd 610 / Kind 3
4 业务请求   Cmd 3007（板块列表） / Cmd 2103（涨停列表），Kind 4
5 解析响应   Protobuf
```

观测到的节点 `60.204.212.123:8080` 只是 2026-08-04 当时的连接结果，**动态轮换，禁止写死**。

**2026-12-08 用户抓包补正（重要）**：`getIPList` 的返回**取决于是否带认证参数**——
- **裸调（无参数）**：实测 `errcode=-1`、`ipList=null`、所有域名为空（旧实现 `node_ips()` 默认行为，
  故旧字段表记「ipList 当前返回 null」）。
- **带认证参数**：抓包原样 `Red=0&UserID&DeviceID&deviceId&VerSion=6.5.30.0&Token&PhoneOSNew=2&apiv=w50`
  （注意 `DeviceID` 与 `deviceId` 同值都带、`apiv=w50` 非默认 w44）→ `errcode=0`、
  `ipList` 6 节点（3 个 IP × 8080/17000 双端口）、`defIP=1.94.128.64:8080`，并返回**完整域名清单**：
  `hqList/pgi/resi/page/user/icon/res/log/lhb/his/article/px/upchina/hotfix/kh/userData/pcWeb`
  （hqList=`apphwshhq`、his=`apphis`、lhb=`applhb` 等与 HTTP 侧一致；hotfix 为 `http://apphotfix.kaipanla.com:11345`）。
  实测 12-08 晚复现一致。
- **实现**：`KPLClient.node_ips(authenticated=True)` / `kpl_fetch.py nodes --auth` 按抓包带参调用，
  返回增加 `errcode/default_ip/endpoints`；默认仍裸调保持旧行为。节点仍只用于 Node Resolver，
  拿到不等于能调 Cmd 3007/2103（缺 Protobuf/帧格式/签名，见 §9）。

## 3. 自定义消息头字段

| 字段 | 含义 |
|---|---|
| `Version` | 协议版本 |
| `Kind` | 消息类型 |
| `SeqId` | 请求序列 |
| `Cmd` | 业务命令号 |
| `Codec` | 编码方式 |
| `body` | Protobuf 业务体 |
| `RemainingLen` | 剩余长度 |
| `PropsLen` | 扩展属性长度 |

帧格式的具体字节序、长度字段宽度、SeqId 递增规则，报告未给出。

## 4. Cmd 610 会话认证（仅字段清单）

`Kind 3`，含字段：
`token`、`userID`、`deviceID`、`signature`、`apiVersion`、`platformID`、
`versionName`、`channelID`、`connType`。

报告**未提供签名算法**，也未提供可复用的完整客户端实现。
本 skill 不构造、不猜测、不伪造该认证消息；接入时只能使用调用者自己
合法获得的有效账号会话，且凭据只在内存中使用、不写日志。

## 5. Cmd 3007 — 行情 / 板块列表

`Kind 4`，对应 `Proto_PlateTypeQuotasListReq` / `Proto_PlateTypeQuotasListResp`。
页面切换与排序操作均触发此命令。

### 请求参数映射（已验证）

| 页面与排序 | plateType | quotaType | sortType | start | count |
|---|---|---|---|---|---|
| 精选 - 强度降序 | 7 | 1 | 1 | 0 | 80 |
| 精选 - 强度升序 | 7 | 1 | 0 | 0 | 80 |
| 精选 - 主力净额 | 7 | 5 | 1 | 0 | 80 |
| 行业 - 涨幅 | 4 | 2 | 1 | 0 | 80 |

分页：`start` 按 `count` 递增（0 / 80 / 160 …），以响应 `total` 或返回条数
小于 `count` 作为停止条件。需限速并处理节点切换。

### 响应已确认字段

| 组 | 字段 | 用途 |
|---|---|---|
| 分页与时间 | `timestamp`, `total` | 快照时间、记录总数 |
| 板块身份 | `plateID`, `indexes`, `indexNames` | 板块代码与名称 |
| 强弱指标 | `strength`, `rangeIncRate` | 强度、区间涨幅 |
| 资金指标 | `mainBuy`, `mainSell`, `netAmount300` | 主力买卖、300W 大单净额 |
| 机构指标 | `institutionIncrease` | 季度机构增仓 |
| 估值指标 | `yearPE`, `nextYearPE` | 本年/次年平均 PE |
| 明细列表 | `items`, `child` | 板块记录与子结构 |

> 与 HTTP 侧 `plate_info`（强度、成交额、主力净额、涨停数、封单）不是同一套字段。
> 需要"强度"时，先确认数据来自哪条通道，别把两套口径混进同一张表。

## 6. Cmd 2103 — 打板 / 涨停列表

`Kind 4`，对应 `Proto_DaBanStockListReq` / `Proto_DaBanStockListResp`。
选「涨停」标签并按涨停时间排序时返回实际股票列表。

### 已验证请求参数

```
pidType: 1      # 涨停股票池
orderType: 6    # 按涨停时间排序
sortType: 1     # 降序
index: 0  count: 25
stType: 1  zbType: 0  cybType: 0  kcbType: 0  otherFilters: 0
```

`stType` 与各市场类型字段保存页面筛选状态。

### 伴随命令（同页面，不是股票列表本身）

| Cmd | 用途 |
|---|---|
| 2100 | 头部统计 |
| 2101 | 分类数量 |
| 2102 | 市场雷达 |
| 4001 | 盘中实时雷达订阅 |

### 响应已确认字段

| 组 | 字段 |
|---|---|
| 股票身份 | `stockID`, `stockName` |
| 涨停状态 | `ztTime`, `latestZtTime`, `ztState`, `backZT` |
| 涨停原因 | `ztReason`, `ztReasonCount`, `plate` |
| 封单成交 | `ztTur`, `ztMaxTur`, `totalTur` |
| 资金流向 | `mainBuy`, `mainSell` |
| 分页结构 | `total`, `items` |

## 7. 推荐采集器结构（报告建议）

| 组件 | 职责 | 关键注意点 |
|---|---|---|
| Node Resolver | 调 `getIPList` 并缓存节点 | 失败退避重试，避免写死 IP |
| TLS Session | 建立 `socket.kaipan.com` 会话 | 校验证书、心跳、自动重连 |
| Auth Manager | 发 Cmd 610 | 凭据仅内存，严禁写日志 |
| Frame Codec | 编解码自定义消息头 | 维护 SeqId / Cmd / Kind / 长度 |
| Proto Codec | 序列化请求、解析响应 | 按协议版本管理字段变更 |
| Collector | 分页采集 3007 / 2103 | 限速、幂等、去重、断点续传 |
| Storage | 保存标准化快照 | 记录抓取时间、来源版本、字段单位 |

标准化结构建议：

```
plate_snapshot:
  observed_at, plate_id, plate_name, strength, main_net_amount,
  institution_increase, year_pe, next_year_pe
limit_up_snapshot:
  observed_at, stock_id, stock_name, limit_up_time, status, reason,
  plate, seal_amount, max_seal_amount, turnover
```

## 8. 工程风险

- 协议字段、命令号、签名算法、API 版本都可能随客户端升级变化（w44 → w47 已发生一次）。
- 行情节点动态，以节点发现结果为准；心跳超时后需重新 TLS 握手并重新认证。
- 盘中数据持续变化，落盘必须记录精确观测时间，避免不同时点数据混成同一快照。
- 金额、比例、时间字段需确认单位与缩放规则，不能按界面显示文本反推。

## 9. 本 skill 的实现状态与缺口

**已实现**：节点发现（`kpl_fetch.py nodes`，`getIPList`；默认裸调返回空，加 `--auth` 带认证参数才拿到真实
6 节点 + 域名清单，见 §2 的 2026-12-08 抓包补正。认证参数来自调用者自身会话，仅用于节点发现本身，
不用于伪造业务认证）。
**已登记、未实现**：Cmd 610 认证、帧编解码、Protobuf 序列化、Cmd 3007 / 2103 采集。

要真正接入，还缺这些证据（缺一不可，需用户合法获取后补充）：

1. `.proto` 定义或等价的字段编号/类型表（两个 Req + 两个 Resp + Cmd 610）
2. 自定义消息头的字节级格式（长度字段宽度、字节序、SeqId 规则、Codec 取值）
3. `signature` 的生成算法与所需密钥
4. 有效的账号会话（token / userID / deviceID）
5. 心跳包格式与超时/重连策略

**在这些齐备之前，不要声称能抓板块列表或涨停列表，也不要写半成品客户端去连行情节点试错。**
用户问到这两类数据时，应说明通道差异、当前实现边界，并给出补齐清单；
若只是要板块强度/涨停池数据，优先走 `a-stock-daily-review` 的官方行情口径。

**2026-12-05 更正（此前推断有误）**：App「行情 → 板块 → 历史」页**不走本长连接通道**，
也不走 `hq`/`l2`/`lhb` 三个主行情子域，而是第 4 个 HTTP 子域 `https://apphis.kaipanla.com/w1/api/index.php`：
（当时主行情还挂在 `longhuvip.com` 下；同日 18:10 已全量迁至 `kaipanla.com`，两个主域实测等价，见 `api.md` §0。）
`a=GetPlate_Info_QJ` + `c=ZhiShuRanking` 与当日接口相同，但 `Date` 参数在该域真正生效，无需 Token。
用户手动抓包后已实现为 `APIS.plate_history` / `kpl_fetch.py history`（见 `field-audit.md` §1.1、`api.md` §0/§9）。

此前 207 次探测只在 hq/l2/lhb 三个主行情子域试（当时主域为 `longhuvip.com`），误把「HTTP 侧找不到」推断成「w47 长连接 Cmd 3007 带日期变体」——**该推断作废**：
板块历史与 §5 Cmd 3007（实时板块列表）是两套东西，历史不需要 Protobuf/签名/会话，普通 HTTP POST 即可。
本文件 §9 的补齐清单仍只针对**实时板块列表 / 涨停列表**，与板块历史无关；不要再让用户为历史页提供抓包。

## 10. 合规边界

- 只使用调用者自己合法获得的有效账号会话，不绕过登录、订阅限制、签名校验或访问控制。
- 凭据只在内存中使用，不写日志、不写入 skill 文件、不回显完整值。
- 行情数据可能受服务协议、订阅权限与数据授权范围限制；对外发布、转售或高频调用前
  应获得数据提供方授权，并遵守平台条款与请求频率限制。
- 本报告适合内部技术评估与合法的数据集成设计。
