# 开盘啦（KPL）接口字典

来源：用户对「开盘啦」Android App 的抓包分析，原始代码 `E:/WYTrader/download/kplapi.py`，
批量逻辑 `kplmrg.py`，落盘样例 `E:/WYTrader/data/`。本文件是**接口事实记录**，
新增接口或 App 改版后应回来更新这里，并同步 `scripts/kpl_client.py` 的 `APIS`。

## 0. 先看这个：两套通道，不是同一批接口

开盘啦至少有两类数据通道，**参数、版本、认证方式完全不同**：

| | 本文件（HTTP） | `socket-protocol.md`（TLS 长连接） |
|---|---|---|
| 入口 | `https://apphw*.kaipanla.com/w1/api/index.php`（旧域 `longhuvip.com` 可回退） | 动态行情节点 `:8080`（`getIPList` 发现） |
| 协议 | POST 表单 → JSON | TLS 1.3 + 自定义消息头 + Protobuf |
| 版本 | `w40` / `w44`，客户端 5.19 / 5.23 | `w47`，客户端 6.2.30.2 |
| 数据 | 板块强度/盘口、个股题材、龙虎榜 | 行情页板块列表（Cmd 3007）、打板涨停列表（Cmd 2103） |
| 本 skill 状态 | **已实现** | **仅登记知识 + 节点发现，业务采集未实现** |

**2026-12-03 实测修正（推翻初版判断）**：9 个接口（7 个 HTTP + 节点发现 + 历史 Date 对照）
全部调用成功，返回 `2026-12-03` 当日快照。**w40/w44 没有被 w47 淘汰**，
两套是并行分工，不是替代关系：

- 旧版 HTTP = 当日快照 + 可回溯的历史清单/明细（`GetNewOneStockInfo` 的 `Time` 参数实测有效，
  `OnTimeList` 返回 2015~2024 全部上榜日）
- **板块历史 = 第 4 个子域**（`apphis.kaipanla.com`），`a`/`c` 与当日接口相同，`Date` 生效（见下）
- 新版 w47 长连接 = 盘中实时推送（心跳、雷达订阅、`timestamp` 快照）

实测原始响应在 `_cache/kpl_probe/probe_raw.json`，字段核对见 `field-audit.md`。
不要凭推测把 `apiv` 改成 w47；也不要以为**主行情域** `plate_info` 的 `Date` 能取历史（实测无效）。

**2026-12-05 18:10 · 主域全量迁移至 `kaipanla.com`**：用户抓包发现现网请求主域已基本全部变成
`kaipanla.com`，推测 `longhuvip.com` 将逐步废弃。按「**只替换主域**」逐接口实测
（`_cache/kpl_probe/probe_domain_migration.py`，同一份参数分别打新旧域名，子域前缀/路径/参数一概不变）：

| 检查 | 结果 |
|---|---|
| DNS | 4 组子域在新旧主域下均解析成功，且指向**同一批 IP**（如 `apphwhq` 两域同为 `113.45.224.204` 等；`apphis` 同为 `124.71.63.67`） |
| 8 个接口 | `plate_info` / `plate_pankou` / `parent_plate` / `son_plate` / `stock_plates` / `stock_lhb_dates` / `lhb_list` / `plate_history` **8/8 全部 `errcode=0`**，业务字段结构与业务值摘要（去时间戳后）**逐字节一致** |
| 节点发现 | `getsockip` 新旧主域返回完全相同的 272 字节响应 |
| 端到端 | `selftest` 新域与旧域回退各 **4/4**；`history --from..--to` 9 个交易日强度与迁移前完全一致（含 `9322/1566/-609/1906/14402/6021`） |

结论：**只换主域完全等价**。已把 `DEFAULT_HOSTS`、`NODE_DISCOVERY_URL`、用户
`~/.workbuddy/kpl_config.json` 全部改为 `kaipanla.com`。旧域是**保留回退、不是删除**：
`--legacy-domain` / `KPL_LEGACY_DOMAIN=1` / 配置 `legacy_domain: true` 可整体切回（`LEGACY_HOSTS`）。
`load_config()` 还会把老配置里残留的 `longhuvip.com` 自动归一化，避免「改了默认值却被配置覆盖而不生效」；
自定义代理域名不受影响（`verify_domain_migration.py` 6/6 通过）。

**2026-12-05 · 板块历史页已解决（用户手动抓包命中）**：用户指路「行情 → 板块 → 历史」页顶部时间选择器，
并导出那一刻的请求。根因：历史数据走**独立域名 `https://apphis.kaipanla.com/w1/api/index.php`**，
之前 4 轮 / 207 次探测全错在只在三个 `longhuvip.com` 域上试（见 `field-audit.md` §1.1 的误判复盘）。
（当时主行情还在旧主域；同日 18:10 已全量迁至 `kaipanla.com`，见上方迁移说明。）

```
POST https://apphis.kaipanla.com/w1/api/index.php
Date=2026-12-01&PlateID=801584&RStart=&REnd=&Token=...&UserID=...&DeviceID=...
&PhoneOSNew=2&VerSion=6.5.30.0&a=GetPlate_Info_QJ&apiv=w50&c=ZhiShuRanking
→ {"List":[206,-609,577900233714,...],"Date":"2026-12-01","Min":"0925","Max":"1500",
   "MinDay":"2017-10-12","Time":1796400373,"errcode":"0"}
```

要点（2026-12-05 两轮复核，`probe_history_solved.py` / `probe_history_verify.py`）：
- **`host` 是唯一关键变量**：同一组参数打 4 个域名，只有 `apphis` 返回请求的 `Date`，其余三个（hq/l2/lhb）
  一律回当日 12-04 或 `errcode=9999`。`a`/`c` 与 `plate_info` 完全相同，不是新 action、更不是 w47 长连接。
- **无需任何凭据**：`Token`/`UserID`/`DeviceID`/`VerSion`/`PhoneOSNew`/`UA`/`apiv` 去掉或乱写都返回 `errcode=0`；
  极简参数 `a`/`c`/`apiv`/`Date`/`PlateID` 即可通（`APIS.plate_history` 置 `auth=False`）。
- **`Date` 真正生效**：连续 6 个交易日强度 9322/1566/-609/1906/14402/6021 各不相同，非回显；
  格式宽松（`20261201`、`2026/12/01` 都归一化）；非交易日/未来/超范围返回 `errcode=1020` 或空 `List`。
- 可回溯范围：`MinDay` 标称 2017-10-12，实测 2024-03-28 起稳定有数据，更早多为空/1020，随板块而异。
- **`RStart`/`REnd` = 盘中时间区间 HHMM**（意外收获）：留空=全天 0925~1500；`1000~1030` 返回该半小时切片
  （强度、成交额与全天不同）；越界（如 `1500~1600`）返回全 `'--'`。
- `List` 与 `plate_info` 同为 8 元素一维数组，复用 `PLATE_INFO_COLS`（含已忽略的第 5 列）。
- 路径严格：必须 `https` + `/w1/api/index.php`；`/api/index.php`、`/w1/index.php` 404，http 403。

已封装为 `APIS.plate_history` / `KPLClient.plate_history_rows()` / `kpl_fetch.py history` 子命令，
支持单日、`--dates` 多日、`--from..--to` 区间（含 `--skip-weekend`）、`--rstart/--rend` 盘中切片、`--cn`。
详见 `field-audit.md` §1.1 与本文 §9。

## 0.1 全接口总表（32 个主用 + 63 个新增注册，2026-12-15 更新）

**先看这张表再翻下文**，一行就能定位「哪个接口、哪个域、能不能当天取、字段坐实没」，
省得每次重新研究。改动任何接口时**这张表要同步**（它是索引，细节在 §2~§17 与 `field-audit.md`）。

> **2026-12-15 接口大扩充**：用户分享两份 GitHub 文档（zensu357/KPL-post 66 接口、
> LowellLee/kpl 带 50 个返回示例），合并去重后新增 **63 个接口**已全部注册进 `APIS`，
> 均可用 `kpl_fetch.py call <键名> [--param K=V ...]` 调用。本表 1~32 是**主用接口**（有字段坐实），
> 新增 63 个见 **§17 新增接口清单**——其中打分卡相关的 5 个（历史打板列表/板块成分股/涨停复盘/
> 涨停原因/赚钱效应）已实测字段，其余为「注册可调用、字段待按需坐实」。
> 新增两个 host：`article`=apparticle（快讯/新闻/F10）、`hq0`=apphq（短线精灵/个股涨停原因）。

| # | 接口 `APIS` 键 | 用途 | host | `a` / `c` | 日期参数 | 能否当天拿 | Token | 字段状态 | 详见 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `plate_info` | 板块全景（强度/成交额/主力净额…） | hq | `GetPlate_Info_QJ` / `ZhiShuRanking` | `Date` **无效** | ✅ 实时 | N | ⚠️ 第 5 列已忽略 | §2 |
| 2 | `plate_history` | 板块历史强度（按日回溯） | **his** | 同上 | `Date` **必填生效** | 历史 | N | ✅ | §1.1 |
| 3 | `plate_pankou` | 板块 L2 盘口（买卖档） | l2 | `GetPanKou` / `ZhiShuL2Data` | 无 | ✅ 实时 | Y | ✅ | §3 |
| 4 | `parent_plate` | 父板块（层级） | hq | `GetParentPlateCode` / `ZhiShuL2Data` | 无 | 静态 | N | ✅ | §4 |
| 5 | `son_plate` | 子板块列表 | hq | `SonPlate_Info` / `ZhiShuRanking` | 无 | 静态 | N | ✅ | §4 |
| 6 | `stock_plates` | 个股所属题材 | hq | `GetFeaturedSection` / `StockL2Data` | 无 | 静态 | N | ⚠️ `flag` 已忽略 | §5 |
| 7 | `stock_lhb_dates` | 个股龙虎榜详情+席位 | lhb | `GetNewOneStockInfo` / `Stock` | `Time` 生效 | 历史 | Y | ✅ | §7 |
| 8 | `lhb_list` | 龙虎榜清单 | lhb | `GetStockList` / `LongHuBang` | 无 | 当日盘后 | Y | ⚠️ `Count` 已忽略 | §6 |
| 9 | `index_data` | 指数（四大指数涨跌） | his | `GetZsReal` / `StockL2History` | `Day` | 历史 | Y | ✅ | §10 |
| 10 | `market_capacity` | 市场量能/预测 | his | `MarketCapacity` / `HisHomeDingPan` | `Date` + `Type` | 历史 | Y | ✅ Type0 不含北交所 / Type4 含 | §10 |
| 11 | `market_sentiment` | 情绪序列（一次最多 1000 个交易日，含当日） | his | `ChangeStatistics` / `HisHomeDingPan` | 无（`Index`/`st` 分页，一次 1000 日） | ✅ **当日即有**（his 域例外） | Y | ✅ 含 tip 阈值 75/25 | §10 |
| 12 | `weight_perf` | 权重表现（涨/跌板块） | his | `WeightPerformance` / `HisHomeDingPan` | `Day` | 历史 | Y | ✅ | §10 |
| 13 | `zhangfu_detail` | 涨跌幅统计（含价量） | his | `HisZhangFuDetail` / `HisHomeDingPan` | `Day` | 历史 | Y | ✅ | §10 |
| 14 | `zt_expression` | 涨停表现 11 指标（新版 Is_New=1 回 13 指标，client 自动折叠为 11，原版存 `info_v2`） | his | `ZhangTingExpression` / `HisHomeDingPan` | `Day` | 历史 | Y | ✅ | §10 |
| 15 | `zt_tianti` | 涨停天梯（连板梯队+题材） | his | `GetZhangTingTianTi_W47` / `FuPanLa` | `Date` | 历史 | N | ⚠️ 第 9/10 列待对照 | §11 |
| 16 | `market_zdtj` | 涨跌统计（±11 档 20cm，含 SZJS/XDJS 涨跌家数） | his | `MarketZDTJ` / `HisHomeDingPan` | `Date`（非 Day） | ❌ 历史（当日 1020，2026-12-08 21:52 复测） | Y | ✅ | §10.2 |
| 17 | `daban_head` | 打板头/封板率对比 | his | `HisDaBanHeadInfo` / `HisHomeDingPan` | `Day` | 历史 | Y | ✅ t 含 ST / l 去 ST | §10.3 |
| 18 | `tab_summary` | 情绪标签一屏汇总 | his | `GetTabSummary` / **`HisMarketSentiment`** | **小写 `date`** | 历史 | Y | ✅ | §10.4 |
| 19 | `sharp_withdrawal` | 急跌/大面股（当日回撤） | his | `SharpWithdrawal` / `HisHomeDingPan` | `Day` | 历史 | Y | ✅ 第 3 列=当日回撤 | §10.1 |
| 20 | `sentiment_chart_today` | **活跃股走势**·指定日（=情绪值） | his | `GetSentimentChart` / **`HisMarketSentiment`** | **小写 `date`** + `mode=today` | 历史 | Y | ✅ 已坐实（页面名「活跃股走势」） | §10.5 |
| 21 | `sentiment_chart_five_days` | **活跃股走势**·近 5 日 | **l2** | `GetSentimentChart` / `MarketSentiment` | **无**（`mode=five_days`） | ✅ **当日实时** | Y | ✅ 同上（顶层极值=5日口径） | §10.6 |
| 22 | `sentiment_tip` | 情绪阈值文案（活跃/冰点） | **l2** | `GetSentimentTip` / `MarketSentiment` | 无 | ✅ 当日实时 | Y | ✅ 2% / -1% | §10.7 |
| 23 | `l2_date_show_hid` | 客户端配置开关（无行情） | l2 | `L2DateShowHid` / `Admin` | 无 | 配置 | Y | ❓ 全待确认 | §10.8 |
| 24 | `module_versatile` | **当日盯盘聚合**（竞价涨停委买/市场雷达/尾盘抢筹） | **l2** | `ModuleVersatile` / `HomeDingPan` | **无**（日期参数不生效、**只能当日**） | ✅ **当日实时** | Y | ✅ 块名全称已确认；仅第3列金额待确认 | §10.9 |
| 25 | `pmsl_pmld` | 盘面亮点（标签+个股+题材） | his | `GetPMSL_PMLD` / `FuPanLa` | `Date` | 历史 | N | ⚠️ `TagShuXing` 待对照 | §12 |
| 26 | `zs_trend` | 平均股价 880003 当日分时 | l2 | `GetZsTrend` / `StockL2Data` | 无（**仅当日**） | ✅ 实时 | N | ✅ | §13 |
| 27 | `zs_kline` | 指数/平均股价历史 K 线 | his | `GetZhiShuKLine` / `ZhiShuKLine` | `Type`/`st`（`--date` 定位） | 历史 | N | ✅ | §14 |
| 28 | `home_getinfo` | **首页/复盘总览**（打板核心+板块榜+复盘榜） | **l2** | `GetInfo` / `Index` | **无**（`View`=1..11 选模块） | ✅ **当日实时** | Y | ⚠️ 打板核心 + 量能六件套 + `PPJS` 均已交叉坐实；仅 `PLZList` 档位待确认 | §10.10 |
| 29 | `stock_tags` | 个股标签（「重点监控」等角标） | **lhb** | `InfoGR` / `Theme` | **无**（日期参数实测不生效） | ✅ **当日实时·不可回溯** | Y | ✅ `List{代码:[{ID,Name}]}` + `zdlist`；标签名原文直读 | §10.11 |
| 30 | `mood_breadth` | 情绪页-涨跌家数/涨跌停/量能（一次拿全） | **l2** | `MoodNumCount` / `MarketMood` | 无 | ✅ **当日实时** | N | ✅ 与 home 打板核心三源吻合；量能字段单位待核实 | §16 |
| 31 | `mood_limits` | 情绪页-涨跌停核对（第二数据源） | **l2** | `RiseFallAnalysis` / `HomeDingPan` | 无 | ✅ **当日实时** | N | ✅ 前2列=涨停/跌停坐实；第3~6列待确认 | §16 |
| 32 | `mood_dist` | **涨跌分布 21 档**（含涨跌停/涨跌家数/平盘） | **lhb** | `AppNews` / `UserInfo`（Type=70 收盘播报内嵌 `ZDTJ_info`） | 无（`Index` 翻页） | ✅ **当日收盘后十几分钟即得**；可回溯约 42 个交易日 | N | ✅ 与 `zhangfu_detail` 41 天逐日**逐字一致** | §16 |
| 33 | `weather_vane_his` | **风向标历史**（向上/向下各3只+题材） | his | `HisWeatherVane` / `HisHomeDingPan` | `Day` | 历史 | Y | ✅ home 当日 `CWeatherVaneList` 的历史接口、逐字同源；12-17 实测一致 | §10.12 |
| 34 | `ytfp_bkhx` | **板块涨停核心**（按题材分组的涨停梯队核心） | hq | `GetYTFP_BKHX` / `FuPanLa` | `Date` | ✅ 最近交易日快照 | N | ✅ 12-21 实测 | §18 |
| 35 | `ytfp_sctd` | **市场梯队**（按身位档分组的连板个股） | hq | `GetYTFP_SCTD` / `FuPanLa` | `Date` | ✅ 最近交易日快照 | N | ✅ 12-21 实测 | §18 |
| 36 | `etf_ranking` | **ETF 涨幅榜**（分页，当日+历史） | hq | `ETFStockRanking` / `NewStockRanking` | `Date` | ✅ 当日实时 | N | ⚠️ 前4列坐实、余列待定 | §18 |
| 37 | `limit_num` | **实时涨跌停家数**（去ST实际封板） | hq | `MarketStockZDNum` / `HomeDingPan` | 无（忽略日期） | ✅ 最近交易日快照 | N | ✅ 12-21 实测 | §18 |
| — | `nodes`（非 APIS） | 行情节点发现 | `getsockip` | `GET /getIPList` | 无 | 实时 | 裸调 N / `--auth` Y | ✅ 2026-12-08 补正 | §8 |

**三条最容易踩的坑（都实测过）**：
1. **`his` 域当日数据要等入库**：HisHomeDingPan/HisMarketSentiment 系列当天收盘后 1~3 小时才写入，
   当天查报 `errcode=1020` 是**正常**，不是接口坏了；历史日期正常。
   要「当天就要数」只能走 **l2 域**的 `module_versatile` / `sentiment_chart_five_days` / `sentiment_tip` / `zs_trend`
   / `mood_breadth` / `mood_limits`（后两个是情绪页涨跌家数/涨跌停，2026-12-14 新增，免 Token）。
2. **小写 `date` vs 大写 `Day`/`Date` 不能混**：`tab_summary`、`sentiment_chart_today` 只认小写 `date`；
   `market_zdtj` 认大写 `Date`；`daban_head`/`sharp_withdrawal`/`weight_perf` 等认 `Day`。传错一律 1020。
3. **同名 `GetSentimentChart` 分两套通道**：`mode=today` 在 his + `HisMarketSentiment`（历史回溯），
   `mode=five_days` 在 l2 + `MarketSentiment`（无日期、固定近 5 日、当日实时）。别当成同一接口的参数改写。

**命令行入口**（`scripts/kpl_fetch.py`）：`review [--extra]` / `sentiment` / `realtime` / `mood` / `tianti` / `pmld` /
`avgprice` / `kline` / `history` / `profit` 等，逐条见 `SKILL.md`「按意图选择动作」。

**无日期参数的当日实时接口要留档**：`mood_breadth`/`mood_limits` 与 `stock_tags` 一样服务端忽略日期、
只回当前值、不可回溯，`mood` 命令每次抓自动按交易日另存 `data/mood_archive/`，历史复盘读留档。

## 1. 协议

- 四个子域，主域统一 `kaipanla.com`（2026-12-05 迁移，旧主域 `longhuvip.com` 保留回退），
  均为 `POST` + `application/x-www-form-urlencoded; charset=UTF-8`：

| key | URL | 用途 |
|---|---|---|
| `hq` | `https://apphwhq.kaipanla.com/w1/api/index.php` | 主行情 / 板块排名 / 个股题材 |
| `lhb` | `https://applhb.kaipanla.com/w1/api/index.php` | 龙虎榜 / 个股上榜日期 |
| `l2` | `https://apphwshhq.kaipanla.com/w1/api/index.php` | 板块 L2 盘口 |
| `his` | `https://apphis.kaipanla.com/w1/api/index.php` | **板块历史**（独立子域，`Date` 生效、无需 Token，`plate_history`） |

  回退只需把主域换回 `longhuvip.com`：CLI `--legacy-domain`、环境变量 `KPL_LEGACY_DOMAIN=1`
  或配置 `legacy_domain: true`，四组子域在旧主域下同样存在（实测 `apphis.longhuvip.com` 也通）。

- 请求头（抓包原值，勿随意改，服务端可能校验 UA）：

```
Content-Type: application/x-www-form-urlencoded; charset=UTF-8
User-Agent: Dalvik/2.1.0 (Linux; U; Android 9; V1938CT Build/PQ3A.190605.10231804)
Connection: Keep-Alive
Accept-Encoding: gzip
```

- 路由靠表单字段 `a`（action）+ `c`（controller）+ `apiv`（版本）三元组决定，不是 URL path。
  **但历史入口的分水岭是 `host`**：同一 `a`/`c`（`GetPlate_Info_QJ`/`ZhiShuRanking`）打到 `his` 域才认 `Date`。
- 响应是 JSON 对象，业务数据在顶层字段里，没有统一 `code/data` 包装。

## 2. 公共参数

| 参数 | 说明 |
|---|---|
| `apiv` | 接口版本。老接口 `w40`，新接口 `w44` |
| `PhoneOSNew` | 老接口 `1`，新接口 `2` |
| `DeviceID` | 设备指纹，用户私有，`kpl_config.json` 管理 |
| `VerSion` | App 版本。老接口 `5.19.0.0`，新接口 `5.23.0.1` |
| `Token` / `UserID` | 登录态，**仅 `w44` 授权接口需要** |

> 版本混用会失败：`GetPanKou` 抓包里同时出现大写 `Apiv` 与小写 `apiv`，
> `kpl_client.py` 保留了这个重复参数，别"顺手清理掉"。

## 3. 接口清单

| CLI 名             | a                    | c               | apiv | host | 必填        | 可选             | 返回字段              |
| ----------------- | -------------------- | --------------- | ---- | ---- | --------- | -------------- | ----------------- |
| `plate_info`      | `GetPlate_Info_QJ`   | `ZhiShuRanking` | w40  | hq   | `PlateID` | `Date`         | `Date`, `List`    |
| `plate_pankou`    | `GetPanKou`          | `ZhiShuL2Data`  | w44  | l2   | `StockID` | —              | `pankou`          |
| `parent_plate`    | `GetParentPlateCode` | `ZhiShuL2Data`  | w40  | hq   | `StockID` | —              | `ParentPlateCode` |
| `son_plate`       | `SonPlate_Info`      | `ZhiShuRanking` | w40  | hq   | `PlateID` | —              | `List`            |
| `stock_plates`    | `GetFeaturedSection` | `StockL2Data`   | w40  | hq   | `StockID` | —              | `info`            |
| `stock_lhb_dates` | `GetNewOneStockInfo` | `Stock`         | w44  | lhb  | `StockID` | `Time`, `Type` | `OnTimeList`      |
| `lhb_list`        | `GetStockList`       | `LongHuBang`    | w44  | lhb  | —         | `index`, `st`  | `Time`, `list`    |

说明：

- `PlateID` / 盘口的 `StockID` 都传**板块 ID**（6 位，如 `801001` 芯片），不是股票代码。
- `stock_plates` / `stock_lhb_dates` 的 `StockID` 传**6 位股票代码**（不带 `.SH/.SZ` 后缀）。
- `lhb_list` 默认 `index=0, st=300`；翻页改 `index`。
- `GetNewOneStockInfo` 的 `Type=0`；`Time` 可指定日期（原代码里该行被注释掉）。

调用示例：

```bash
python scripts/kpl_fetch.py call plate_info --plate 801001 --date 2026-12-03
python scripts/kpl_fetch.py call plate_pankou --plate 801001
python scripts/kpl_fetch.py call stock_plates --stock 000001
python scripts/kpl_fetch.py call lhb_list
```

> 本节只列最初的 7 个行情/龙虎榜接口。**其余 20 个（复盘 his 系列、情绪 l2 系列、涨停天梯、盘面亮点、
> 平均股价、指数K线、当日盯盘）统一见 §0.1 全接口总表**，各接口细节在 §10~§14。

## 4. 字段字典（按位置解析的数组）

这些接口返回的是**位置数组**而非带键对象，列名来自 `kplmrg.py` 的 `columns=[...]`。
`kpl_client.py` 已封装好映射，新增接口时注意核对长度。

**2026-12-03 逐接口实测核对完成**：完整中文名、实测值、单位、置信度与待确认项
见 `field-audit.md`；代码里的 `FIELD_TABLE` / `CN_BY_API` 是同一份对照，
用 `kpl_fetch.py fields` 打印、`--cn` 输出中文表头。

### 4.1 `plate_info.List`（8 列）

| 序 | 列名 | 说明 / 单位 |
|---|---|---|
| 0 | 排名 | 板块强度排名，`--` 表示未进榜 |
| 1 | 强度 | 整数，开盘啦板块强度值 |
| 2 | 成交额 | **元**（如 `747261091114` ≈ 7472 亿） |
| 3 | 主力净额 | **元**，可为负 |
| 4 | `未知` ⏸ 已忽略 | 第 5 列在 App 页面找不到对应显示值。2026-12-03 曾按涨跌家数推断为「涨跌幅(%)」（801001=`1.09`/664涨457跌、801004=`1.11`），2026-12-05 用户确认页面无对应值后**撤回推断**，恢复老 CSV 原列名「未知」。列位置与数据照常保留，不赋予含义、不参与解读 |
| 5 | 涨停数 | 家 |
| 6 | 涨停封单 | **元** |
| 7 | 大单封单 | **元** |

`plate_info.Date` 是该数据对应交易日，用来命名当日 CSV（如 `20250919.csv`）。

顶层还有 `Time`（Unix 秒快照时间戳）、`Min`/`Max`（`0925`/`1500`，当日累计区间）、
`ttag`（服务端耗时）、`errcode`（`"0"` 成功）。这些旧代码完全没用，现已写入 CSV 并校验 errcode。

> **注意 `List` 是一维 8 元素数组**，整个数组就是一行指标
> （对应原代码 `pd.DataFrame([result], columns=...)`）；只有 `son_plate` / `stock_plates` 才是二维多行。
> 三个板块交叉验证恒等式全部成立：`List[2]==pankou[0]`、`List[3]≈pankou[5]`、
> `List[1]≈pankou[11]`、`pankou[3]+pankou[4]==pankou[5]`。

### 4.2 `plate_pankou.pankou`（12 列）

`成交, 换手, 市盈, 主买, 主卖, 净额, 上涨, 下跌, 平盘, 流通值, 总市值, ~~强度2~~ → 强度`

第 12 列原名「强度2」是占位，实测 `8746.179` 与 `plate_info.List[1]=8746` 一致，已改名 `强度`。
中文全名对照见 `field-audit.md` §3（含单位）。
顶层另有 `time`、`code`、`ttag`、`errcode`。

> 旧代码用 `pd.DataFrame([pankou], columns=[...12...])`，长度不一致会直接抛错。
> 新客户端用 `_zip_cols` 补 `None`，不会中断批量任务。

### 4.3 `stock_plates.info`（7 列）

`板块, 题材, 强度, top_code, top_name, power, flag`

一只股票可属于多个题材，一行一个；输出时补 `ts_code`（带 `.SH/.SZ/.BJ` 后缀）。
实测 `power` = 龙头股涨跌幅(%)（东华软件 `9.99`、正丹股份 `20.04`），
第 3 列「强度」是按此降序排列的题材强度/关联权重（不是涨幅）。`flag` **并非恒为 0**：
2026-12-05 补取 15 只个股 / 355 条题材，flag=1 共 45 条（平均每票 3 条，范围 1~10）、flag=0 共 310 条。
flag=1 集中在个股主营/产业链核心题材（银行、白酒、动力电池、AI 系列等），flag=0 多为地域 / 财报 / 风格类附加标签；
与列表位置、第 3 列数值都无关，同一只票连调两次完全一致。
用户初步怀疑是「最契合的概念」，方向接近但不是唯一一条。
**2026-12-05 用户判定此项用处不大，已忽略、不再追查；样本留档、不固化中文名。状态与第 5 列、`Count` 统一为「⏸ 已忽略」**。中文名「标志位(已忽略)」。
详见 `field-audit.md` §5.1 与 `C:/Users/29442/WorkBuddy/Claw/开盘啦-字段对照样本-20261204.xlsx` 的 05a/05b/05c 页签。

### 4.4 `lhb_list.list`

元素为**字典**，共 11 个字段（实测 2026-12-03 共 76 条）：
`ID` 股票代码、`Name` 简称、`IncreaseAmount` 涨跌幅(带%)、
`D3` **3 个交易日内涨幅偏离值达标（龙虎榜上榜类型）**（用户 2026-12-05 确认；实测取值 `0/1/3`，76 条里 1 有 27 条、0 有 48 条、3 有 1 条）、
`BuyIn` 龙虎榜买入额(元)、`JoinNum` **本次上榜关联营业部数**（用户 2026-12-05 确认）、`Turnover` 成交额(元)、
`CircPrice` 流通市值(元)、`Amplitude` 振幅(%)、`TurnoverRatio` 换手率(%)、
`Capitalization` 总市值(元)。中文名见 `field-audit.md` §6。
落盘前用 `add_exchange_suffix` 转成 `000001.SZ` 形式。

`JoinNum` 的硬证据：详情接口 `ToBusinessCount` 是「各榜单关联营业部数」，可能是 `2`、`6` 这样的单值，
也可能是 `3+3`、`4+5` 这种分项相加的写法；把分项加总后恰好等于 `JoinNum`
（东方海洋 3+3=6、三未信安 4+5=9、常山北明 2=2、华胜天成 6=6，4/4 通过）。
故 `ToBusinessCount` 不是「上榜原因数」，旧译法已废弃。
`D3=1` 的常山北明，详情 `UpReason` 正是「三个交易日内涨幅偏离值达 22.35%」，与用户判断一致。

顶层 `Time` 数据日期、`Total`=76 总数。`Count` 是「代码→当日固定计数」（12/4 连调两次不变，非分页计数）；
2026-12-05 用户确认 App 页面无对应显示值、疑似后台使用，**决定忽略**：中文名记为「后台计数字段(已忽略)」；状态与第 5 列、`flag` 统一为「⏸ 已忽略」，
不固化含义、不参与解读，数据照常返回。
**`index` / `st` 实测完全无效**：`0/5`、`5/5`、`0/300` 都返回同样 76 条。

### 4.5 `stock_lhb_dates.OnTimeList`

日期字符串数组（平安银行实测 2015~2024 共 8 个），写入 `trade_data` 单列 CSV。

**但 `GetNewOneStockInfo` 返回的是个股龙虎榜完整详情，共 22 个顶层字段**，
原代码只取 `OnTimeList` 丢了其余信息。现用 `kpl_fetch.py detail` 保留全部：
`Name`、`Time`、`CurPrice`、`QuoteChange`、`TurnoverRatio`、`Circulation`、`BuyIn`、
`List`（每组含 `BuyList`/`SellList`/`UpReason`/`BuyTotal`/`SellTotal`）、席位明细
（`ID`/`Name`/`Buy`/`Sell`/`PX`/`LogID`/`YouZiIcon` 等）。中文名见 `field-audit.md` §7。

`Circulation` 单位是**亿元**（用户 2026-12-05 确认，App 页面显示「流通市值」），中文名「流通市值(亿元)」；
与清单 `lhb_list.list.CircPrice`（元）是同一指标的两种单位，
旁证：常山北明 384.78 ↔ 384.78 亿、华胜天成 301.54 ↔ 301.54 亿。

`Time` 参数**实测可回溯历史**：传 `2022-11-29` → 买入额变 `704520050.88`；
传 `2015-07-07` → 明细变 2 组、`KlineDay` 变 `2022-11-25~29`。

### 4.6 板块清单 `kpl_list.csv`

3 列：`板块`（ID）、`题材`（名称）、`上级板块`（可空）。
样例：

```
801001,芯片,
801002,代糖概念,801220
801003,5G,801660
```

编码 **GBK**（老数据，实测 927 行）。`--encoding` **只控制输出 CSV**；
读清单由 `_read_plate_list()` 自动探测 utf-8-sig / gbk / gb18030，无需手工指定
（初版曾误用 `--encoding` 读清单，导致 927 行全被静默跳过）。

### 4.7 交易所后缀规则

`6` → `.SH`；`0/3/1` → `.SZ`；`8/4/9` → `.BJ`；其余原样返回。

## 5. 旧代码里的坑（已在 skill 中修正）

| # | 问题 | 影响 | 本 skill 的处理 |
|---|---|---|---|
| 1 | `self.PhoneOSNew = 1,` / `self.VerSion = "5.19.0.0",` 尾逗号 → 变成 tuple | 依赖 requests 的隐式序列化，脆弱 | 显式字符串 |
| 2 | `get_plate_info_qj` 里 `Date` 硬编码 `2025-04-28` | 实测该参数**服务端完全忽略**：6 种格式全部返回当天相同数据；它根本不能取历史 | 保留参数仅为兼容，文档标注无效；历史改用 `GetNewOneStockInfo` 的 `Time` |
| 3 | `download_daily()` 中 `if os.path.exists(file_path): break` | 文件一存在就中断**整个**板块循环 | 改为执行前判断一次，已存在则整体跳过，`--force` 才覆盖 |
| 4 | `file_path` 在循环内由 `date_data` 拼出 | 首个板块失败时变量未定义 | 用首个成功响应的 Date，兜底当天日期 |
| 5 | `new_row2` 列数与 `pankou` 长度强绑定 | 接口加字段就崩 | `_zip_cols` 容错，盘口失败不阻断全景数据 |
| 6 | `kplapi.py` 顶部 `import pandas` 但全文件未用 | 无 pandas 环境直接 ImportError | 客户端零第三方依赖（标准库 urllib + gzip） |
| 7 | Token / UserID / DeviceID 硬编码在源码里 | 换设备或 Token 过期要改代码，且易泄露 | 外置 `kpl_config.json` + 环境变量 |
| 8 | 全市场 5000+ 股票逐个请求、`sleep(1)` | 串行很慢，且无重试 | 可调 `--sleep`、失败重试、单点失败不中断 |
| 9 | `get_GetNewOneStockInfo` 的 `Time` 被注释 | 无法查指定日期 | 暴露为 `--param Time=YYYY-MM-DD` |
| 10 | 第 17 行有注释掉的旧 `DeviceID`，第 18 行才是生效值 | 正则直接搜会抓到过期设备指纹，请求全挂 | `config_from_legacy` 先剔除整行注释，再取最后一次赋值 |
| 11 | `plate_info.List` 是一维数组，误按二维多行解析 | `daily` 每行拿到的是标量，整批静默失败 | 一维时整组包成一行（`pd.DataFrame([result], ...)` 的原意） |
| 12 | 用 `--encoding utf-8-sig` 去读 GBK 的 `kpl_list.csv` | 列名变乱码，927 个板块全被跳过 | 读清单自动探测编码，`--encoding` 只管输出 |
| 13 | 不检查 `errcode` | 失败响应被当成空数据，批量任务静默出错 | `_post` 校验 `errcode`，非 0 直接抛错 |
| 14 | 只取 `OnTimeList`，丢掉 22 个顶层字段与买卖席位明细 | 龙虎榜详情信息大幅浪费 | 新增 `lhb_detail()` 与 `detail` 子命令 |
| 15 | `lhb_list` 的 `index`/`st` 当作分页 | 以为能翻页，实测三种组合都返回同样 76 条 | 文档标注无效，一次取全量，`Total` 才是总数 |

## 6. 失效排查与重新抓包

出现「响应为空 / JSON 解析失败 / 字段全空」时，按顺序排查：

1. `python scripts/kpl_fetch.py selftest` 看哪类接口先挂。
2. **先跑 `selftest`**：2026-12-03 实测 w40/w44 的 9 个调用全部正常、返回当日数据，
   所以**版本差不是当前故障原因**（w47 是并行的实时通道，见 `field-audit.md` §1）。
   若真的全挂，再依次查：网络/DNS、`DeviceID` 风控、`a`/`c` 批量改名。
   不要凭推测把 `apiv` 改成 w47。
3. 只有 `w44`（需 Token）挂 → **Token 过期**，重新登录 App 抓包取 `Token` / `UserID`。
4. 全部挂 → 版本迁移、`DeviceID` 被风控、或 `a`/`c` 批量改名；对照新抓包更新 `APIS` 与本文件。
5. 只有个别接口挂 → `a`/`c` 改名或参数增减，单独修该条。

重新抓包要点：Android 端抓 `apphw*.kaipanla.com` / `applhb.kaipanla.com`（旧域 `longhuvip.com` 仍可用）的
`POST /w1/api/index.php`，导出请求体表单字段；重点记录 `a`、`c`、`apiv`、
`PhoneOSNew`、`VerSion`、`DeviceID`、`Token`、`UserID`。
抓到新凭据后：`python scripts/kpl_fetch.py init --legacy <新抓包文件>` 覆盖配置。
**板块历史无需凭据**：`plate_history` 走独立域名 `apphis.kaipanla.com`，`auth=False`，不必 init 也能直接调；
直接 `python scripts/kpl_fetch.py history --plate 801584 --date 2026-12-01 --out out.csv`。
（历史入口已于 2026-12-05 由用户抓包命中并固化，见 §0 / §9；不必再抓历史页。）

## 9. 实测记录

| 时间 | 内容 | 结果 |
|---|---|---|
| 2026-12-03 21:10 | 9 个接口逐个调用（`probe.py`） | **9/9 通过**，全部返回 2026-12-03 当日数据 |
| 2026-12-03 21:11 | `Date` 6 种格式对照（`probe_date.py`） | 全部被忽略，返回同一份当日快照 |
| 2026-12-03 21:13 | 历史回溯／分页／上级板块／字段恒等式（`probe_fields.py`） | `Time` 有效、`index`/`st` 无效、上级板块与清单一致、3 个板块恒等式全部成立 |
| 2026-12-03 21:16 | 端到端中文表头输出 | `fields` / `detail --cn` / `daily --cn` 全部跑通 |
| 2026-12-05 11:00 | 字段口径收口（用户逐项确认） | ① 第5列 / ② `flag` / ④ `Count` 统一为「已忽略」；③ `D3`/`JoinNum`、⑤ `Circulation`(亿元) 确认固化 |
| 2026-12-05 12:20 | 板块历史入口 4 轮 / 207 次探测（`probe_history*.py`） | `GetPlate_Info_QJ` 全变体只返回当日；历史 action 名 / controller 全 `errcode=1020`；l2 差异为 57 元精度差；URL 变体 404 → **误判「疑走 w47、需抓包」**，根因是只在当时主域名下的 hq/l2/lhb 三个子域试 |
| 2026-12-05 17:45 | **用户手动抓包命中**（历史页选 2026-12-01） | 独立域名 `apphis.kaipanla.com/w1/api/index.php`，`a`/`c` 同 `plate_info` + `Date=2026-12-01` → 真返回该日数据 |
| 2026-12-05 17:50 | 复核 2 轮（`probe_history_solved.py` 46 例 / `probe_history_verify.py`） | 4 域对照锁定 host 为唯一变量；极简参数无需 Token 即通；连续 6 交易日强度互异（非回显）；`RStart/REnd` 为盘中 HHMM 区间；`MinDay` 新字段 |
| 2026-12-05 17:55 | 接口固化并端到端跑通 | 新增 `APIS.plate_history` / `plate_history_rows()` / `kpl_fetch.py history`；`call`/`history --cn`/单日/区间 6 天/盘中 1000~1030 全部通过 |
| 2026-12-05 18:10 | **主域迁移探测**（`probe_domain_migration.py`） | 严格只替换主域，8/8 接口新旧域 `errcode=0` 且业务值摘要逐字节一致；DNS 同批 IP；`getIPList` 响应相同 |
| 2026-12-05 18:12 | 迁移落地 + 双向自检（`verify_domain_migration.py` 6/6） | `DEFAULT_HOSTS`/`NODE_DISCOVERY_URL`/用户配置全量改 `kaipanla.com`；新域与 `--legacy-domain` 回退各 4/4；`history` 9 日区间强度与迁移前完全一致 |

原始响应留档：`_cache/kpl_probe/probe_raw.json`（12-03 基线）、`probe_history_20261205*.json`（207 次盲猜）、
`probe_history_solved_20261205.json` / `probe_history_verify_20261205.json`（抓包命中后的复核）、
`probe_domain_migration_20261205.json`（主域迁移 8 接口新旧域对照）/ `verify_domain_migration_20261205.json`（配置归一化与回退开关）；
字段核对底稿：`field-audit.md`。
`nodes` 返回 `errcode=-1`、`ipList=null`（接口存活但当前未下发节点），不影响 HTTP 侧。

## 7. 与 WYTrader 现有数据对接

| 目录 | 内容 | 本 skill 对应命令 |
|---|---|---|
| `data/list/kpl_list.csv` | 板块清单 | `--list` 输入 |
| `data/kpl/YYYYMMDD.csv` | 每日板块强度/盘口 | `daily --out E:/WYTrader/data/kpl` |
| `data/list/kpl_stock_plate.csv` | 个股↔题材映射 | `plates --out ...` |
| `data/longhuban/YYYYMMDD.csv` | 龙虎榜清单 | `lhb --out ...` |
| `data/longhuban/<code>.csv` | 个股上榜日期 | `lhb --with-dates` |

注意：老 CSV 是 GBK，用 `--encoding gbk` 才能与既有文件互通；
新文件建议统一 `--encoding utf-8-sig`，读的时候再按编码兼容。

## 8. 节点发现（socket 侧唯一已实现的前置接口）

`https://getsockip.kaipanla.com/getIPList` → 可用行情节点列表（旧域 `getsockip.longhuvip.com` 可回退）。公开、不需要 Token，
是本 skill 唯一实现的 TLS 通道相关能力，命令：`python scripts/kpl_fetch.py nodes`。

报告未给出返回格式，脚本按「JSON 数组 / JSON 对象递归 / 正则扫 `IP:PORT`」
三种方式宽容解析，解析不出就原样返回原文，不猜测、不写死
`60.204.212.123:8080`（该地址只是 2026-08-04 的观测值，会轮换）。

拿到节点 ≠ 能调 Cmd 3007 / 2103：还缺 Protobuf 定义、帧格式、签名算法与合法会话，
见 `socket-protocol.md` §9。

## 10. HisHomeDingPan 系列：6 个复盘盯盘接口 + 急跌/大面股（2026-12-05 整合，12-08 追加）

来源：`D:/QClaw/stock/fetch_*.py`（6 个脚本，原项目用 pandas/openpyxl 落 Excel）。
本 skill 把它们收敛成 6 个 `APIS` 条目 + `review` 子命令（CSV、零第三方依赖、凭据外置）。
2026-12-08 用户抓包追加第 7 个 `sharp_withdrawal`（急跌/大面股），见本节末。

| 原脚本 | api 名 | `a` / `c` | 参数 | 返回业务键 | 结果 |
|---|---|---|---|---|---|
| `fetch_index_data.py` | `index_data` | `GetZsReal` / `StockL2History` | `Day` | `StockList`（4 大指数） | ✅ |
| `fetch_market_capacity.py` | `market_capacity` | `MarketCapacity` / `HisHomeDingPan` | `Date`, `Type=0` | `info`（汇总 + 241 点分时） | ✅ |
| `fetch_market_sentiment.py` | `market_sentiment` | `ChangeStatistics` / `HisHomeDingPan` | `Index=0`, `st` | `info`（多日序列）+ `tip` | ✅ |
| `fetch_weight_performance.py` | `weight_perf` | `WeightPerformance` / `HisHomeDingPan` | `Day` | `info{SZ, XD}` | ✅ |
| `fetch_zhangfu_detail.py` | `zhangfu_detail` | `HisZhangFuDetail` / `HisHomeDingPan` | `Day` | `info`（涨跌停/量能/分布） | ✅ |
| `fetch_zt_expression.py` | `zt_expression` | `ZhangTingExpression` / `HisHomeDingPan` | `Day` | `info`（11 指标 + 描述） | ✅ |
| 2026-12-08 用户抓包 | `sharp_withdrawal` | `SharpWithdrawal` / `HisHomeDingPan` | `Day`, `Is_New=1` | `info`（前10行×7列）+ `num`（总数） | ✅ |

- **统一走 `his` 子域** `apphis.kaipanla.com`（与 `plate_history` 同一域）、w44 + 登录态，
  凭据取 `~/.workbuddy/kpl_config.json`，不再硬编码在脚本里。原脚本混用 GET/POST 与 iOS UA
  （`lhb/5.23.1 ... Alamofire/4.9.1`），实测**统一 POST + 本 skill 的 Android UA 全部可用（6/6）**。
- **`Day`/`Date` 实测真回溯**：12-03 vs 12-04 五接口响应摘要互异（`market_sentiment` 一次返回多日，天然是历史）。
  上证指数 `3664.02 → 3618.69`、量能描述「缩量1900亿 → 增量3949亿」、涨停 `92 → 39`，均非回显。
  留档：`_cache/kpl_probe/probe_his_home_20261205.json`、`verify_his_home_dates_20261205.json`。
- 字段口径见 `field-audit.md` §11。`df_num` 原脚本一处写「大幅回撤」、一处写「跌停家数」，
  实测 12-04 为 `49`，与 `DT=63`/`SJDT=58` 都不等；暂按「大幅回撤」落盘并标 ⚠️，等 App 页面对照。
- `market_capacity.info.trends` 是 241 点 × 9 元素数组（含时分、累计量能、格式化描述），
  逐列含义未确认，标 ❓ 原样保留；`KPLClient.capacity_trends()` 可取，`review` 默认只落汇总。
- **`Type` 口径差异（2026-12-08 用户抓包确认，已存）**：app 页面用 `Type=4`，skill 原用 `Type=0`。
  - `Type=0`（默认/历史口径）：**不含北交所**，与四大指数成交额 `zs_kline.bal` 精确对齐（12-04=20232亿、12-07=15743亿）。
  - `Type=4`（app 口径）：**含北交所全市场**（12-04=20403亿、12-07=15852亿，与 app 抓包一致）。
  - 两者绝对数差 100~170 亿（北交所部分），但量能变化率几乎相同（12-07 缩量 -22.19% vs -22.3%），**量能档位判定（放量/缩量）不受影响**。
  - 默认值保持 `Type=0` 不动（避免破坏已验证的指数对齐）；需 app 口径时 `capacity_row(date, type_="4")` / `capacity_trends(date, type_="4")` 显式传。

### 10.1 `sharp_withdrawal`（急跌/大面股，2026-12-08 抓包）

抓包原文：`GET apphis.kaipanla.com/w1/api/index.php?Day=2026-12-07&Is_New=1&PhoneOSNew=2&Token=...&UserID=...&VerSion=6.5.30.0&a=SharpWithdrawal&apiv=w50&c=HisHomeDingPan`。
实测 POST 业务值等价；**必须用 w50 + VerSion=6.5.30.0 + Is_New=1**（抓包原样，勿套用旧 w44/5.23）。
`Day` 真回溯（12-07 num=13、12-04 num=49，info 互异）。取行：`KPLClient.sharp_withdrawal_rows(date) -> (rows, num)`。

返回：`errcode=0` 时 `info` 为前 10 条、`num` 为急跌股总数、`date` 为数据日期。每行 7 列：
`[0]股票代码` ✅、`[1]股票名称` ✅、`[2]当日涨跌幅%` ✅（本地日线核对：联合化学 12-07 收48.59/前收60.21 = -19.3%，精确一致）、
`[3]当日回撤%` ✅（用户 2026-12-08 确认 = 收盘相对当日最高的回落：(收盘−最高)/最高×100；联合化学 12-07 收48.59/最高57.81 = -15.9488%，精确吻合）、
`[4]当日收盘价` ✅（与本地日线一致）、`[5]标志位` ❓（恒 0）、`[6]题材串` ✅（顿号分隔）。

⚠️ 当日（如 12-08 盘后）his 尚未入库报 `errcode=1020`，属 HisHomeDingPan 系列通病，非参数问题；
历史日期正常。可用它替代赚钱效应里「大面率」的「实际跌停÷涨停」代理，直接给昨日涨停today大跌个股。

### 10.2 `market_zdtj`（涨跌统计，2026-12-08 抓包）

抓包原文：`POST apphis.kaipanla.com/w1/api/index.php`（form-urlencoded），
body `Date=2026-12-07&Is_New=1&PhoneOSNew=2&Token=...&UserID=...&VerSion=6.5.30.0&a=MarketZDTJ&apiv=w50&c=HisHomeDingPan`。
**注意是 `Date` 参数（非 Day）、w50/6.5.30.0/Is_New=1**，`Date` 真回溯（12-07 ZT=53/SZJS=1556/XDJS=3887、
12-04 ZT=39/SZJS=460/XDJS=5096，与抓包一致）。取行：`KPLClient.market_zdtj_rows(date) -> (汇总dict, 分档rows)`。

**与已收录 `zhangfu_detail`(HisZhangFuDetail) 是两个不同接口，勿混用**：
- 本接口 `info` 31 键 = `-11..11` 各档家数（字符串）+ `ZT/STZT/SJZT/DT/STDT/SJDT/SZJS/XDJS`，**多 ±11 档**（20cm 涨跌停个股）；
- 本接口**无**量能/情绪字段（`qscln`/`szln`/`sign`/`ZSZDFB` 等）；
- 共同档位数值也不同（12-07 的 `-10` 档：本接口 29、`zhangfu_detail` 73），口径/快照时点差异，各自独立。

字段含义与 `zhangfu_detail` 通用部分一致（见 `field-audit.md` §11.5）：`ZT`涨停/`SJZT`实际涨停/`STZT`ST涨停、
`DT`跌停/`SJDT`实际跌停/`STDT`ST跌停、`SZJS`上涨家数/`XDJS`下跌家数；数字键为各涨跌幅区间家数。
**取用规则（2026-12-08 用户定）**：`ZT`/`DT` 含 ST，`SJZT`/`SJDT` 去 ST；**全体系一律取去 ST**（= App 显示口径），
`profit` 输出「涨停家数(去ST)/跌停家数(去ST)」即 `SJZT/SJDT`。
顶层 `date`=数据日期、`time`=快照时间戳 ✅。当日 his 未入库报 1020（HisHomeDingPan 系列通病），历史正常。

### 10.3 `daban_head`（打板头信息/封板率对比，2026-12-08 抓包）

抓包原文：`POST apphis.kaipanla.com/w1/api/index.php`（form-urlencoded），
body `Day=2026-12-07&DeviceID=...&PhoneOSNew=2&Token=...&UserID=...&VerSion=6.5.30.0&a=HisDaBanHeadInfo&apiv=w50&c=HisHomeDingPan`。
**`Day` 参数、w50/6.5.30.0、无 Is_New**，需 Token；`Day` 真回溯（12-07 与 12-04 nums 互异）。
取行：`KPLClient.daban_head_row(date) -> dict`（一行 7 字段）。

`nums` 六指标（口径 2026-12-08 用户确认 + 本地 MasterZDTJ 验证坐实）。**⚠️ t 含ST / l 去ST，两者口径不对称**（接口本身如此，跨 t-l 比较需注意）：
- `tZhangTing` 当日涨停家数（**含ST**）✅（12-07=53，与 MarketZDTJ 的 ZT=53 一致；同日去ST的 SJZT=51，本接口取含ST口径）
- `tFengBan` **当日封板率(%)** ✅（12-07=68.9189；=1−炸板率，与 `zt_expression.info[7]` 交叉验证：12-04 封板率57.8125% ↔ 炸板率42.1875% 精确互补）
- `tDieTing` 当日跌停家数（**含ST**）✅（12-07=46，与 MarketZDTJ 的 DT=46 一致；同日去ST的 SJDT=42）
- `lZhangTing` **上一交易日实际涨停（去ST）** ✅（12-07 查=37 = 12-04 的 SJZT=37；12-04 查=88 = 12-03 的 SJZT=88，两日坐实）
- `lDieTing` **上一交易日实际跌停（去ST）** ✅（12-07 查=58 = 12-04 的 SJDT=58；12-04 查=15 = 12-03 的 SJDT=15，两日坐实）
- `lFengBan` 上一交易日封板率 ✅（12-07 查=57.8125 = 12-04 的 tFengBan=57.8125）

**价值**：这是赚钱效应打分卡「封板率」项的**独立当日替代源**（若 his 当日入库）——此前封板率只能靠 `zt_expression.info[7]`（炸板率互补），现在多一路交叉验证。
当日 his 未入库报 1020（HisHomeDingPan 系列通病），历史日期正常。字段底稿见 `field-audit.md` §11.9。

### 10.4 `tab_summary`（市场情绪标签汇总，2026-12-08 抓包）

抓包原文：`GET apphis.kaipanla.com/w1/api/index.php?...&a=GetTabSummary&apiv=w50&c=HisMarketSentiment&date=2026-12-07`。
**⚠️ 两个独特点**：① controller 是全新的 `HisMarketSentiment`（非 `HisHomeDingPan`）；
② 日期参数是**小写 `date`**——实测小写可用，大写 `Date`/`Day` 一律 `errcode=1020`，勿改。
his 子域 + w50/6.5.30.0 + 需 Token，`date` 真回溯（12-03/04/07 互异）。取行：`KPLClient.tab_summary_row(date) -> dict`。

返回三段（展平成一行 8 字段）：
- `market.changePct` 大盘涨跌幅(%) ✅（12-07=-2.41、12-04=-4.07、12-03=0.14）
- `market.predictVolume` 量能 ✅（如 `15852亿`）+ `market.predictChange` 量能变化率 ✅（如 `-22.3%`）
  —— **交叉验证：与 `market_capacity` 的 `Type=4`（含北交所 app 口径）逐字一致**（12-04=20403亿/24.07%、12-07=15852亿/-22.3%），
  再次印证 app 页面用的是含北交所口径（详见 §10 `market_capacity` Type 双口径说明）
- `sentiment.value` 情绪值 ✅（如 -3.104335）+ `sentiment.sign` 情绪标签 ✅（冰点/不活跃…，12-03=-0.045073「不活跃」、12-04/07「冰点」）
- `boardStrength.count` 板块强度数 ✅（12-03=70、12-04=28、12-07=41）+ `drawbackNum` 板块回撤数 ✅（11/49/13）

当日 his 未入库报 1020（hq 主域亦无此数据，不触发主域回退），历史日期正常。字段底稿见 `field-audit.md` §11.10。

### 10.5 `sentiment_chart_today`（情绪分时曲线-当日，2026-12-08 抓包）

抓包原文：`POST ...&a=GetSentimentChart&apiv=w50&c=HisMarketSentiment&date=2026-12-07&mode=today`。
**与 §10.6 是两套接口，勿混**：本接口走 his 子域（`apphis`）+ controller `HisMarketSentiment` +
**小写 `date`**（大写 Date/Day 一律 1020，同 §10.4）+ `mode=today`，需 Token，w50/6.5.30.0/PhoneOSNew=2。
`date` 真回溯，历史正常、当日 his 未入库报 1020。取行：
`KPLClient.sentiment_chart_today_points(date) -> list[分钟行]`、
`sentiment_chart_today_meta(date) -> dict`（顶层一行）。

返回 `points` 241 个分钟点 `{time HHMM, value 字符串}`（0930~1500，午休跳 1130→1301），
顶层 `mode/date/current/highest/lowest/thresholds{active,frozen}/ttag`。
`highest/lowest` 是**当日**极值（12-07=0.444119/-3.882421）。

**字段口径（2026-12-08 全部坐实）**：
- ✅ **`points[].value` / `current` / `highest` / `lowest` = 页面「活跃股走势」**的分钟值 + 收盘/最高/最低。
  用户 2026-12-08 21:15 页面核对：「对应的值就是你说的那样：收盘，最高，最低，猜测完全正确」
  （12-07 收盘 -3.104335 / 最高 +0.444119@09:36 / 最低 -3.882421@14:36）。
  CN 名定 `活跃股走势(%)` / `活跃股走势-收盘(%)` / `-最高(%)` / `-最低(%)`。
- ✅ **「活跃股走势」与 `tab_summary` 的「情绪值」是同一个指标的两个页面名**：`current` 与
  §10.4 `sentiment.value` 逐字一致（12-03 -0.045073 / 12-04 -3.917633 / 12-07 -3.104335 三天全中），
  分时图处叫「活跃股走势」、汇总处叫「情绪值」。用户确认「要确认的 2 个东西就是同一个东西」，
  原先「是活跃股走势还是情绪值」的二选一疑点消解。
- ✅ `thresholds.active=2` / `frozen=-1` 由 §10.7 `GetSentimentTip` 的 tip 原文
  「盘中情绪>2%代表短线活跃，<-1%代表冰点」坐实 = 短线活跃线 2% / 冰点线 -1%，单位 `%`。
- ❓ 仅 `ttag` 仍待确认（每次略变，疑时间戳）。
抓包样本见 `samples/sentiment_chart_today_20261207.json`。

### 10.6 `sentiment_chart_five_days`（情绪分时曲线-近5日，2026-12-08 抓包）

抓包原文：`POST apphwshhq.kaipanla.com/w1/api/index.php ...&a=GetSentimentChart&apiv=w50&c=MarketSentiment&mode=five_days`
（**无日期参数**，抓包带 Token）。**与 §10.5 是两套**：走 l2 子域（`apphwshhq`）+ controller
`MarketSentiment`（**无 His 前缀**）+ `mode=five_days`，固定返回最近 5 个交易日，`w50/6.5.30.0`。
取行：`KPLClient.sentiment_chart_five_days() -> (每日 meta list, 分钟行 list)`。

返回 `days[]` 每天 `{date YYYYMMDD, points[](241点), current}`，顶层 `highest/lowest` 是
**5 日全局**极值（12-02~08=2.913534/-3.944427）、`thresholds{active,frozen}/ttag`。

交叉验证：`today(date=12-07)` 与本节 `days` 中 12-07 那天的 `points/current` 逐字一致
（current 皆 -3.104335）→ 分钟值同口径；但 `highest/lowest` 口径不同（当日 vs 5日全局），
所以**取行方法已把本节顶层极值键改名 `5日最高`/`5日最低`**，CN 名 `活跃股走势-5日最高/最低(%)`，防混用。

字段口径同 §10.5（页面「活跃股走势」）：`days[].current` = 各日收盘值，12-08 `1.445627`
用户已确认页面显示 `1.45%`，与「情绪值」同一指标。`thresholds` 由 §10.7 坐实（活跃 2% / 冰点 -1%）。
抓包样本见 `samples/sentiment_chart_five_days_20261208.json`。

### 10.7 `sentiment_tip`（情绪提示文案+阈值，2026-12-08 抓包）

抓包原文：`POST apphwshhq.kaipanla.com/w1/api/index.php ...&a=GetSentimentTip&apiv=w50&c=MarketSentiment`（无日期参数，带 Token）。
走 l2 子域 + controller `MarketSentiment`（与 §10.6 同）、w50/6.5.30.0、需 Token。取行 `KPLClient.sentiment_tip_row() -> dict`。

返回 `tip` 文案 + `activeThreshold` / `frozenThreshold` / `ttag`：
- `tip` = `注:盘中情绪>2%代表短线活跃，<-1%代表冰点` ✅
- `activeThreshold=2` ✅ / `frozenThreshold=-1` ✅ —— 与 §10.5/§10.6 `thresholds.active/frozen` 数值、
  语义完全对应，**坐实情绪曲线的两个阈值**，且证明 value/current 单位是 `%`（盘中情绪）。

**这是目前唯一自带字段释义的 app 接口**，是坐实情绪曲线口径的关键证据；已回填 §10.5/§10.6 的
阈值标注（从「待确认」改为已坐实），并把 CN 映射 `活跃阈值/冰点阈值` 定名为「短线活跃阈值(%)/冰点阈值(%)」。
抓包样本见 `samples/sentiment_tip_20261208.json`。

### 10.8 `l2_date_show_hid`（客户端配置开关，2026-12-08 抓包，仅存档）

抓包原文：`POST apphwshhq.kaipanla.com/w1/api/index.php ...&a=L2DateShowHid&apiv=w50&c=Admin`（无日期，带 Token）。
l2 域 + controller `Admin`、w50/6.5.30.0、需 Token。取行 `KPLClient.l2_date_show_hid_row() -> dict`。

⚠️ **不含任何行情数据**，返回全是客户端配置：`DC/ZM/MX/DL/KZ/TYDDC/TYDZM/CYBState/PH_AllState`
（0/1 开关，疑功能显隐）、`Title`+`Title_Date`（「系统只提供2024-03-28后的历史数据」）、
`HKNotice`+`HKNoticeDate`（港股 2025-06-18）、`hiddleVolume`（31 个外盘品种代码白名单\
黄金/白银/外汇/全球指数）、`ttag`。

**字段含义用户明确「不知道啥意思、不拍板」**，全部原样保留、中文名标「待确认」。
收录只为抓包档案完整，**不接入任何复盘逻辑、对当日实时取数/赚钱效应无用**。
抓包样本见 `samples/l2_date_show_hid_20261208.json`。

### 10.9 `module_versatile`（当日盯盘聚合，2026-12-08 抓包，**当日实时**）

抓包原文：`POST apphwshhq.kaipanla.com/w1/api/index.php ...&a=ModuleVersatile&apiv=w50&c=HomeDingPan`（无日期参数，带 Token）。
走 l2 域 + controller `HomeDingPan`（**非 HisHomeDingPan**）、w50/6.5.30.0、需 Token。
**返回当日实时数据**（抓包/实测 `day=2026-12-08`）——是「不等历史入库」的当日盯盘通道之一。
取行 `KPLClient.module_versatile_blocks() -> {块名: rows/dict}`。

顶层 6 块 + `time` 快照（**块名全称 2026-12-08 用户核对 App 页面确认**）：

| 块名 | 中文全称 | 内容 | 权限 |
| --- | --- | --- | --- |
| `JJZTWM` | **竞价涨停委买** | `list`[[代码,名称,封单金额(疑),涨停涨幅%]×3], `day`, `show`, `isHide` | 免费可看 |
| `PZLD` | **市场雷达** | `list` 盘口提醒 dict[], `num`=总数（只给前 3 条） | 免费可看 |
| `WPQC` | **尾盘抢筹** | `Day`/`Time`/`State`/`List`[[脱敏代码,****,0,0,金额,0,时间戳]×3]/`show` | 免费可看（股票名打码） |
| `JJYDBK` | **竞价异动板块** | `List`（默认空） | **需积分开通** |
| `JJYDGG` | **竞价异动个股** | `List`（默认空） | **需积分开通** |
| `JJYDGG2` | **竞价异动个股2** | `List`（默认空） | **需积分开通** |

> ⚠️ **后三块 `List` 为空 + `isHide` 翻转 ≠「今日无异动」**，是当前账号没开通积分权限。
> 别把空块当行情结论用；以后换到有权限的账号再回填此表。

- `JJZTWM`（竞价涨停委买）✅ **第 4 列已坐实** = `round(昨收×1.1,2)/昨收-1`（10.0353/10.0775/9.9359，本地日线三票精确吻合，
  略偏离 10% 是因涨跌停价四舍五入）；第 3 列**已排除成交额**（实际 3.87/1.07/0.60 亿全不符），
  量级符合涨停封单，疑**封单金额(元)**（块名定为「竞价涨停委买」后，也可是**竞价委买金额**，两说未定）待确认
- `PZLD`（市场雷达）—— `status=封涨大减`、`content`=「涨停封单大幅减少1004万元，剩余封单6356万元」（✅文案可读）、`stockid`、`LBstatus`=首板/2连板（✅已用本地日线交叉验证）、`plate_type`/`status_color`/`zf`
- `WPQC`（尾盘抢筹）—— 脱敏委托/资金数据，股票名一律 `****`，金额与时间戳可读

**⚠️ 不能回溯历史**（2026-12-08 实测）：带 `Date`/`date`/`Day`=2026-12-07 请求，返回仍是 12-08 当日数据，
`time` 只是请求时刻 —— 日期参数不生效，**只能取当日**，要留历史只能当天抓包存样。

**字段口径**：能从文案直读的（封涨大减/封单金额/连板状态/股票代码名称）记为证据；
`JJZTWM` 第 4 列、`PZLD.LBstatus`、**6 个块名全称**已坐实；仅 `JJZTWM` 第 3 列金额、ZF、plate_type 标「待确认」。
抓包样本见 `samples/module_versatile_20261208.json`。

### 10.10 `home_getinfo`（首页/复盘总览 GetInfo@Index，2026-12-08 抓包，**当日实时**）

抓包原文：`POST apphwshhq.kaipanla.com/w1/api/index.php ...&a=GetInfo&apiv=w50&c=Index&View=1,2,...,11`。
l2 域 + controller `Index`（**非 HisHomeDingPan**）、w50/6.5.30.0、需 Token、**无日期参数**。
`Day` 恒为当日（实测 `2026-12-08`），是继 `module_versatile` 之后**第二条当日实时主通道**，
也是**条目最全的一条**：`PHBTitle`="复盘"，说明它就是 App「复盘」页的主聚合接口。
取行 `KPLClient.home_getinfo_blocks()`；命令行入口 `home [--out 目录]`。

顶层键：`DaBanList`（打板核心）、`BaceFaceList`（板块涨幅榜）、`CWeatherVaneList`（风向标）、
`PHBList`+`PHBTitle`+`PHBISDY`（复盘榜）、`ZQFKList`（资金风口）、`PLZList`（强势/连板池，语义待确认）、
`ZDJKList`（涨停打开）、`WXHJList`、`TKGKList`、`ErBanList`（二板）、`EBList`、`JJJYList`、
`JJXTList`、`ZLSCList`、`FKYDSixList`、`isDY2`/`Many_Num`/`DataSource`/`Day`/`Time`/`ttag`。
当日实测：只有 DaBanList、BaceFaceList、CWeatherVaneList、PHBList、ZQFKList、PLZList 有数据，其余为空数组。

**`DaBanList`（打板核心）—— 这是本次收录的最大收获，直接补齐赚钱效应当日的 6 个缺项：**

| 字段 | 含义 | 12-08 值 | 交叉验证 |
| --- | --- | --- | --- |
| `SZJS` / `XDJS` | 上涨 / 下跌家数 | 5235 / 312 | ✅ 本地日线自算 5234 / 312（差 1 / 0） |
| `tZhangTing` | 当日涨停家数（**去 ST**） | 108 | ✅ = `market_sentiment.ztjs`（同为去 ST：12-07 ztjs=51 vs 复盘表含 ST=53）；本地按 10/20/30% 档位判定 111 家（该算法天然排除 ST），含 ST 应约 117。**⚠️ 与 `daban_head.tZhangTing` 同名不同口径**（那个含 ST，12-07=53=MarketZDTJ ZT），别混 |
| `tDieTing` | 当日跌停家数（**去 ST**） | 4 | ✅ **2026-12-08 用户 App 核对「就是显示 4 个」**：本地含 ST 全量 10 家（600180/600198/600537/603359/000409/000826/002036/002065/300338/920023），其中 6 家是 ST，非 ST 恰 4 家 → 去 ST 口径坐实 |
| `tFengBan` | 当日封板率(%) | 81.203 | ✅ 与 `daban_head.tFengBan` 同源同义 |
| `lZhangTing` / `lDieTing` / `lFengBan` | 上一交易日涨停 / 跌停 / 封板率（去 ST） | 51 / 42 / 68.9189 | ✅ 51=12-07 `ztjs`；68.9189=12-07 `daban_head.tFengBan` 精确一致 |
| `ZHQD` | 情绪强度 | 84 | ✅ = `market_sentiment.strong` 同日 |
| `ZRZTJ` / `ZRLBJ` | 昨涨停今表现(%) / 昨连板今表现(%) | 3.358 / 5.209 | ✅ **已坐实**（用户页面核对 + `zs_kline` 点位反算）：`ZRZTJ`=**801900** 当日指数涨幅 3.358%（页面 3.36%）；`ZRLBJ`=**801902** 当日指数涨幅 5.209%（`zs_kline(801902)` 4176.642→4220.215 精确吻合）。第三个指数 **801903=昨日破板今表现**（12-08=1.119%，`DaBanList` 无对应字段） |
| `PPJS` | **今日平盘家数** | 32 | ✅ **已坐实**：本地日线自算 12-08 平盘 33（12-07 为 135，故确为**当日**值）；涨 5235/跌 312/平 32 与 SZJS/XDJS 同口径，只差 1（TDX 收盘价按分取整的舍入差） |
| `szln` / `qscln` / `hsjln` | **今日** 上证 / 沪深（不含京）/ 沪深京 成交额（万元） | 74314196 / 155774071 / 156874631 | ✅ 三档全部坐实：7431.42 亿 = `sh999999` 当日 amount 精确相等；15577.41 亿 ≈ 本地沪+深 15576 亿；15687.46 = 15577 + 北证 110 |
| `s_zrcs`/`q_zrcs`/`hsj_zrcs` | **昨日** 上证 / 沪深（不含京）/ 沪深京 成交额（万元） | 73322067 / 157431923 / 158524015 | ✅ 7332.21 亿 = `sh999999` 12-07 amount 精确相等；15743.19 亿 ≈ 本地 12-07 沪+深 15742 亿；15852.40 = 15743.19 + 北证50 109.21 |
| `s_zrtj`/`q_zrtj`/`hsj_zrtj` | 同上昨日三档的**同值别名** | 与 `_zrcs` 三值**逐字相同** | ✅ 每组两字段完全同值（73322067/157431923/158524015），非两个口径；`hsj_zrtj` 即 12-07 `market_capacity` Type4 的 15852 亿 |

**其余模块列位（只坐实前几列，未知列按序号保留）：**
- `BaceFaceList` = `[板块名称, 涨跌幅, 板块代码]` ✅（商业航天 4.47/801843、机器人概念 4.08/801159、芯片 4.00/801001、算力 3.57/801807）
- `CWeatherVaneList` = `{SZ:[代码,名称,涨跌幅,题材]×3, XD:[同]×3}` ✅ 风向标（向上/向下各 3 只）
- `PHBList` = `[代码,名称,涨跌幅,?, ?, 题材, 题材带分, 数字A, 数字B, 长文, 短文]` —— 前 3 列 ✅，第 4~9 列 ❓
- `ZQFKList` = `[代码,名称,金额(疑万元),涨跌幅,题材串]` —— 前 2 + 4/5 列 ✅，第 3 列 ❓
- `PLZList` = 20 列，前 3 列 ✅（代码/名称/「10日100%」档），第 5 列连板说明 ✅（如「昨4连板」）、
  第 6 列涨跌幅 ✅、第 7 列现价 ✅、第 20 列昨收 ✅（现价÷昨收−1 与第 6 列逐只吻合），
  第 8 列疑换手率 ❓，其余 ❓。**「10日100%」不是 10 日涨幅**：常山北明本地日线算 10 日 +80.38%、
  金沃股份 +61.42%，两者都标「100%」，故只标「近10日档位(待确认)」。

**⚠️ 不能回溯**：无日期参数，带日期也只会回当日；要留历史只能当天抓。样本见
`samples/home_getinfo_20261208.json`（2026-12-08 22:05 抓取，`errcode=0`）。

命令：

```bash
python scripts/kpl_fetch.py home                                  # 首页/复盘总览（当日实时）
python scripts/kpl_fetch.py home --out out/                       # 另存打板核心等 CSV
python scripts/kpl_fetch.py review --date 2026-12-04 --out out/
python scripts/kpl_fetch.py review --from 2026-12-03 --to 2026-12-04 --skip-weekend --out out/
python scripts/kpl_fetch.py review --date 2026-12-04 --st 1000 --cn --encoding gbk --out out/
python scripts/kpl_fetch.py call zt_expression --date 2026-12-04
```

输出 7 个 CSV，按**类型**分文件、按**日期**分组去重追加（同日期重跑覆盖、不翻倍）：
`index_data` / `market_capacity` / `market_sentiment` / `weight_perf` /
`zhangfu_detail` / `zhangfu_distribution` / `zt_expression`。
与原脚本 6 个 Excel 文件结构对齐，额外把涨跌幅分布拆成单独文件。
`call <api> --date` 同时填 `Date`/`Day`，由各接口的 `allowed` 列表各取所需。

**2026-12-05 19:00 实测**：整合 `D:/QClaw/stock/fetch_*.py` 6 接口 —— 6/6 可用（统一 POST + Android UA）、
Day/Date 回溯 5/5；`review` 2 天 × 7 文件、`--cn`、幂等重跑全通过；`selftest` 扩到 10/10。

### 10.11 `stock_tags`（个股标签 InfoGR@Theme，2026-12-08 抓包，**当日实时·不可回溯**）

用户 2026-12-08 22:37 抓包命中：
`POST https://applhb.kaipanla.com/w1/api/index.php`，`a=InfoGR&c=Theme&apiv=w50&VerSion=6.5.30.0&PhoneOSNew=2`，
走 **lhb 子域**，需 `Token`/`UserID`/`DeviceID`。

响应结构（12-08 实测，682 字节）：

```json
{"List": {"605255": [{"ID": "99818", "Name": "重点监控"}], "111012": [{"ID": "99818", "Name": "重点监控"}]},
 "zdlist": ["605255", "111012", ...], "errcode": "0", "t": 0.0012}
```

| 字段 | 含义 | 12-08 值 | 判定 |
| --- | --- | --- | --- |
| `List` | **代码 → 标签数组** | 9 个键，每键 1 个标签 | ✅ `dict{代码: [{ID,Name}]}`，一个标的可挂多个标签（按数组顺序展开） |
| `zdlist` | 标签标的代码数组 | 9 个，顺序与 `List` 键序完全一致 | ✅ 是「有哪些标的挂标签」的清单，**不是**另一个维度 |
| `Name` | 标签名称 | 全部为「重点监控」 | ✅ 原文直读 |
| `ID` | 标签 ID | 全部为 `99818` | ⚠️ 只见过这一个 ID，其他标签 ID 未知，不推断 |

**语义判定（只到"能直读"这一步，不往下猜）**：12-08 的 9 个标的是
`605255 / 111012 / 002148 / 002685 / 301391 / 002242 / 002771 / 603030 / 688489`。
其中 `111012` 是**沪市可转债**（111xxx 前缀），说明这份名单**跨股票+转债**；
笔者用本地日线核对这 9 只 12-08 涨跌幅为 −9.19% ~ +6.06%（603030 −9.19%、688489 −7.15%、
002148 +6.06%…），**涨跌互异**，因此它不是「今日异动榜/涨停榜」，而是给个股打的**标签（角标）**。
标签的具体触发规则（交易所重点监控？平台自有风控名单？）页面上看不出来，**不拍板**。

**⚠️ 不可回溯**：`Date=2026-12-04`、`Day=2026-12-04`、`date=20261204`、`Date=20261204` 四种写法
实测返回**完全相同的 9 个标的**（与不带参数逐字一致），即日期参数被服务端忽略，只回当前值。
要留历史只能当天抓。

**⚠️ 与 `lhb_list` 无关**：同样走 lhb 域，但一个是龙虎榜清单、一个是标签角标，
不要混；也不要用它替代「涨停/连板」判定。

**用途（用户 2026-12-08 指定）**：做**风险提示**用——复盘/选股时给「重点监控」标的加风险标注、谨慎接力或直接排除；**不参与赚钱效应打分**。

命令：

```bash
python scripts/kpl_fetch.py tags                       # 打印标签分组 + 明细
python scripts/kpl_fetch.py tags --out out/ --cn       # 落 out/stock_tags.csv（中文表头）
```

编程接口：`KPLClient.stock_tags_rows() -> [{序号, 股票代码, 标签ID, 标签名称}]`（一标的一行，
挂多个标签时展开多行，`序号` 即 `zdlist` 下标）。样本：`samples/stock_tags_20261208.json`。

### 10.12 `weather_vane_his`（风向标历史 HisWeatherVane，2026-12-18 用户抓包命中）

抓包原文：`POST apphis.kaipanla.com/w1/api/index.php`，参数
`Day=2026-12-01&a=HisWeatherVane&apiv=w50&c=HisHomeDingPan&PhoneOSNew=2&VerSion=6.5.30.0&Token=...&UserID=...`。
his 域 / w50 / 需 Token / `Day` 回溯，与 `SharpWithdrawal` 完全同构（同为 HisHomeDingPan 系列）。

返回：`errcode=0` 时 `top`/`bottom` 各 3 项，`day` 回显数据日期、`ttag`；每项 4 列
`[股票代码, 股票名称, 涨跌幅%, 题材]`。实测样本（12-01）：
`bottom=[九阳股份/-10.01/家电, 真视通/-9.98/算力, 冰山冷热/-10.01/冰雪产业]`。

**与 home 当日接口同源坐实**：`bottom`＝home 当日 `CWeatherVaneList.XD`（向下3只）、`top`＝`.SZ`（向上3只）。
12-17 实测 `bottom=[华东重机/芯片, 浙大网新/DeepSeek, 荣联科技/华为昇腾]` 与当日 home `XD` 逐字一致。
**这是 home 风向标的历史版**——至此风向标不再受"当日实时不可回溯"限制，11-05~12-17 各日 `Day` 回显正确。

编程接口：`KPLClient.weather_vane_rows(date) -> [{日期,方向(向上/向下),序号,股票代码,股票名称,涨跌幅,题材}]`（top/bottom 展平）。
用途：复盘第四块亏钱结构 `loss_structure.py` 用 `bottom`（向下3只）看题材，与杀跌明细榜互相印证。

## 11. 涨停天梯（GetZhangTingTianTi_W47 @ FuPanLa，2026-12-05 用户抓包命中）

App「市场动向 → 涨停天梯」页。**第三个 controller `FuPanLa`**（此前为 `ZhiShuRanking` /
`HisHomeDingPan` / `StockL2History`）。走 `his` 子域 `apphis.kaipanla.com`，参数族同
`plate_history`：`apiv=w50`、`VerSion=6.5.30.0`、`PhoneOSNew=2`。

| 项 | 值 |
|---|---|
| `a` / `c` / `apiv` | `GetZhangTingTianTi_W47` / `FuPanLa` / `w50` |
| 必填参数 | `Date`（YYYY-MM-DD） |
| 认证 | **实测无需** Token/UserID/DeviceID——极简 `a/c/apiv/Date` 即 `errcode=0`，与全参数业务值一致 |
| `apiv` | 实测 `w44` 也通，按抓包原样固定 `w50` |
| 返回 | `StockList`（按连板梯队分组的股票二维数组）+ `ZhuShuList`（题材汇总）+ `Date`/`date` |
| 日期回溯 | **真回溯**：12-02/03/04 个股 86/89/37、题材 12/11/8，首只票与题材各不相同，非回显 |

`StockList` 外层 5 组是连板梯队（第 0 组最高、末组多为首板，中间可能空组），内层每行
15 列；`ZhuShuList` 每行 5 列（题材代码/名称/涨停家数/题材流通市值/成分股代码串）。
逐列含义见 `field-audit.md` §13——**能确认的标 ✅，待 App 对照的标 ❓/⚠️**（第 2/6/7/12 列=连板数/一字板/有无题材/T字板已确认；个股第 9/10 列待对照、第 13/14 列推断为区间累计板数/天数待确认），
不要自行拍板。

```bash
python scripts/kpl_fetch.py tianti --date 2026-12-03 --out out/
python scripts/kpl_fetch.py tianti --from 2026-12-02 --to 2026-12-04 --skip-weekend --cn --out out/
python scripts/kpl_fetch.py call zt_tianti --date 2026-12-03 --out raw.json
```

`tianti` 输出两个 CSV：`zt_tianti_stock.csv`（每档梯队每只票一行，含「梯队/排名」组号与组内序号）、
`zt_tianti_zhushu.csv`（每个题材一行），按日期分组去重追加。首次封板时间戳（第 3 列）自动转成
`YYYY-MM-DD HH:MM:SS`。实测 12-03 共 89 只票 / 11 题材；`--cn` 中英表头混跑幂等已修（见下方说明）。

**顺带修复**：`_merge_csv` 原按「日期」列去重；同一命令一次带 `--cn`、一次不带时，
旧行「日期」vs 新行「数据日期」列集合不同，旧行全归 `__nodate` 导致同日行数翻倍
（89→178）。现改为表头列集合变化即整体覆盖、不跨表头合并。天梯中英混跑 89/11 恒定，`review` 幂等回归通过。

**2026-12-05 21:xx 变更记录**：涨停天梯接入 —— `APIS.zt_tianti` + `tianti_rows()` +
CLI `call zt_tianti` / `tianti` 命令；`selftest` 扩到 11/11；字段底稿 +24 条。

---

## 12. 盘面亮点 `GetPMSL_PMLD`（2026-12-05 用户抓包命中）

用户抓包「盘面梳理 → 盘面亮点」：**`GET` `https://apphis.kaipanla.com/w1/api/index.php`**，
`a=GetPMSL_PMLD&c=FuPanLa&apiv=w50`，参数 `Date` / `Index` / `st`，返回按时间排序的亮点列表。

| 项 | 结论（实测） |
|---|---|
| 路由 | his 子域 / `FuPanLa` controller（第 3 个 controller）/ `apiv=w50`、`VerSion=6.5.30.0`、`PhoneOSNew=2` |
| 方法 | 抓包是 **GET**（本 skill 第一个 GET 接口），但实测 POST 与 GET 业务值**逐字节等价**（`errcode`/`items`/标签分布一致）；按 skill 惯例统一走 POST，不引入 GET 分支 |
| 认证 | **免 Token**（full / minimal / token_only 三路都 `errcode=0`、数据一致） |
| Date | **真回溯**：12-03/12-04/12-02 标签分布互异（12-03「弱转强/直线拉升」、12-04「人气股杀跌×5/竞价加单」、12-02「反包结构×8」），首票分别 昊华科技/江南化工/天创股份，不是回显 |
| st | **条数上限**：st=5→5 条、st=20→20 条（抓包原值）、st=100→当日全部（12-03 共 52 条）。默认 100 尽量拿全 |
| apiv | w44 也能通，按抓包固定 w50 |

**响应结构**：`{List:[...], date:"YYYY-MM-DD", Time, ttag, errcode}`（顶层日期字段是小写 `date`）。
`List` 每项 8 字段：

| 字段 | 含义 | 状态 |
|---|---|---|
| `TagName` / `TagID` | 中文标签名 / 数字 ID（47=大单一字、13=T字板、41=弱转强、11=领先身位、52=直线拉升、39=人气股杀跌、24=趋势新高、5=大长腿、6=权重拉升、45=北交所…） | ✅ 跨 3 天 16 个标签一一对应且稳定，映射固化在 `kpl_client.TAG_ID_NAME` |
| `TagShuXing` | 标签属性：0=杀跌类（人气股杀跌/权重杀跌）、1=北交所/高弹性、2=其余正面 | ⚠️ 数据归纳，待用户对照 App 确认 |
| `StockList` | `[[代码,名称],...]`，实测多为 1 只票 | ✅ |
| `TimeMin` | 时间戳，转本地如 `2026-12-03 09:25:00`（12-03 亮点集中在 09:25~09:56 早盘） | ✅ |
| `ZSCode` / `ZSName` | 题材代码 / 名称 | ✅ |
| `Detail` | 完整中文描述，如「芯片昊华科技大单一字首板涨停」 | ✅ |

**接入**：`APIS.pmsl_pmld` + `pmld_rows()`（每条亮点一行，多只票代码/名称用逗号拼接，
TimeMin 自动转可读时间）+ CLI `call pmsl_pmld` / `pmld --date/--from..--to --out <目录>`。
输出 `pmsl_pmld.csv`，按日期去重追加，`--cn` 中文表头。`selftest` 扩到 **12/12**。
字段底稿见 `field-audit.md` §14。实测 12-03 共 52 条、12-04 共 42 条，中英混跑幂等通过。

**2026-12-05 22:xx 变更记录**：盘面亮点接入 —— `APIS.pmsl_pmld` + `pmld_rows()` + CLI `call pmsl_pmld` / `pmld` 命令；`selftest` 扩到 12/12；字段底稿 +11 条、`TAG_ID_NAME` 16 标签。

---

## 13. 平均股价分时 `zs_trend`（2026-12-06 用户抓包命中）

用户抓包：`POST https://apphwshhq.kaipanla.com/w1/api/index.php`，参数
`a=GetZsTrend&c=StockL2Data&apiv=w50&VerSion=6.5.30.0&PhoneOSNew=2&StockID=SH880003`。
这是通达信「平均股价」指数（880003）在开盘啦的代码，是用户新复盘 skill 关注的唯一指数。

| 项 | 事实 |
|---|---|
| 路由 | **l2 子域**（`apphwshhq.kaipanla.com`）/ `a=GetZsTrend` / `c=StockL2Data` / `apiv=w50` / `VerSion=6.5.30.0` / `PhoneOSNew=2` |
| 认证 | **免 Token**：实测去掉 `Token`/`UserID`/`DeviceID` 仍 `errcode=0`、数据一致；取 `auth=False` |
| StockID | 必填语义但服务端默认即 SH880003；`APIS` 放 optional + `call()` 里 `setdefault("StockID","SH880003")`，可用 `--stock` 换其它指数 |
| **日期** | ⚠️ **一律被忽略、不可回溯**：`Date=20261203`/`Day=20261203`/`Time`/`date`/`StartDay` 在 l2 域都返回 `day=20261204`（同一份当日数据）；his 历史域 `apphis` + Date 报 `errcode=1020`。**只能取最近交易日当日分时** |
| apiv | w44 也能通，按抓包固定 w50 |

**响应结构**：
```
{trend:[[HH:MM, 价, 均价, 分钟成交额(元), 标识], ...241点],
 "time":"...","lprice":22.82,"hprice":24.19,"preclose_px":"23.77",
 "code":"SH880003","day":"20261204","time2":"...","ttag":...,"errcode":"0"}
```
- `trend` 241 点：`09:30~11:30` + `13:01~15:00`（午休 11:31~13:00 无点）；第 1 列时间、第 2 列分钟价、第 3 列均价、第 4 列分钟成交额（元）、第 5 列标识（0/1/2）。
- `preclose_px` 昨收（字符串）、`lprice` 最新/收盘价（数值）、`hprice` 当日最高、`day` 数据日期 YYYYMMDD。
- 涨跌幅 = `(lprice - preclose_px) / preclose_px × 100`，实测 12-04 = (22.82−23.77)/23.77 = **−4.00%**。
- ⚠️ `trend` 第 4 列合计实测 ≈ 12.5 亿元，与 A 股全市场万亿量级严重不符，疑为分时量能切片而非全市场成交额，**不得当量能解读**（待 App 对照）；第 5 列 0/1/2 三档含义同样待对照。

**接入**：`APIS.zs_trend` + CLI `call zs_trend` / `avgprice --out <csv>`（`_zstrend_grade()` 写死涨跌幅分档：<1% 小涨 / 1~3% 大涨 / >3% 暴涨，跌幅对称；`--date` 只做请求日 vs 返回日的核对提示）。
`selftest` 扩到 **13/13**。字段底稿见 `field-audit.md` §15。

**待办**：本接口是分时、不可回溯，满足不了「指定日期复盘 / 平均股价日K序列」；用户需要历史日K时须另抓接口（App 里平均股价 K 线页，可能是另一个 `a`/`c`）。

---

## 14. 指数历史K线 `zs_kline`（2026-12-06 用户抓包命中）

用户抓包：`POST https://apphis.kaipanla.com/w1/api/index.php`，参数
`a=GetZhiShuKLine&c=ZhiShuKLine&apiv=w50&VerSion=6.5.30.0&PhoneOSNew=2&StockID=SH880003&Type=m&Index=0&st=600`
（抓包是月线 Type=m，实测 Type 可切全周期）。这是**真正的历史K线序列**，解决了分时接口不能指定日期的问题。

| 项 | 事实 |
|---|---|
| 路由 | **his 子域**（`apphis.kaipanla.com`）/ `a=GetZhiShuKLine` / `c=ZhiShuKLine` / `apiv=w50` / `VerSion=6.5.30.0` / `PhoneOSNew=2` |
| 认证 | **免 Token**：实测去掉 Token/UserID/DeviceID 仍 `errcode=0`、数据一致 |
| StockID | 指数代码，默认 SH880003（平均股价）；可用 `--stock` 换其它（如上证 SH000001） |
| `Type` | **周期**：`d`=日K / `w`=周K / `m`=月K / `5`=5分钟 / `30`=30分钟 / `60`=60分钟（实测各周期 x 间隔互异） |
| `st` | **条数**：默认 99（不传时）、st=600→600 根、st=2000→1678 根（2020-01-02 至今全部）；`Total` 回显实际条数 |
| `Index` | 0（抓包原值，含义待对照，默认给 0） |
| **日期** | ⚠️ `Date`/`Day` 入参被服务端忽略（取最新 N 条）；**要指定日 K 线在本地按 `x` 数组定位**（`kline --date` 即如此） |

**响应结构**：
```
{StockID:"SH880003", x:[20240618, ..., 20261204],
 y:[[开,收,高,低], ...], vol:[...], bal:[...],
 Total:600, MinDay:"20180102", RedisDate:"2026-09-03",
 Time:..., ttag:..., errcode:"0"}
```
- `x` 日期数组：日/周/月K 是 `YYYYMMDD`；分钟K（Type=5/30/60）是 `YYYYMMDDHHMM`。
- `y` 每条 **4 元素 [开, 收, 高, 低]**（顺序经 12-04 分时交叉验证：`[23.94,22.82,24.19,22.82]`＝开23.94/收22.82/高24.19/低22.82）。
- **可直接查情绪三指数**（2026-12-08 实测）：`StockID=801900` 昨日涨停 / `801902` 昨日连板 / `801903` 昨日破板，
  当日涨幅 = `y[i][1]/y[i-1][1]-1`。12-08：801900=**3.358%**（= `home_getinfo.ZRZTJ`、App 页面 3.36%）、
  801902=**5.209%**（= `home_getinfo.ZRLBJ`）、801903=**1.119%**。⚠️ 这三个代码的 `plate_history/plate_info.List[4]`
  当日**不等于**指数涨幅（12-08 分别 0.83 / 1.04 / 1.71，历史日才一致），当日务必走 `zs_kline`。
- `vol` 成交量（股），12-04=1249738653（≈12.5亿股，与分时 trend 第4列合计同口径）。
- `bal` **成交额（元）＝沪深两市量能（不含北交所）**，12-04=2023260682391（20232亿），与 `market_capacity.last`(202326068 万元)/`yclnstr`("20232亿(24.26%,增量3949亿)") 精确一致，可作放量/放巨量判定。
- `MinDay`=20180102（最早可用日）；`RedisDate`=2026-09-03（❓ 含义待对照）。

**接入**：`APIS.zs_kline` + CLI `call zs_kline` / `kline --type/--st/--date/--stock/--out`。
`kline` 打印涨跌幅分档（`_zstrend_grade()`：<1% 小涨 / 1~3% 大涨 / >3% 暴涨）+ 量能档位（成交额环比 >20% 放量 / >50% 放巨量 / <-20% 缩量）+ **MA10 均线环境**（2026-12-06 用户指定：MA10=最近10根收盘均值含当日，收盘>MA10→多头环境、<MA10→空头环境；看均线位置而非单日涨跌，如 12-04 暴跌 -4% 但收 22.82>MA10 22.358 仍判多头），CSV 落盘全序列（含 MA10/MA10偏离/均线环境三列，首10根标「数据不足」）。

**择时打分**（2026-12-06 用户规格 `tdx_average_price_bull_bear_v1` 搬入，`AMOUNT` 映射 `bal` 全市场成交额；实现在 `cmd_kline.bar()` 内）：
- 量能分(满65) = `IF(D5>D20,30,0)` + `IF(D20>REF(D20,1),25,0)` + `IF(AMOUNT>D20,10,0)`，D5/D20=成交额5/20日均。
- 价格分(满35) = `IF(C>M10,10,0)` + `IF(M10>REF(M10,1),15,0)` + `IF(C>REF(C,1),10,0)`，M10=收盘10日均（即 MA10）。
- 总分 = 量能分+价格分(满100)。**打分各项用严格 `>`（故总分都是5的倍数）、状态档位判定用 `>=`**：raw 档 `total>=75` 多头档 / `total>=51` 转势档 / `total<=50` 空头档；display = 多头档且没跌(`C>=REF(C,1)`)→**多**(2)、多头档但当日跌→**转**(1)、转势档→**转**(1)、空头档→**空**(0)。三态「多/转/空」与官方 `display_signal` 一致。⚠️ 早期按通达信公式写成 `IF(总分>70 AND 没跌,2,IF(总分>70 AND 收阴,1,IF(总分>50,1,0)))` 且命名为红点/黄点/无点——**已废弃**：2026-12-07 用户指出 12-04 应为「转」，用官方 3624 天历史（`aitrade/timing_all.json`）回归 3604 个完整样本，本规则零误差（旧规则在 total=70 没跌等边界会把转误判成多）。
- MA20 需 ≥20 根历史，不足则该日分数不全、择时描述标「数据不足(<20根)」。
- 落盘五列：量能分/价格分/择时总分/择时状态/择时描述。实测 12-04＝量能65+价格25=90、跌4%→**转**（官方 display_signal=转），12-03＝量能40+价格35=75、没跌→**多**（官方=多）。

**边界**：复盘只呈现真实结果，不含次日预测。用户 2026-12-06 明确把风险/机会提示、转势门槛等预测内容归到「盘后推演」模块，不放复盘（曾经的次日转势推演已移除）。MA10 多空环境属真实结果呈现，保留。
`selftest` 维持 **14/14**。字段底稿见 `field-audit.md` §16。

**分时 vs K线 分工**：分时 `avgprice` 看当日盘中形态（241 点、昨收/最高）；K线 `kline` 看历史任意日的开收高低+量能（可指定日期）。复盘取指定日指数走 `kline`。

---

## 15. 板块情绪分析 `emotion`（ima 情绪周期框架，2026-12-06）

**不是新接口**，是复合命令 `emotion --days 5 [--date ...] [--top 8] [--out csv]`，
把开盘啦已有接口按 ima「情绪周期」知识库（用户 IMA 文档：01-什么是情绪周期 /
02-如何判定周期阶段 / 03-如何判定情绪状态）组织成板块情绪研判。

**ima 原文链接**（用户在 ima 打开核对）：
- 01-什么是情绪周期：https://ima.qq.com/wiki/buddy-knowledge/aanmkocqybu5e?autoOpenMedia=1&webFrom=10001041&plt=2
- 02-如何判定周期阶段：https://ima.qq.com/wiki/buddy-knowledge/aanmkocqybh5w?autoOpenMedia=1&webFrom=10001041&plt=2
- 03-如何判定情绪状态：https://ima.qq.com/wiki/buddy-knowledge/aanmkocqybt4a?autoOpenMedia=1&webFrom=10001041&plt=2
- 04-情绪的预期：https://ima.qq.com/note/open/aanmkocqybhmy?webFrom=10001041&plt=2
- 05-什么是主线：https://ima.qq.com/wiki/buddy-knowledge/aanmkocqybeli?autoOpenMedia=1&webFrom=10001041&plt=2
- 06-混动期进入启动期：https://ima.qq.com/wiki/buddy-knowledge/aanmkocqybdxm?autoOpenMedia=1&webFrom=10001041&plt=2
- 06-启动期进入主升期：https://ima.qq.com/wiki/buddy-knowledge/aanmkocqybqna?autoOpenMedia=1&webFrom=10001041&plt=2
- 07-判定主升的非量化标准：https://ima.qq.com/wiki/buddy-knowledge/aanmkocqybtk6?autoOpenMedia=1&webFrom=10001041&plt=2
- 08-是新周期还是补涨：https://ima.qq.com/wiki/buddy-knowledge/aanmkocqybums?autoOpenMedia=1&webFrom=10001041&plt=2

**ima 指标 → 开盘啦数据源映射**（全部取到，无缺口）：

| ima 指标 | 开盘啦来源 | 字段 |
|---|---|---|
| 涨停总数/结构 | `zt_expression` | `info[0..3]`=一板/二板/三板/高度板家数，总和=涨停总数 |
| 连板晋级率 | `zt_expression` | `info[4]`（二板晋级`[5]`/三板晋级`[6]`） |
| 炸板率 | `zt_expression` | `info[7]` |
| **昨日涨停表现** | `zt_expression` **或 801900** | `info[8]` = 801900"昨日涨停"板块 `plate_history.List[4]`（**历史日精确一致**：12-02=2.72/12-03=1.135/12-04=-3.162），同花顺883900等价、可回溯。⚠️ **当日不可用 `List[4]`**：2026-12-08 实测 `List[4]`=0.83，而 801900 指数实际涨幅 3.358%（= `home_getinfo.ZRZTJ`=页面 3.36%），当日要用 `zs_kline(StockID=801900)` 的 `y[1]` 前后两根算（`y` 每行 = `[开,收,高,低]`） |
| 连板高度 | `zt_tianti` | `StockList` 各档个股字段`[2]`（连板数）最大值 |
| 板块涨停家数/梯队 | `zt_tianti` | `ZhuShuList`=题材榜（代码/名/涨停数/额/股票串） |
| **题材强度值** | `plate_history` | `List[1]`（整数）；候选题材取当天涨停天梯前 `--top` 个，**按强度值排序取最强**（实测 12-02 华为涨停20家强度19108 < 算力涨停15家强度19923，涨停数≠强度） |
| 市场量能 vs 近5日均量 | `zs_kline` | `bal` 当日 vs 前5根均值 |

**判定逻辑**（实现在 `kpl_fetch.py`）：
- `_classify_emotion(m, prev)`：五态（冰点/分歧/修复/高潮/分化）各按 ima「满足2条以上」列量化条件，命中≥2条判该态，输出命中依据；修复/分化用与前一日对比。
- `_classify_phase(days)`：四档（退潮/主升/启动/混沌）按 ima 02 优先级判定，取序列最后一日为主。
- ⚠️ ima 标准是"满足N条"的量化近似、非严格规则；阈值在两函数内可调整。

**实测**（11-30~12-04）：高潮→分化→修复→修复→分化；周期阶段=退潮期（晋级9.46%<20% + 昨涨停-3.16%<-3%），与 12-04 涨停数腰斩至37/高度6→3 的盘面吻合。
落盘列：日期/涨停总数/一板/二板/三板/高度板/连板高度/晋级率/二板晋级率/三板晋级率/炸板率/昨涨停表现/最强题材/最强题材强度/最强题材涨停数/成交额/近5日均额/量能比/情绪状态/命中数/命中依据/各态得分/周期阶段。
`selftest` 维持 **14/14**（emotion 为复合命令，无新接口注册）。

### 15.1 历史回溯与指定日期（2026-12-06 修复）

`emotion --date YYYY-MM-DD` 支持**任意历史交易日**。用于定位交易日与算近5日均额的 `zs_kline` 内部改为取 `st=2000`（≈2020-01 至今全序列）；早期版本只取 `max(60, n+10)` 根，指定 2026-04-07 会报「K线序列 20260904~20261204 内无 20260407」。指定日若非交易日（周末/节假日），自动回退到该日之前最近的交易日并打印 `[提示]`。

实测 `--date 2026-04-07 --days 5` → 交易日 20260331~20260407 全部取到：涨停53/56/27/36/93，高度4/4/5/6/7，最强题材依次为年报增长/医药/医药/通信/化工，情绪状态 分歧→分歧→分化→修复→修复，周期阶段=启动期。

⚠️ **接口日期参数差异**：`market_sentiment` 的 `Date` 实测**无效**（传 2026-04-07 返回的 `info` 里 `Day` 仍为 2026-12-04），`emotion` 未使用该接口、不受影响；其余按日期取数的接口 `zt_expression`(Day) / `zt_tianti`(Date) / `plate_history`(Date) / `market_capacity`(Date) / `zs_kline`(本地按 x 定位) 均已实测对 2026-04-07 生效。日后若给 `emotion` 加市场情绪字段，勿依赖 `market_sentiment` 的 Date。

### 15.2 判定口径提示（跨日依赖）

情绪状态里的「修复」「分化」依赖与前一日对比，`--days 1` 无前一日数据会退化：
实测 2026-04-07 在 `--days 5` 序列中判「修复」（命中3：昨涨停较昨回升 / 炸板<30% / 涨停较昨增加），
单独 `--days 1` 则判「分歧」（仅命中当日静态条件2条：昨涨停0~2% / 晋级10~30%）。
**要准确判定某天情绪状态，至少跑 `--days 3`（建议5）**；`--days 1` 只适合看当日静态指标，不要拿它的情绪状态当结论。

## 16. 情绪页当日实时 `mood_breadth` / `mood_limits`（2026-12-14 用户分享报告收录）

来源：用户提供《开盘啦 行情情绪页数据与 Socket 复现报告.pdf》（2026-12-14 分享版）。
**先厘清一个重要事实**：该报告标题写「Socket 复现」，但正文第 1/4/5 页自己说明——所谓复现是
**普通 HTTPS（443 端口 + Python 标准库 ssl，TLS1.2 + 证书/主机名校验）**，线上请求走 HTTPS，
**并未复现旧报告（2026-08-04）的私有长连接**；App 6.4.20.1 停在协议页，情绪页的命令号与响应帧都没拿到。
所以本 skill 可落地的只是 HTTP 侧接口；私有帧仍缺认证签名/消息边界/字段编码，见 `socket-protocol.md` §9。

报告列了 5 个接口，逐一对位后**只新增 2 个**（其余已被覆盖，不重复接）：

| 报告接口 | 参数 | 对位结论 |
|---|---|---|
| 当日强度 strength | `ChangeStatistics&st=10&c=HomeDingPan` @ apphq | ≈ `market_sentiment.strong`，当日即有值（实测 65 一致），不重复接 |
| 历史强度 history | `ChangeStatistics&st=100&c=HisHomeDingPan` @ apphis | = `market_sentiment`，不重复接 |
| 历史量能 volume | `MarketSCLNKLine&c=HisHomeDingPan&Type=4` @ apphis | ≈ `market_capacity`/`zs_kline` 量能口径，不重复接 |
| **涨跌家数 breadth** | `MoodNumCount&apiv=w43&c=MarketMood` @ apphwshhq | ✅ **新增为 `mood_breadth`** |
| **涨跌停核对 limits** | `RiseFallAnalysis&apiv=w43&c=HomeDingPan` @ apphwshhq | ✅ **新增为 `mood_limits`** |

### 16.1 `mood_breadth`（MoodNumCount @ MarketMood @ l2）

当日实时、免 Token、无日期参数。返回 `list`：

| 原键 | 含义 | 依据 |
|---|---|---|
| `SZJS` / `XDJS` | 上涨 / 下跌家数 | 报告页面核对；实测与 `home_getinfo` 打板核心 3743/1673 逐字一致 |
| `ZTJS` / `DTJS` | 涨停 / 跌停家数（含 ST） | 实测 50/6 = `market_sentiment.ztjs` = `home_getinfo` = `mood_limits[0:2]` 三源吻合 |
| `qscln` / `q_zrcs` | 实际 / 昨日量能 | **原值保留**；报告明标币种单位·缩放·市场范围·分时含义待核实 |
| `bl` / `color` | 变化率 / 颜色标识 | **原值保留**；报告明标 bl 不能认定同比或环比、color 未对应曲线 |

⚠️ 报告实测坑：**省略 User-Agent 时 5 个接口都回 `errcode=0` 但 `list`/`List` 是空数组**——只看成功码会被骗。
接入时用 skill 的 Android UA，取行方法额外检查 `list` 非空。`apiv` 服务端不校验（w40/w43/w44/w50 返回逐字一致），
按报告原值 w43。接口**无行情时间戳**，只记本机接收时间。

### 16.2 `mood_limits`（RiseFallAnalysis @ HomeDingPan @ l2）

当日实时、免 Token、无日期参数。返回 `info` 位置数组，实测：
`[[50, 6, 44, 4, 45.6522, 42, "2026-12-14"]]`

| 位置 | 含义 | 依据 |
|---|---|---|
| `info[0]` / `info[1]` | 涨停 / 跌停家数 | 报告实测 [47,7,…] 与 breadth 交叉吻合；12-14 实测 50/6 三源一致 |
| `info[2]`~`info[5]` | 44 / 4 / 45.6522 / 42 | **待确认**，报告未给含义，原样保留不猜 |
| `info[6]` | 数据日期 | 2026-12-14 |

### 16.3 CLI 与留档

`python kpl_fetch.py mood [--out <dir>]`：调两接口 → 打印 → 交叉校验涨停/跌停是否一致 → 落盘。
两接口无日期参数、不可回溯，每次抓自动按交易日留档 `data/mood_archive/breadth_YYYYMMDD.csv`
与 `limits_YYYYMMDD.csv`，历史复盘读留档（同 `stock_tags` 的留档机制）。

### 16.4 `mood_dist`（AppNews Type=70 收盘播报，2026-12-14 用户抓包收录）

**这是目前唯一能「收盘后十几分钟」就拿到当日涨跌分布 21 档的路径**，也是把复盘从
「等开盘啦晚上入库」里解放出来的关键一条。

- 请求：`POST https://applhb.kaipanla.com/w1/api/index.php`
  `a=AppNews&c=UserInfo&st=15&apiv=w50&VerSion=6.5.30.0&Version=6.5.30.0&PhoneOS=1&PhoneOSNew=2&Index=<offset>`
  免 Token/UserID/DeviceID（实测去掉一致）。
- 返回 `List`：资讯流条目数组，每条 `{ID, Time(秒级时间戳), Type, Content, StockStr, Param0, URL}`。
  **`Type=70` 且 `Param0` 含 `ZDTJ_info` 的那条 = 当日收盘播报**，`Param0` 形如：
  `{"ZDTJ":1,"ZDTJ_info":{...21档+涨跌停+家数...},"LNT":0,"LNT_info":[]}`
- `ZDTJ_info` 键位与 `zhangfu_detail.info` / `market_zdtj.info` **完全同口径**：

| 键 | 含义 |
|---|---|
| `1`~`10` | 上涨各档家数（不含涨停；推定 1=0~1%、10=9~10%） |
| `0` | 平盘家数 |
| `-1`~`-10` | 下跌各档家数（不含跌停） |
| `ZT` / `DT` | 涨停 / 跌停家数（含 ST） |
| `SJZT` / `SJDT` | 实际涨停 / 实际跌停（除 ST） |
| `SZJS` / `XDJS` | 上涨 / 下跌家数 |

- **自洽校验**（脚本自动做）：`sum(1..10)+ZT == SZJS` 且 `sum(-1..-10)+DT == XDJS`
  —— 12-11 / 12-14 均成立。
- **页面口径 4 档（2026-12-14 用户核对 App 页面后确认）**：App 页面上不显示 21 档，
  只显示 **4 档**：`1-3` / `4-7` / `8-10` / `0`（`0` = 平盘档）。即 10 个上涨档按
  **3+4+3** 折叠成三档，加平盘共四档；下跌侧同理镜像（`-1~-3` / `-4~-7` / `-8~-10`）。
  脚本已按此折叠输出，字段名 `涨1-3档 / 涨4-7档 / 涨8-10档 / 平盘档` 与
  `跌1-3档 / 跌4-7档 / 跌8-10档`，且**折叠后仍守恒**（三档合计 + 涨停 = 上涨家数）。
  12-14 实测：涨1-3 `3180` / 涨4-7 `456` / 涨8-10 `56` / 平盘 `162`；
  跌1-3 `1453` / 跌4-7 `183` / 跌8-10 `22`。
  ⚠️ 档名里的 `1-3` 读作「第 1~3 档」已确定；换算成百分比的边界仍为推定
  （1 档 = 0~1%、10 档 = 9~10%），未在 App 上逐档点验。

- **档位粒度已实证（2026-12-14，用本地通达信全市场 5579 只日线复算）**：21 档是**等宽 1%**，
  `k` 档 = `(k-1)%~k%`、`-k` 档 = `-(k-1)%~-k%`，**不含涨停/跌停**（涨停 51、跌停 15 单列），
  `0` = 涨跌幅恰为 0 且有成交。逐档对照（KPL / 本地复算）：`1481/1513 1174/1178 525/525 220/220
  116/117 77/77 43/43 17/17 13/13 26/32`；踢掉 ±10%、±20% 封板后上涨档合计 **3692 / 3695**，
  平盘 **162 / 162 逐字相同**；残差 3~37 家来自北交所口径、除权、新股首日。
  ⇒ 页面 7 档对应实际幅度：**涨 0~3% / 3~7% / 7~10%**（下跌镜像）+ 平盘。
- **验证**：2026-12-14 扫描到的 42 个交易日里，官方 `zhangfu_detail` 已入库的
  **41 天全部逐字一致**（12-14 当日尚未入库，正是它补上的空档）。
- **时效**：每个交易日 1 条，时间 15:05~15:12（收盘后 5~12 分钟）。
  `zhangfu_detail` / `market_zdtj` 当天 19:00 仍可能 `errcode=1020`，本条已有数。
- **回溯窗口**：`Index` 翻页、每页 15 条；实测退到 Index≈960（约 65 页）覆盖
  **2026-10-16~12-14 共 42 个交易日**，更早翻不到（返回空）→ 更早请用 `zhangfu_detail`。
- ⚠️ 不是「按日期查」的接口：只能翻页按 `Time` 日期匹配。脚本 `mood_dist_row(date)`
  会逐页找、找到即停、超过窗口明确报错（不静默兜底），并把每天结果留档。

**CLI**：`python kpl_fetch.py dist`（最新）/ `--date 2026-12-11`（先查留档再翻页）/
`--scan 70`（一次扫全历史并留档）/ `--verify`（与 `zhangfu_detail` 逐字核对）。
留档 `data/mood_archive/dist_YYYYMMDD.csv`（每交易日一份）。

---

## 17. 新增接口清单（2026-12-15，GitHub 两份文档合并，共 63 个）

**来源**：用户分享 `zensu357/KPL-post`（66 接口，仅请求参数）与 `LowellLee/kpl`（50 个返回示例带字段注释）。
合并去重、剔除已有后 63 个，已全部注册进 `APIS`，`kpl_fetch.py call <键名> [--param K=V]` 可调。
参数名/域名经实测（`_cache/kpl_repos_20261215/probe_*.py`）；**服务端不校验 apiv**，统一用 w50/6.5.30.0。
新增 host：`article`=apparticle.kaipanla.com、`hq0`=apphq.kaipanla.com（旧域 longhuvip 同前缀可回退）。

### 17.1 打分卡相关——已实测字段（优先用）

**`stock_range` 全市场个股涨幅榜（GetInterviewsByDateStock @ StockLineData @ l2）** — ★打分卡②「全市场7%以上家数按题材排名」的**严格数据源**（2026-12-15 实测坐实，取代 sector_stocks）
- 参数：`DStart`+`DEnd`(YYYY-MM-DD，当日可取) + `Type=2`(全市场，0/1返空) + `Order=0`升序/`1`、`2`降序 + `Index=0` + `st=6000`(一次拿全5578只)。
- 返回 `List` 每行 15 列：**`[0]代码 [1]名称 [2]股价 [3]涨幅% [10]题材串(顿号分隔,多题材) [12]资金标签(游资/基金/空) [14]主力净额`**（涨幅列=3，已用腾讯行情逐只核对5只全吻合；[5][6]为资金流、[7]换手、[8]成交额、[9]总市值，口径未逐位坐实）。
- **打分卡②口径**：遍历 List 取涨幅列3≥7%的个股，按题材串列10顿号拆分计数（一只多题材各计1），跨题材降序排名＝「板块间7%以上家数排名」。12-14 实测全市场≥7%共108只：机器人概念21(第1)、汽车类/汽车零部件各10、绿色电力9、智能电网9、算力8、DeepSeek5、酿酒0。
- 优势：全市场一次拿全、无 sector_stocks 的 st=60 上限/Index 滑动滚动坑、当日(l2实时)可取不受 his 1020 影响。此前"无独立个股涨幅榜"的判断已作废。

**`sector_stocks` 板块成分股（ZhiShuStockList_W8 @ ZhiShuRanking @ his）** — （旧候选，②已改用 `stock_range`）打分卡②「板块内涨幅≥7%家数」
- 参数：`PlateID`(必填) + `Date`(YYYY-MM-DD 真回溯) + `st=1000` + `Type=1` + `RStart=0925` `REnd=1500`。
- 返回 `list` 每行 40+ 列：**`[0]代码 [1]名称 [4]题材串 [5]股价 [6]涨幅% [10]? [14]换手 …`**（2026-12-15 用本地日线逐只核对坐实：600410 列6=-7.34、600519 列6=-0.14、000888 列6=4.3 精确吻合；文档示例「列5=涨幅」实为股价，旧稿坑已纠正）。`Order=1` 默认 / `Type=-4` 按涨幅排。
- ⚠️ 翻页坑：`st` 上限约60（st=1000/5000 反回10行）；`Index` 是**滑动窗口起点非页码**，按 st 步长跳会滚动重复（机器人拉到540只仍在滚），**取单板块全量不可靠**——第②项「板块内涨幅≥7%家数」用此接口不算严格，改用破板/涨停口径。
- 这是全量成分股（非仅涨停股）。

**`limit_review` 涨停复盘（GetPlateInfo_w38 @ DailyLimitResumption @ l2，hq 域亦通）** — 打分卡④板块炸板率/①涨停家数
- 无必填参数（默认当日）；返回 `nums{ZT涨停, DT跌停, ZBL炸板率, yestRase昨涨停表现, SZJS, XDJS}`。
- 当日 his 未入库时 `list` 可能为空但 `nums` 有值；历史日按 `Date` 回溯（实测已通）。

**`limit_reason_his` 涨停原因按板块（GetPlateInfo_w38 @ HisLimitResumption @ his）** — 打分卡①涨停家数+题材归属
- 参数 `Date`(必填回溯) + `st=1000`。返回 `nums` 同上 + `list`，每项 `{ZSCode板块码, ZSName板块名, StockList[[代码,名称,...,涨停时间,封单,"首板",连板数,题材串,...]]}`。
- 实测 12-14：`list` 12 个板块，电力(801120)等，字段与文档示例一致。

**`his_daban_list` 历史打板列表（HisDaBanList @ HisHomeDingPan @ his，用户抓包）** — 触板/炸板明细
- 参数 `Day` + `Type=4` + `st`(≤总数，实测 42 只时 st=50 拿全、st≥100 反回 0) + `Index`(滑动窗口起点、非页码)。
- 返回 `list` 每行 34 列：`[0]代码 [1]名称 [4]当日涨幅% [6/7]触板时间戳 [11]题材串 [14/29]涨幅`。
- 当日（his 域）1020 未入库，仅历史日可查。

**`daily_limit_index` 涨停天梯指数（DailyLimitIndex @ HisHomeDingPan @ his，wolfjkd 文档）** — 各连板层级家数，盘中可取备用源
- 参数 `Day`(YYYY-MM-DD 历史日) 或 `Date`。返回 `info=[首板, 2板, 3板, 4板, ≥5板]` 各层级股票家数。
- 12-14 实测 `[35,10,3,1,1]`，与 `zt_tianti` 梯队各层长度逐项吻合（6连板西安饮食归≥5板档）。
- ⚠️ **历史回溯必须用 his 域**；hq/l2 域 `HomeDingPan` 即使传历史 Day 也只返当日实时快照（12-14 传 hq 返 `[34,5,1,0,0]`=当日非历史）。his 域盘中可取、不受反爬占位串"longhuvip.com"影响，是 `zt_tianti` 的盘中备用源。
- 与 `zt_tianti` 分工：本接口只给层级家数（快、盘中可取），`zt_tianti` 给完整的梯队个股+题材（详细、his）。

**`broken_stocks` 破板个股（DailyLimitPerformance2 @ HisHomeDingPan @ his，wolfjkd 文档）** — ★打分卡④「板块炸板率」严格数据源
- 参数 `Day`(YYYY-MM-DD 历史日) + `PidType`(1首板/2二板/3三板/4四板) + `Type=5` + `st=50`。
- ⚠️ 两大坑（2026-12-15 实测）：①**必带 PidType**，缺则 errcode=1020；②**必带 st=50**，否则 `info[0]` 只返 9 条（`info[1]`=该层真实总数），漏数。
- 返回 `info=[股票列表, 该层总数]`，每行 `[0]代码 [1]名称 [4]价格 [5]涨幅% [6]题材串(顿号) [10]成交额(万元) [11]主力净额 [14]振幅`。
- 一次只给一个连板层级，**四级各调一次拼全**：全市场 77 只=35+32+8+2。便捷方法 `KPLClient.broken_stocks_all(date)` 自动逐层抓+按代码去重+展平成行。
- 打分卡④口径：按题材串列6拆分统计破板数，炸板率=破板/(封板+破板)。12-14 实测机器人概念破板14只→14/(8+14)=63.6%(炸板居首,0分)、DeepSeek1只→16.7%(2分)、酿酒0。与文章示范机器人④=0 精确吻合。
- 当日 his 未入库报 1020（HisHomeDingPan 通病），历史日正常。

**`money_effect` / `money_effect_detail` 赚钱效应（GetMoneyDate / GetMoneyDetail @ Emotion @ his）**
- `money_effect`：`st=30&index=0` → `ZY[{CGL, YLL, Day}]`（收益率/？/日期序列）。
- `money_effect_detail`：`Day` → `Detail{-5..5, num}`（分档明细）。官方口径待与 ima 打分卡对齐。

### 17.2 其余 58 个（注册可调用，字段按需坐实）

| 键名 | 用途 | host | a / c | 关键参数 |
|---|---|---|---|---|
| `most_strong` | 最强风口 | hq | GetFengKListBest/StockFengKData | Time |
| `tomorrow_hot` / `tomorrow_hot_search` | 明天炒什么列表/搜索 | lhb | InfoList·SearchTopic/Topic | st |
| `news_top` / `news_list` | 快讯头条/重要/全部/AI | article | GetTopList·GetList/PCNewsFlash | st,Type |
| `live_zhibo` / `live_point` | 大盘直播/图标注 | hq0 | ZhiBoContent·GetPoint/ConceptionPoint | Day |
| `market_amt_trend` | 量能趋势历史（Type 分市场） | his | MarketSCLNKLine/HisHomeDingPan | Date,Type |
| `weight_perf_list` / `sharp_withdrawal_list` | 权重表现/大幅回撤（新版 action） | hq | WeightPerformanceList·SharpWithdrawalList/HomeDingPan | Day |
| `pohan_rate_today` / `pohan_rate_hist` | 涨停破板率当日/历史 | hq/his | ZhangTingPoBan | Day |
| `perf_trend` / `perf_vol` | 昨表现分时/成交量 | hq | GetTrendIncremental·GetVolTurIncremental/ZhiShuL2Data | StockID,Day |
| `pmsl_kqxy` | 大面股（ FuPanLa 版） | his | GetPMSL_KQXY/FuPanLa | Date |
| `lhb_dongxiang` | 龙虎榜动向 | hq | GetYTFP_LHBDX/FuPanLa | Day |
| `limit_reason_search` | 涨停原因搜索 | his | ZTFPSearch_W15/HisLimitResumption | st |
| `theme_info` / `theme_search` | 题材库详情/搜索 | lhb | InfoGet·InfoSearch/Theme | — |
| `spot_up_rank` / `spot_group` / `spot_all` | 商品现货涨价榜/分类/精选 | article/hq | GetInfo·XianHuo_Group·AllXianHuo | st |
| `inst_holding` | 机构增仓 | his | GGList_JGCC/ZhuLiChiCang | Type,IsBX |
| `newhigh_pie` / `newhigh_list` / `newhigh_trend` | 百日新高饼图/按板块个股/趋势 | hq/his | GroupCount_w28·GroupStock_W28·GetDayNewHigh_W28/StockNewHigh | Day,Type |
| `hdy_hot` / `hdy_search` | 互动易热搜/搜索 | article | GetHotSearch·GetSearchData/InteractData | st |
| `lhb_subscribe` | 龙虎榜订阅 | lhb | GetDay/UserBusiness | — |
| `company_notice` / `notice_content` / `announcement_detail` | 新闻/公告/研报+详情 | his | GetList·GetContentNew/CompanyNotice·GGDetail/AnnouncementList | st,Type,ID |
| `global_quote` / `global_index` | 全球行情/指数（早盘外盘备用） | hq | GlobalCommon·AllGlobaIndex/GlobalIndex | — |
| `stock_premium` / `stock_msgbar` / `stock_realtime` | 个股溢价基因/消息速递/盯盘实时 | hq | GetStockPanKou_Narrow·MessageBarInfo·StockDPRealData | StockID |
| `f10_concept` / `f10_company` / `f10_valuation` / `f10_indicators` | F10 概念/资料/估值/指标 | article | GetConceptJXBKw23·GetCompanyInfo·GetValuation·GetMainIndicators/StockF10Basic | StockID |
| `f10_holder` / `holder_change` | F10 股本股东/股东变更 | his/lhb | GetGuDong·GuDongRenShu/YiDianCangWei | StockID |
| `stock_limit_reason_his` / `stock_limit_reason_today` | 个股涨停原因历史/当日 | his/hq0 | GetDayZhangTing/HisLimitResumption·GetKLineZhangTing/StockLineData | StockID |
| `sector_ranking` | 板块排名（实时/历史） | hq | RealRankingInfo/ZhiShuRanking | st,Order,Date |
| `morning_bidding` / `stock_bid` | 竞价委买列表/个股竞价 | hq | MorningBiddingList/HomeDingPan·GetStockBid/StockL2Data | st,StockID |
| `main_monitor` / `weituo` / `stock_pankou5` | 主力监控/委托档/盘口五档 | hq | GetMainMonitor_w30·GetWeiTuo_W14·GetStockPanKou | StockID |
| `stock_kline` / `stock_trend_temp` | 个股日K/实时涨幅分时 | his/hq | GetKLineDay_W14/StockLineData·GetStockTrendIncremental/StockL2Data | StockID |
| `bkjj` / `bkjj_stock` | 板块竞价异动/异动板块个股 | hq | GetBKJJ_W36·GetBKJJBL/StockBidYiDong | Day,StockID |
| `sector_range` / `stock_range` | 板块区间统计 / ★全市场个股涨幅榜(打分卡②) | l2 | GetInterviewsByDateZS·GetInterviewsByDateStock/StockLineData | DStart,DEnd,Type=2,Order,st=6000 |

**通用提醒**：his 域接口当日未入库报 1020 属正常（收盘后 1~3h 写入）；article/hq0/l2 域多为当日实时。
大部分接口免 token 也能通（`global_index` 已确认免 token），注册时 auth=Y 的是按抓包原样带 Token，带上也无害。
字段逐位坐实见 `_cache/kpl_repos_20261215/Lowelllee_tables.md`（LowellLee 的 50 个返回示例带注释）。

## 18. 2026-12-21 新增四接口（GitHub jinhao2003/kaipanla-crawler 199★）

**来源**：用户 GitHub 连通后搜到 `jinhao2003/kaipanla-crawler`（199★，199KB 单文件爬虫，API_REFERENCE.md）。
其底层 28 个 action 大半已在 §0.1/§17，挑出 4 个我们确实没有的，用已迁移的 `kaipanla.com` 四子域实测，
2026-12-18 快照全部 `errcode=0`。源码在 `_cache/kpl_repos_20261221/`（`kj.py`）。

### 18.1 `ytfp_bkhx` 板块涨停核心（GetYTFP_BKHX @ FuPanLa @ hq）

按题材分组的涨停梯队核心，比 `zt_tianti`（纯连板梯队）多一层"题材→核心个股"聚合，适合看"哪些题材有梯队、谁是龙头"。
- 参数：无必填。不传 `Date` 取最近交易日快照；历史走 `his` 域 + `Date=YYYY-MM-DD`（github 源码做法）。
- 返回 `List[]`：`{ZSCode题材码, ZSName题材名, Count核心数, TD[]}`；`TD[]={TDType, Stock[]}`；
  `Stock[]={StockID, StockName, Tips}`。
- `TDType` 分层：0=龙头/最高板、1=跟风、2=更多。12-18 实测海南(801115) Count=9，TDType0=海马汽车(5天3板)；
  数字经济(801584) Count=5，TDType0=电子城(7天4板)。
- 与 `zt_tianti` 关系：互补不重复——本接口给"题材维度核心梯队"，天梯给"全市场连板层级明细"。

### 18.2 `ytfp_sctd` 市场梯队（GetYTFP_SCTD @ FuPanLa @ hq）

按身位档分组的连板个股，比 `daily_limit_index`（只给各层家数）多了个股名单，"市场最高身位"一目了然。
- 参数：无必填。不传 `Date` 取最近交易日；历史走 `his` 域 + `Date`。
- 返回 `List[]`：`{Tip身位档, Stocks[]}`；`Stocks[]={StockID, Name, Tips}`。
- `Tip`=0/1/2/3 逐档递降，Tip0=市场最高身位。12-18 实测 Tip0：电子城(7天4板)、海马汽车(5天3板)、
  诚邦股份(4天2板)；Tip1：海汽集团/海南发展/凯撒旅业；Tip2：海能达/茂硕电源/粤宏远A；Tip3：汇源通信。
- 与 `daily_limit_index`/`zt_tianti` 关系：本接口给"跨题材的市场身位梯队"，另两个分别给层级家数/题材明细。

### 18.3 `etf_ranking` ETF 涨幅榜（ETFStockRanking @ NewStockRanking @ hq）

我们此前**完全没有 ETF 抓取**，这是新品类。当日实时 + 历史 Date 通吃，分页。
- 参数：`Order=1` 涨幅降序、`st=30` 每页条数、`Index=0/30/...` 页起点、`Type=1`、`PidType=0`、`Filtration=0`；
  历史传 `Date=YYYY-MM-DD`。总数看返回 `Count`。
- 返回 `info[]`（21 列）、`Count` 总数、`Date`。**前 4 列已坐实**：`[0]代码 [1]名称 [2]最新价 [3]涨幅%`；
  12-18 实测 info[0]=159899 软件ETF招商 0.685 +7.54%。第 4 列起（成交额/换手/资金流等）待坐实，不要自行赋义。
- 全量抓法：`Index` 按 `st` 步长翻页直到取满 `Count`（github 源码 `get_all_etf_ranking`）。

### 18.4 `limit_num` 实时涨跌停家数（MarketStockZDNum @ HomeDingPan @ hq）

去 ST 的**实际封板**家数，比 `mood_limits`（含ST）更贴近"真实涨停/跌停"，可作第三核对源。
- 参数：无。服务端忽略日期，只回最近交易日快照、不可回溯。
- 返回 `info={SJZT, SJDT}`（字符串数字）。12-21 当日实时 `SJZT='86'`、`SJDT='10'`。
  ⚠️ 本接口忽略日期、只回**调用当天实时快照**：12-21 测试传 `Date=12-18` 仍返当日 86/10
  （用户 12-21 确认当天涨停=86）。**不可当历史快照**，也不可与历史日 his 接口
  （如 `zhangfu_detail`）同名数跨日对比口径——日期不同无可比性。
- 与 `mood_limits`/`market_zdtj` 关系：本接口只给 2 个数、免 token、只当日；另两个给多档分布/含ST口径，按场景选用。

**通用提醒**：这 4 个都是 hq 域、服务端忽略或只认最近交易日，`Date` 传历史日要走 his 域（bkhx/sctd 已验证，etf_ranking 历史参数 github 源码带 Date 但需按需复核）。
命令：`kpl_fetch.py call ytfp_bkhx` / `call ytfp_sctd` / `call etf_ranking --param Order=1 --param st=30` / `call limit_num`。
