#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开盘啦（KPL / kaipanla.com，旧域 longhuvip.com 可回退）App 数据接口客户端。

零第三方依赖，只用 Python 标准库（urllib / gzip / json）。
凭据不写在代码里：从 --config 指定的 JSON 或环境变量读取。

    KPL_DEVICE_ID / KPL_TOKEN / KPL_USER_ID / KPL_VERSION / KPL_CONFIG

接口清单与字段字典见 ../references/api.md
"""

from __future__ import annotations

import gzip
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

__all__ = ["KPLClient", "KPLApiError", "load_config", "config_from_legacy", "APIS",
           "DEFAULT_HOSTS", "LEGACY_HOSTS", "NODE_DISCOVERY_URL", "LEGACY_NODE_DISCOVERY_URL"]

# 主域统一为 kaipanla.com（2026-12-05 起）。
# 用户抓包发现 App 现网请求主域已切到 kaipanla.com，推测 longhuvip.com 将逐步废弃。
# 逐接口实测（probe_domain_migration.py，8/8 通过）：严格「只替换主域」，子域前缀/路径/参数
# 一概不变，新旧域名返回的 errcode、业务字段结构、业务值摘要（去时间戳后）逐字节一致；
# DNS 也解析到同一批 IP。故默认全量迁移，longhuvip.com 降级为兼容回退。
DEFAULT_HOSTS = {
    "hq": "https://apphwhq.kaipanla.com/w1/api/index.php",
    "lhb": "https://applhb.kaipanla.com/w1/api/index.php",
    "l2": "https://apphwshhq.kaipanla.com/w1/api/index.php",
    # 「板块历史」专用域名：a/c 与当日 plate_info 完全相同，但只有这个域名上 Date 参数
    # 才真正生效（可回溯历史）。详见 references/api.md §9、field-audit.md §1.1。
    # 之前 207 次盲猜全在 longhuvip.com 三个域上试，方向就错了，也非 w47 长连接。
    "his": "https://apphis.kaipanla.com/w1/api/index.php",
    # 2026-12-15 用户分享的两个 GitHub 接口文档新增子域：
    #   article=apparticle（快讯/新闻/研报/F10/互动易）、hq0=apphq（短线精灵/个股涨停原因/大盘直播）
    #   实测两域在 kaipanla.com 下均正常返回（见 _cache/kpl_repos_20261215/probe_rest_apis.py）
    "article": "https://apparticle.kaipanla.com/w1/api/index.php",
    "hq0": "https://apphq.kaipanla.com/w1/api/index.php",
}

# 旧主域回退：设 KPL_LEGACY_DOMAIN=1 / 配置 "legacy_domain": true / CLI --legacy-domain 即启用。
# 四个子域在旧主域下同样存在（apphis.longhuvip.com 实测解析到与 kaipanla.com 相同的 IP）。
LEGACY_HOSTS = {
    "hq": "https://apphwhq.longhuvip.com/w1/api/index.php",
    "lhb": "https://applhb.longhuvip.com/w1/api/index.php",
    "l2": "https://apphwshhq.longhuvip.com/w1/api/index.php",
    "his": "https://apphis.longhuvip.com/w1/api/index.php",
    "article": "https://apparticle.longhuvip.com/w1/api/index.php",
    "hq0": "https://apphq.longhuvip.com/w1/api/index.php",
}

DEFAULT_UA = (
    "Dalvik/2.1.0 (Linux; U; Android 9; V1938CT "
    "Build/PQ3A.190605.10231804)"
)

# 行情节点发现（公开接口，不涉及认证）。节点 IP 动态轮换，禁止写死。
# 见 references/socket-protocol.md §2、references/api.md §8
NODE_DISCOVERY_URL = "https://getsockip.kaipanla.com/getIPList"
LEGACY_NODE_DISCOVERY_URL = "https://getsockip.longhuvip.com/getIPList"

# name -> (host_key, a, c, apiv, extra_static_params, needs_auth)
# extra_static_params 中的值若以 "@" 开头，表示从 config 里取同名键。
APIS: Dict[str, Dict[str, Any]] = {
    "plate_info": {
        "desc": "板块全景/强度排名（GetPlate_Info_QJ）",
        "host": "hq", "a": "GetPlate_Info_QJ", "c": "ZhiShuRanking",
        "apiv": "w40", "auth": False, "legacy_ver": True,
        "required": ["PlateID"],
        "optional": ["Date"],
        "result": ["Date", "List"],
    },
    # 2026-12-05 用户手动抓包命中：App「行情 → 板块 → 历史」页走独立子域 apphis.kaipanla.com。
    # a/c 与当日 plate_info 一致，但 Date 在这里真正生效；实测无需 Token/UserID/DeviceID
    # （去掉或乱写都返回 errcode=0），极简参数 a/c/apiv/Date/PlateID 即可。
    # RStart/REnd 是盘中时间区间 HHMM（留空=全天 0925~1500），可切任意时段。
    # 非交易日/未来/超出该板块历史范围：errcode=1020 或 List=[]，由调用方跳过。
    "plate_history": {
        "desc": "板块历史全景/强度（GetPlate_Info_QJ @ apphis 历史域名，Date 生效）",
        "host": "his", "a": "GetPlate_Info_QJ", "c": "ZhiShuRanking",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["PlateID", "Date"],
        "optional": ["RStart", "REnd"],
        "result": ["Date", "List", "Min", "Max", "MinDay"],
    },
    "plate_pankou": {
        "desc": "板块盘口 L2（GetPanKou）",
        "host": "l2", "a": "GetPanKou", "c": "ZhiShuL2Data",
        "apiv": "w44", "auth": True, "legacy_ver": False,
        "required": ["StockID"],
        "optional": [],
        "result": ["pankou"],
    },
    "parent_plate": {
        "desc": "查板块的上级板块（GetParentPlateCode）",
        "host": "hq", "a": "GetParentPlateCode", "c": "ZhiShuL2Data",
        "apiv": "w40", "auth": False, "legacy_ver": True,
        "required": ["StockID"],
        "optional": [],
        "result": ["ParentPlateCode"],
    },
    "son_plate": {
        "desc": "查板块的下级子板块（SonPlate_Info）",
        "host": "hq", "a": "SonPlate_Info", "c": "ZhiShuRanking",
        "apiv": "w40", "auth": False, "legacy_ver": True,
        "required": ["PlateID"],
        "optional": [],
        "result": ["List"],
    },
    "stock_plates": {
        "desc": "个股所属题材/板块（GetFeaturedSection）",
        "host": "hq", "a": "GetFeaturedSection", "c": "StockL2Data",
        "apiv": "w40", "auth": False, "legacy_ver": True,
        "required": ["StockID"],
        "optional": [],
        "result": ["info"],
    },
    "stock_lhb_dates": {
        "desc": "个股上榜龙虎榜的日期列表（GetNewOneStockInfo）",
        "host": "lhb", "a": "GetNewOneStockInfo", "c": "Stock",
        "apiv": "w44", "auth": True, "legacy_ver": False,
        "required": ["StockID"],
        "optional": ["Time", "Type"],
        "result": ["OnTimeList"],
    },
    "lhb_list": {
        "desc": "龙虎榜股票清单（GetStockList）",
        "host": "lhb", "a": "GetStockList", "c": "LongHuBang",
        "apiv": "w44", "auth": True, "legacy_ver": False,
        "required": [],
        "optional": ["index", "st"],
        "result": ["Time", "list"],
    },
    # ---------- 2026-12-05 整合自 D:/QClaw/stock/fetch_*.py ----------
    # 6 个「历史首页盯盘」系列接口，同走 his 子域（apphis.kaipanla.com）、w44 + 登录态。
    # 原脚本混用 GET/POST 与 iOS UA；实测统一 POST + 本 skill 的 Android UA 全部可用（6/6）。
    # Day/Date 均实测可回溯历史（12-03 vs 12-04 响应摘要互异，5/5），不是回显。
    "index_data": {
        "desc": "指数历史行情（GetZsReal，上证/深证/创业板/科创50）",
        "host": "his", "a": "GetZsReal", "c": "StockL2History",
        "apiv": "w44", "auth": True, "legacy_ver": False,
        "required": ["Day"], "optional": [], "result": ["StockList"],
    },
    "market_capacity": {
        "desc": "市场量能（MarketCapacity，汇总 + 241 点分时）",
        "host": "his", "a": "MarketCapacity", "c": "HisHomeDingPan",
        "apiv": "w44", "auth": True, "legacy_ver": False,
        "required": ["Date"], "optional": ["Type"], "result": ["info"],
    },
    # 2026-12-08 用户再次抓包复查（a=ChangeStatistics/c=HisHomeDingPan/Index=0/st=1000）：
    #   ✅ 已收录、参数默认值一致。重要事实：
    #   ① 虽是 apphis+HisHomeDingPan，但**当日就有值**（12-08 21:45 实测首行 Day=2026-12-08），
    #      是 his 域里「不等入库」的例外，赚钱效应的 情绪强度/涨停家数/连板高度/大幅回撤 可当日取；
    #   ② st=1000 一次回 1000 个交易日（末位 2022-10-26），批量补历史不必逐日循环；
    #   ③ 抓包 apiv=w50，与本 spec 的 w44 实测**返回逐字一致**（1000 条相同），故不改；
    #   ④ tip 原文坐实 strong 阈值 75 高 / 25 低；ztjs 为**去 ST** 口径（12-07=51 而复盘表含 ST=53）。
    "market_sentiment": {
        "desc": "市场情绪历史序列（ChangeStatistics，一次最多 1000 个交易日，含当日）",
        "host": "his", "a": "ChangeStatistics", "c": "HisHomeDingPan",
        "apiv": "w44", "auth": True, "legacy_ver": False,
        "required": [], "optional": ["Index", "st"],
        "result": ["info", "tip"],
    },
    "weight_perf": {
        "desc": "权重板块表现（WeightPerformance，上涨/下跌板块及领涨领跌股）",
        "host": "his", "a": "WeightPerformance", "c": "HisHomeDingPan",
        "apiv": "w44", "auth": True, "legacy_ver": False,
        "required": ["Day"], "optional": [], "result": ["info"],
    },
    "zhangfu_detail": {
        "desc": "涨跌幅分布/涨跌停家数（HisZhangFuDetail）",
        "host": "his", "a": "HisZhangFuDetail", "c": "HisHomeDingPan",
        "apiv": "w44", "auth": True, "legacy_ver": False,
        "required": ["Day"], "optional": [], "result": ["info"],
    },
    # 2026-12-14 用户抓包升级到新版参数族 w50/6.5.30.0/Is_New=1。
    # ⚠️ 新版 info 从老版 12 元素（11 指标+描述）变为 14 元素（13 指标+描述）：
    #    家数从「一板/二板/三板/高度板」4 项拆为「一板/二板/三板/四板/五板+」5 项（第3位后插入）；
    #    晋级率从 3 项（连板/二板/三板）扩为 4 项（+四板晋级率，第7位后插入）；
    #    其余炸板率/昨三项表现整体后移 2 位。
    #    为保证下游（profit.py 读 info[4]/[7]/[8]、_emotion_fetch_day 读 info[0..8]、
    #    data-mapping.md 文档索引）零回归，call() 内对 info 做归一化：13→11 指标，
    #    新版原始 14 元素另存 data["info_v2"]（含四板/五板细分）供按需取用。
    #    逐位验证 12-08~12-11 四日：家数（高度板=四板+五板+）、连板/二板晋级率、炸板率、
    #    昨三项表现均与老版逐字一致。⚠️ 唯一例外「三板晋级率」口径变了：老版=今日高度板/
    #    昨日(三板+高度板)合并档（12-11=16.67%），新版拆为三板→四板(0%)/四板→五板(50%)两档，
    #    无法反推还原；折叠取新版三板→四板，两档原值都在 info_v2。复盘正文只用连板晋级率
    #    (info[4])，不受影响；文档索引已标注此差异。
    "zt_expression": {
        "desc": "涨停表现（ZhangTingExpression，连板晋级率/炸板率/昨日表现）",
        "host": "his", "a": "ZhangTingExpression", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["Day"], "optional": ["Is_New"], "result": ["info"],
    },
    # ---------- 2026-12-05 用户抓包命中：市场动向→涨停天梯 ----------
    # 第三个 controller（FuPanLa，前两个为 ZhiShuRanking / HisHomeDingPan / StockL2History）。
    # apiv=w50、VerSion=6.5.30.0、PhoneOSNew=2，同 plate_history 的新版参数族。
    # 走 his 子域（apphis.kaipanla.com）；实测 Date 真回溯（12-02/03/04 股票数 86/89/37、题材 12/11/8 互异）。
    # 实测 Token/UserID/DeviceID 全部可省（极简 a/c/apiv/Date 即 errcode=0），apiv=w44 亦可通，按抓包原样用 w50。
    # 返回 StockList（按连板梯队分组的股票，每行 15 列）+ ZhuShuList（题材汇总，每行 5 列）。
    "zt_tianti": {
        "desc": "涨停天梯（GetZhangTingTianTi_W47，按连板梯队分组 + 题材汇总）",
        "host": "his", "a": "GetZhangTingTianTi_W47", "c": "FuPanLa",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["Date"], "optional": [],
        "result": ["StockList", "ZhuShuList", "Date"],
    },
    # 2026-12-08 用户抓包命中「涨跌统计」（MarketZDTJ）。抓包为 POST（form-urlencoded），
    # his 子域 + w50 + VerSion=6.5.30.0 + Is_New=1，**Date 参数真回溯**（注意是 Date 不是 Day）。
    # 与已收录 zhangfu_detail(HisZhangFuDetail) 是**两个不同接口**：本接口多 ±11 档（20cm涨跌停）、
    # 无量能/情绪字段(qscln/szln/sign)，且 -10 档数值不同(12-07: 本接口29 vs zhangfu_detail 73)。
    # 返回 info 31 键：-11..11 各档家数(字符串) + ZT/STZT/SJZT/DT/STDT/SJDT/SZJS/XDJS。
    "market_zdtj": {
        "desc": "涨跌统计（MarketZDTJ，涨跌家数/涨跌停/涨跌幅分档，含±11档）",
        "host": "his", "a": "MarketZDTJ", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["Date"], "optional": ["Is_New"],
        "result": ["info", "date", "time"],
    },
    # 2026-12-08 用户抓包命中「涨停/封板对比」（HisDaBanHeadInfo，页面疑「打板情绪/封板情况」）。
    # his 子域 + w50 + VerSion=6.5.30.0 + PhoneOSNew=2（抓包原样），Day 真回溯，需 Token。
    # ⚠️ 当日 his 未入库报 1020（HisHomeDingPan 系列通病），历史日期正常。
    # 返回 nums 六指标（见下方 CN 映射）：t=当日（含ST，=MarketZDTJ ZT/DT）、l=上一交易日（去ST实际涨跌停，=SJZT/SJDT）。
    # 口径已坐实（用户 2026-12-08 确认 + 本地 MasterZDTJ 验证）：
    #   tZhangTing/tDieTing = 当日含ST涨停/跌停（12-07 53/46 = ZT/DT，非去ST的 SJZT/SJDT=51/42）；
    #   lZhangTing/lDieTing = 上一交易日去ST实际涨跌停（12-07查=37/58=12-04 SJZT/SJDT；12-04查=88/15=12-03 SJZT/SJDT）；
    #   tFengBan(封板率)=1−zt_expression.info[7](炸板率)，12-04 57.8125%↔42.1875% 精确吻合；lFengBan=上一交易日封板率。
    # ⚠️ t 含ST / l 去ST，两者口径不对称（接口本身如此），跨 t-l 比较需注意。是赚钱效应「封板率」的第二数据源。
    "daban_head": {
        "desc": "打板头信息/封板率对比（HisDaBanHeadInfo，当日与对照日涨停/跌停/封板率）",
        "host": "his", "a": "HisDaBanHeadInfo", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["Day"], "optional": [],
        "result": ["nums"],
    },
    # 2026-12-08 用户抓包命中「市场情绪标签汇总」（GetTabSummary）。
    # ⚠️ 全新 controller=HisMarketSentiment（非 HisHomeDingPan），且日期参数是小写 `date`——
    #   实测小写 date 可用，大写 Date/Day 一律 1020，勿改。his 子域 + w50/6.5.30.0，需 Token。
    #   当日 his 未入库报 1020（hq 主域也无，不触发回退），历史日期正常（date 真回溯）。
    # 返回三段：market{changePct 大盘涨跌%, predictVolume 量能(含北交所=market_capacity Type4口径),
    #   predictChange 量能变化率%}、sentiment{value 情绪值, sign 标签(冰点/不活跃…)}、
    #   boardStrength{count 板块强度数, drawbackNum 回撤数}。
    # 交叉验证：12-04 predictVolume=20403亿/predictChange=24.07%、12-07=15852亿/-22.3%，
    #   与 market_capacity Type=4（含北交所 app 口径）逐字一致 —— 再次印证 app 用含北交所口径。
    "tab_summary": {
        "desc": "市场情绪标签汇总（GetTabSummary，大盘涨跌/量能/情绪/板块强度一屏）",
        "host": "his", "a": "GetTabSummary", "c": "HisMarketSentiment",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["date"], "optional": [],
        "result": ["date", "market", "sentiment", "boardStrength"],
    },
    # 2026-12-08 用户抓包命中「急跌/大面股」（SharpWithdrawal）。抓包为 GET，实测 POST 业务值
    # 等价。his 子域 + w50 + VerSion=6.5.30.0 + Is_New=1（抓包原样，勿改成 w44/5.23），
    # Date/Day 真回溯（12-07 num=13、12-04 num=49，info 互异），需 Token。
    # ⚠️ 当日（如 12-08）his 尚未入库报 1020，属 HisHomeDingPan 系列通病，非参数问题。
    # 返回 info 每行 7 列：[代码, 名称, 当日涨跌幅%(已与本地日线核对), 当日回撤%(用户2026-12-08确认),
    #   当日收盘价(已核对), 标志位(恒0), 题材串]；num=急跌股总数，info 只给前 10 条。
    # 第3列当日回撤 = (收盘−当日最高)/当日最高 ×100，联合化学 12-07 (48.59−57.81)/57.81=-15.9488% 精确吻合。
    "sharp_withdrawal": {
        "desc": "急跌/大面股（SharpWithdrawal，昨日涨停today大跌个股+题材，按跌幅排序）",
        "host": "his", "a": "SharpWithdrawal", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["Day"], "optional": ["Is_New"],
        "result": ["info", "num", "date"],
    },
    # 2026-12-18 用户抓包命中「风向标-历史」（HisWeatherVane）：his域/HisHomeDingPan/w50/Day回溯。
    # 这是 home 当日实时 CWeatherVaneList.XD（SZ涨/XD跌各3只）的**历史对应接口**，
    #   实测 12-17 bottom=[华东重机/浙大网新/荣联科技]，与当日 home CWeatherVaneList.XD
    #   逐字一致（同源确认）；11-05~12-17 各日 Day 回显正确、errcode=0，历史全可回溯。
    # 返回 top/bottom 各 3 项，每项 [代码,名称,涨跌幅%,题材]；day=回显日期、ttag、errcode。
    # 亏钱结构脚本用 bottom（向下3只）看题材；至此风向标不再受"当日实时不可回溯"限制。
    "weather_vane_his": {
        "desc": "风向标历史（HisWeatherVane@HisHomeDingPan，top涨/bottom跌各3只带题材，Day回溯）",
        "host": "his", "a": "HisWeatherVane", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["Day"], "optional": [],
        "result": ["top", "bottom", "day", "ttag", "errcode"],
    },
    # 2026-12-08 用户抓包命中「情绪分时曲线-当日」（GetSentimentChart，mode=today）。
    # ⚠️ 与 five_days 是两套：本接口走 his 子域（apphis）+ controller=HisMarketSentiment +
    #   小写 `date` 参数（大写 Date/Day 一律 1020，同 GetTabSummary）+ mode=today，需 Token；
    #   w50/6.5.30.0/PhoneOSNew=2。历史日期正常回溯（date=12-07 抓包成功），当日 his 未入库报 1020。
    # 返回 points 为分钟级 [{time HHMM, value 字符串}]（0930~1500，241点），
    #   加 mode/date/current/highest/lowest/thresholds{active,frozen}/ttag。
    # ✅ 2026-12-08 用户页面核对坐实：points[].value / current / highest / lowest 就是页面
    #   「活跃股走势」的分钟值 + 收盘/最高/最低（12-07 收盘 -3.104335、最高 +0.444119@0936、
    #   最低 -3.882421@1436 与页面逐项吻合）。且 current 与 tab_summary.sentiment.value 逐字一致
    #   （12-03/04/07 三天全中）→「活跃股走势」与 tab 汇总的「情绪值」是同一指标的两个页面名。
    #   单位 %（tip 文案「盘中情绪>2%」坐实）。
    "sentiment_chart_today": {
        "desc": "情绪分时曲线-当日（GetSentimentChart@HisMarketSentiment，小写date+mode=today）",
        "host": "his", "a": "GetSentimentChart", "c": "HisMarketSentiment",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["date"], "optional": ["mode"],
        "result": ["mode", "date", "points", "current", "highest", "lowest", "thresholds", "ttag"],
    },
    # 2026-12-08 用户抓包命中「情绪分时曲线-近5日」（GetSentimentChart，mode=five_days）。
    # ⚠️ 与 today 是两套：本接口走 l2 子域（apphwshhq）+ controller=MarketSentiment（无 His 前缀）+
    #   **无日期参数**（five_days 固定返回最近 5 个交易日）+ mode=five_days，抓包带 Token；
    #   w50/6.5.30.0/PhoneOSNew=2。返回 days[] 每天 {date YYYYMMDD, points[], current}，
    #   顶层 highest/lowest 为 5 日全局、thresholds{active,frozen}/ttag。
    # 实测 today(date=12-07) 与 five_days 里 12-07 那天的 points/current 完全一致（current 皆
    #   -3.104335），可交叉印证分钟值同口径。⚠️ 但 highest/lowest 口径不同：today 是当日极值
    #   （12-07=0.444119/-3.882421），five_days 顶层是 5 日全局（2.913534/-3.944427）。
    # ✅ 同上已坐实为「活跃股走势」（分钟值/收盘=current，页面名称）。
    "sentiment_chart_five_days": {
        "desc": "情绪分时曲线-近5日（GetSentimentChart@MarketSentiment@l2，无日期+mode=five_days）",
        "host": "l2", "a": "GetSentimentChart", "c": "MarketSentiment",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["mode"],
        "result": ["mode", "days", "highest", "lowest", "thresholds", "ttag"],
    },
    # 2026-12-08 用户抓包命中「情绪提示文案」（GetSentimentTip）。走 l2 子域（apphwshhq）+
    #   controller=MarketSentiment（与 five_days 同）、无日期参数、w50/6.5.30.0、需 Token。
    # ⚠️ 价值：tip 文案「盘中情绪>2%代表短线活跃，<-1%代表冰点」+ activeThreshold=2 /
    #   frozenThreshold=-1 —— 直接把 §sentiment_chart 里标「待确认」的 thresholds.active/frozen
    #   坐实为「短线活跃阈值=2% / 冰点阈值=-1%」，且证明 value/current 单位是 %（盘中情绪）。
    #   这是 app 少有的「自带字段释义」接口，是坐实情绪曲线口径的关键证据。
    "sentiment_tip": {
        "desc": "情绪提示文案+阈值（GetSentimentTip@MarketSentiment@l2，坐实活跃/冰点阈值）",
        "host": "l2", "a": "GetSentimentTip", "c": "MarketSentiment",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": ["tip", "activeThreshold", "frozenThreshold", "ttag"],
    },
    # 2026-12-08 用户抓包（「不知啥意思，顺手抓了」）。a=L2DateShowHid / c=Admin，l2 域 + w50/6.5.30.0 +
    #   需 Token，无日期参数。返回的**全是客户端配置开关/文案/品种白名单，不含任何行情数值**：
    #   DC/ZM/MX/DL/KZ/TYDDC/TYDZM/CYBState/PH_AllState=0/1 开关（疑功能显隐，含义未确认）；
    #   Title/Title_Date、HKNotice/HKNoticeDate=历史数据起始日提示文案（20240328/20250618）；
    #   hiddleVolume=外盘品种代码白名单（黄金/白银/外汇/全球指数…）；ttag。
    # ⚠️ 字段含义用户明确不知、不拍板，全部原样保留标待确认。此接口对「当日实时取数/赚钱效应」无用，
    #   收录仅为抓包档案完整，不接入任何复盘逻辑。
    "l2_date_show_hid": {
        "desc": "客户端配置开关/数据起始日提示/品种白名单（L2DateShowHid@Admin@l2，无行情数据）",
        "host": "l2", "a": "L2DateShowHid", "c": "Admin",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": ["DC", "ZM", "MX", "DL", "KZ", "TYDDC", "TYDZM", "CYBState", "PH_AllState",
                   "Title", "Title_Date", "HKNotice", "HKNoticeDate", "hiddleVolume", "ttag"],
    },
    # 2026-12-08 用户抓包（最近一批最后一个）。a=ModuleVersatile / c=HomeDingPan（注意非 HisHomeDingPan），
    #   l2 域 + w50/6.5.30.0 + 需 Token，**无日期参数**，返回当日实时（抓包 day=2026-12-08）——
    #   正是「不等历史入库」的当日盯盘聚合通道。顶层 6 块（✅ 块名全称 2026-12-08 用户核对页面定名）：
    #   JJZTWM = 竞价涨停委买{list 每行[代码,名称,封单金额,涨停涨幅%], day, show, isHide}；
    #     第4列已坐实=round(昨收*1.1,2)/昨收-1（三票精确吻合），第3列已排除成交额、疑封单金额或竞价委买金额（未定）；
    #   PZLD   = 市场雷达{list 盘口提醒, num 总数}（status=封涨大减、content 含封单金额变化、LBstatus 连板、stockid）；
    #   WPQC   = 尾盘抢筹{Day,Time,State,List 脱敏股票+金额}（show=1）；
    #   JJYDBK = 竞价异动板块 / JJYDGG = 竞价异动个股 / JJYDGG2 = 竞价异动个股2
    #     —— 这三块**需积分开通权限，默认账号看不了**（当日 List=[] + isHide=1 属无权限，不是「今日无异动」）。
    # ⚠️ 字段含义：能从文案直读的（封涨大减/封单金额/连板/股票代码名称）记为证据，其余标待确认。
    "module_versatile": {
        "desc": "当日盯盘聚合（竞价涨停委买/市场雷达/尾盘抢筹，ModuleVersatile@HomeDingPan@l2，当日实时）",
        "host": "l2", "a": "ModuleVersatile", "c": "HomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": ["JJZTWM", "JJYDBK", "JJYDGG", "JJYDGG2", "PZLD", "WPQC", "time"],
    },
    # 2026-12-08 用户抓包：首页/复盘总览聚合（a=GetInfo / c=Index / apiv=w50 / l2 域 / 无日期参数）。
    # ⚠️ 这是「当日实时」的另一条主通道：一次返回 11 个模块（View=1,2,...,11 控制），
    #   其中 DaBanList 就是打板核心指标，与 his 域 daban_head / market_sentiment 交叉一致：
    #     tZhangTing=108（=market_sentiment.ztjs 当日 108）、lZhangTing=51（=12-07 去ST涨停）、
    #     tFengBan=81.203（当日封板率）、lFengBan=68.9189（=12-07 daban_head 同值）、
    #     tDieTing=4 / lDieTing=42、SZJS=5235 / XDJS=312（≈本地日线算的 5234/312）、ZHQD=84（=strong 84）。
    #   其余模块：BaceFaceList 板块涨幅榜、CWeatherVaneList 风向标(SZ涨/XD跌)、PHBList 复盘榜、
    #     ZQFKList 资金风口、PLZList 涨停/连板梯队、ZDJKList 涨停打开、WXHJList、TKGKList、
    #     ErBanList 二板、JJJYList、JJXTList、EBList、ZLSCList（当日多为空）。
    # ⚠️ 字段含义用户未逐项确认：能数值交叉验证的记 ✅，其余原样保留、中文名标「待确认」。
    "home_getinfo": {
        "desc": "首页/复盘总览聚合（GetInfo@Index@l2，11 模块，含当日打板核心指标，实时）",
        "host": "l2", "a": "GetInfo", "c": "Index",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["View"],
        "result": ["DaBanList", "BaceFaceList", "CWeatherVaneList", "PHBList",
                   "ZQFKList", "PLZList", "Day", "Time"],
    },
    # 2026-12-05 用户抓包命中「盘面梳理-盘面亮点」。抓包为 GET，但实测 POST 业务值
    # 逐字节等价（GET/POST/full/minimal 四路都 errcode=0、items 与标签分布一致），
    # 按 skill 惯例统一走 POST。免 Token、Date 真回溯（12-02/03/04 标签分布互异）。
    # st=条数上限（20→20条、5→5条、100→当日全部 52 条），默认给 100 尽量拿全。
    "pmsl_pmld": {
        "desc": "盘面亮点（GetPMSL_PMLD，标签+个股+描述，按时间排序）",
        "host": "his", "a": "GetPMSL_PMLD", "c": "FuPanLa",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["Date"], "optional": ["Index", "st"],
        "result": ["List", "date"],
    },
    # 2026-12-06 用户抓包命中：平均股价（通达信 880003，开盘啦代码 SH880003）分时。
    # a=GetZsTrend / c=StockL2Data / apiv=w50 / VerSion=6.5.30.0 / PhoneOSNew=2，
    # 走 l2 子域（apphwshhq）。实测 Token/UserID/DeviceID 全部可省（极简参数即 errcode=0）。
    # ⚠️ 关键限制：Date/Day/Time/date/StartDay 服务端一律忽略，his 历史域还报 1020——
    # 本接口只能取「最近交易日」当日分时，不支持指定日期回溯。要历史日K需另抓接口。
    # 返回 trend（241 点分时）+ preclose_px(昨收)/lprice(最新/收盘) / hprice(最高) /
    # day(数据日期 YYYYMMDD) / code / time / time2 / ttag。
    "zs_trend": {
        "desc": "平均股价分时（GetZsTrend，SH880003，241点+昨收/最新/最高，仅当日不可回溯）",
        "host": "l2", "a": "GetZsTrend", "c": "StockL2Data",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": ["trend", "preclose_px", "lprice", "hprice", "day", "code"],
    },
    # 2026-12-06 用户抓包命中（月线请求，实测 Type 可切全周期）：平均股价/任意指数K线。
    # a=GetZhiShuKLine / c=ZhiShuKLine / apiv=w50 / 走 his 子域（apphis），免 Token。
    # Type: d=日K / w=周K / m=月K / 5/30/60=分钟K；st=条数（默认99，st=2000 可取 2020-01 至今）。
    # 返回 x(日期 YYYYMMDD，分钟K为 YYYYMMDDHHMM) / y(每条 [开,收,高,低]) /
    # vol(成交量,股) / bal(成交额,元,=全市场量能,与 market_capacity.last 一致) /
    # Total / MinDay / RedisDate / Time / ttag。
    # ⚠️ Date/Day 入参被忽略（取最新 N 条）；要指定日 K 线在本地按 x 数组定位即可。
    "zs_kline": {
        "desc": "指数K线（GetZhiShuKLine，Type切日/周/月/分钟，历史序列可回溯，bal=成交额）",
        "host": "his", "a": "GetZhiShuKLine", "c": "ZhiShuKLine",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID", "Type", "st", "Index"],
        "result": ["x", "y", "vol", "bal", "Total", "MinDay"],
    },
    # 2026-12-08 22:37 用户抓包（POST applhb.kaipanla.com，a=InfoGR / c=Theme / apiv=w50）。
    # 返回 List{股票代码: [{ID, Name}]} + zdlist(代码数组，顺序同 List 键序) + errcode + t。
    # 12-08 实测：9 个标的全部挂同一个标签 ID=99818 / Name="重点监控"（含 1 只可转债 111012，
    # 故该名单跨股票+转债），标的当日涨跌互异（-9.19%~+6.06%），不是"今日异动榜"而是**标签/角标**。
    # ⚠️ Date/Day/date（含 YYYYMMDD/YYYY-MM-DD 两种写法）全部实测**不生效**，只回当前值 → 不可回溯。
    # ⚠️ 目前只见过 99818 一种标签，其他标签 ID 未知，故字段只做"原文直读"（Name 即标签名），不猜用途。
    "stock_tags": {
        "desc": "个股标签（InfoGR@Theme，如「重点监控」角标；当日，不可回溯）",
        "host": "lhb", "a": "InfoGR", "c": "Theme",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": ["List", "zdlist"],
    },
    # 2026-12-14 用户分享《开盘啦 情绪页数据与 Socket 复现报告》命中的两个当日实时接口。
    # ⚠️ 报告所谓「Socket 复现」实为普通 HTTPS(443/TLS1.2) + 标准库 ssl，并未复现私有长连接；
    #   Cmd 610 认证/帧边界/Protobuf 仍缺证据（见 socket-protocol.md）。可复现的是 HTTP 侧接口。
    # 报告 5 个接口里：strength(ChangeStatistics@HomeDingPan@apphq) 与 history(ChangeStatistics@
    #   HisHomeDingPan) 已被 market_sentiment 覆盖（strong 当日就有值，实测 65 一致）；
    #   volume(MarketSCLNKLine@HisHomeDingPan@apphis,Type4) 与 market_capacity/zs_kline 量能口径等价，
    #   不重复接。真正增量是下面两个 l2 域当日实时、免 Token 接口——不用等 his 域晚上入库。
    # 实测（2026-12-14 收盘后）：本接口 ZTJS/DTJS/SZJS/XDJS 与 home_getinfo 打板核心、
    #   market_sentiment.ztjs、RiseFallAnalysis.info[0:2] 三源逐字一致（50/6/3743/1673）。
    # ⚠️ 报告坑：省略 User-Agent 会返回 errcode=0 但 list=[] 空表——只看成功码会被骗；
    #   skill 的 Android UA 实测正常。apiv 服务端不校验（w40/w43/w44/w50 返回一致），按报告原值 w43。
    #   qscln/q_zrcs 单位币种、缩放、市场范围待核实；bl 不能认定同比或环比；color 未对应曲线——原样保留。
    "mood_breadth": {
        "desc": "情绪页-涨跌家数/涨跌停/量能（MoodNumCount@MarketMood@l2，当日实时免Token）",
        "host": "l2", "a": "MoodNumCount", "c": "MarketMood",
        "apiv": "w43", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w43", "fixed_version": "6.4.20.1", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": ["list"],
    },
    # 涨跌停核对（RiseFallAnalysis@HomeDingPan@l2，当日实时免Token）：info[[涨停,跌停,...]]。
    # 报告实测 [47,7,…] 与 breadth.ZTJS/DTJS 交叉吻合；12-14 实测 [50,6,44,4,45.6522,42,日期]。
    # 第 0/1 列=涨停/跌停已坐实；第 2~5 列报告未给含义，原样保留标待确认。
    "mood_limits": {
        "desc": "情绪页-涨跌停核对（RiseFallAnalysis@HomeDingPan@l2，当日实时免Token，第二数据源）",
        "host": "l2", "a": "RiseFallAnalysis", "c": "HomeDingPan",
        "apiv": "w43", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w43", "fixed_version": "6.4.20.1", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": ["info"],
    },
    # 2026-12-14 用户抓包命中：AppNews（App 资讯流）里 **Type=70 收盘播报**的 Param0 内嵌
    #   {"ZDTJ":1,"ZDTJ_info":{...21档...}}——就是当日**完整涨跌分布分档**，每天 15:05~15:12 一条。
    #   价值：zhangfu_detail/market_zdtj（his 域）当天要等晚上入库（12-14 19:00 仍 errcode=1020），
    #   而这条收盘播报**收盘后十几分钟就有**，可立刻用于复盘，不必等入库。
    #   实测 12-08~12-11 与 zhangfu_detail.info **逐字一致**（21 档 + ZT/DT/SJZT/SJDT/SZJS/XDJS）。
    #   可回溯：Index 翻页（每页 15 条）约能退到 42 个交易日前（实测 2026-10-16~12-14 全覆盖）。
    #   ⚠️ 不是"按日期取"的接口：只能翻页找当天的收盘播报条目，故在 client 里按 Time 日期匹配。
    "mood_dist": {
        "desc": "涨跌分布 21 档（AppNews Type=70 收盘播报内嵌 ZDTJ_info；当日收盘即刻可得）",
        "host": "lhb", "a": "AppNews", "c": "UserInfo",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Index", "st"],
        "result": ["List"],
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "most_strong": {
        "desc": "最强风口(GetFengKListBest)",
        "host": "hq", "a": "GetFengKListBest", "c": "StockFengKData",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Time", "st", "apiv"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "tomorrow_hot": {
        "desc": "明天炒什么-题材列表(InfoList)",
        "host": "lhb", "a": "InfoList", "c": "Topic",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st", "apiv", "Index"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "tomorrow_hot_search": {
        "desc": "明天炒什么-搜索(SearchTopic)",
        "host": "lhb", "a": "SearchTopic", "c": "Topic",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "news_top": {
        "desc": "快讯头条(GetTopList)",
        "host": "article", "a": "GetTopList", "c": "PCNewsFlash",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st", "Type"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "news_list": {
        "desc": "快讯重要/全部/AI(GetList,Type区分)",
        "host": "article", "a": "GetList", "c": "PCNewsFlash",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st", "Type", "Index"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "live_zhibo": {
        "desc": "大盘直播内容(ZhiBoContent)",
        "host": "hq0", "a": "ZhiBoContent", "c": "ConceptionPoint",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "live_point": {
        "desc": "大盘直播图标注(GetPoint)",
        "host": "hq0", "a": "GetPoint", "c": "ConceptionPoint",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "market_amt_trend": {
        "desc": "量能趋势历史(MarketSCLNKLine,Type分市场)",
        "host": "his", "a": "MarketSCLNKLine", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Date", "Type"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "weight_perf_list": {
        "desc": "市场情绪权重表现(WeightPerformanceList)",
        "host": "hq", "a": "WeightPerformanceList", "c": "HomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "sharp_withdrawal_list": {
        "desc": "市场情绪大幅回撤(SharpWithdrawalList)",
        "host": "hq", "a": "SharpWithdrawalList", "c": "HomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "pohan_rate_today": {
        "desc": "今日涨停破板率(ZhangTingPoBan当日)",
        "host": "hq", "a": "ZhangTingPoBan", "c": "HomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "pohan_rate_hist": {
        "desc": "历史涨停破板率(ZhangTingPoBan)",
        "host": "his", "a": "ZhangTingPoBan", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "perf_trend": {
        "desc": "昨涨停/连板/破板表现分时(GetTrendIncremental,ZhiShuL2Data区分)",
        "host": "hq", "a": "GetTrendIncremental", "c": "ZhiShuL2Data",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID", "Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "perf_vol": {
        "desc": "昨表现分时成交量(GetVolTurIncremental)",
        "host": "hq", "a": "GetVolTurIncremental", "c": "ZhiShuL2Data",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID", "Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "money_effect": {
        "desc": "赚钱效应历史序列(GetMoneyDate)",
        "host": "his", "a": "GetMoneyDate", "c": "Emotion",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st", "index"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "money_effect_detail": {
        "desc": "赚钱效应展开(GetMoneyDetail)",
        "host": "his", "a": "GetMoneyDetail", "c": "Emotion",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "pmsl_kqxy": {
        "desc": "盘面大幅回撤/大面股(GetPMSL_KQXY)",
        "host": "his", "a": "GetPMSL_KQXY", "c": "FuPanLa",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Date", "st", "Index"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "lhb_dongxiang": {
        "desc": "复盘啦龙虎榜动向(GetYTFP_LHBDX)",
        "host": "hq", "a": "GetYTFP_LHBDX", "c": "FuPanLa",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "limit_reason_his": {
        "desc": "涨停原因按板块(GetPlateInfo_w38@HisLimitResumption)",
        "host": "his", "a": "GetPlateInfo_w38", "c": "HisLimitResumption",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Date", "st", "Index"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "limit_reason_search": {
        "desc": "涨停原因搜索(ZTFPSearch_W15)",
        "host": "his", "a": "ZTFPSearch_W15", "c": "HisLimitResumption",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "theme_info": {
        "desc": "题材库详情(InfoGet)",
        "host": "lhb", "a": "InfoGet", "c": "Theme",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["ID", "Name"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "theme_search": {
        "desc": "题材库搜索(InfoSearch)",
        "host": "lhb", "a": "InfoSearch", "c": "Theme",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "spot_up_rank": {
        "desc": "商品现货涨价榜(GetInfo@ForumsMsgJX)",
        "host": "article", "a": "GetInfo", "c": "ForumsMsgJX",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "spot_group": {
        "desc": "商品现货分类(XianHuo_Group)",
        "host": "hq", "a": "XianHuo_Group", "c": "XianHuoData",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "spot_all": {
        "desc": "商品现货精选(AllXianHuo)",
        "host": "hq", "a": "AllXianHuo", "c": "XianHuoData",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "inst_holding": {
        "desc": "机构增仓(GGList_JGCC)",
        "host": "his", "a": "GGList_JGCC", "c": "ZhuLiChiCang",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Type", "Order", "Index", "st", "IsBX"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "newhigh_pie": {
        "desc": "百日新高饼图(GroupCount_w28)",
        "host": "hq", "a": "GroupCount_w28", "c": "StockNewHigh",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "newhigh_list": {
        "desc": "百日新高按板块/个股(GroupStock_W28,Type区分)",
        "host": "hq", "a": "GroupStock_W28", "c": "StockNewHigh",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day", "Type", "st"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "newhigh_trend": {
        "desc": "新高趋势(GetDayNewHigh_W28)",
        "host": "his", "a": "GetDayNewHigh_W28", "c": "StockNewHigh",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "hdy_hot": {
        "desc": "互动易热搜排行(GetHotSearch)",
        "host": "article", "a": "GetHotSearch", "c": "InteractData",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "hdy_search": {
        "desc": "互动易搜索(GetSearchData)",
        "host": "article", "a": "GetSearchData", "c": "InteractData",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "lhb_subscribe": {
        "desc": "龙虎榜订阅(GetDay@UserBusiness)",
        "host": "lhb", "a": "GetDay", "c": "UserBusiness",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "company_notice": {
        "desc": "股票新闻/公告/研报(GetList@CompanyNotice,Type区分)",
        "host": "his", "a": "GetList", "c": "CompanyNotice",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st", "Type", "Index"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "notice_content": {
        "desc": "新闻内容详情(GetContentNew)",
        "host": "his", "a": "GetContentNew", "c": "CompanyNotice",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["ID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "announcement_detail": {
        "desc": "公告内容详情(GGDetail)",
        "host": "his", "a": "GGDetail", "c": "AnnouncementList",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["ID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "global_quote": {
        "desc": "全球行情(GlobalCommon)",
        "host": "hq", "a": "GlobalCommon", "c": "GlobalIndex",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": [],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "global_index": {
        "desc": "全球指数(AllGlobaIndex)",
        "host": "hq", "a": "AllGlobaIndex", "c": "GlobalIndex",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "required": [], "optional": [],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_premium": {
        "desc": "个股行情溢价基因(GetStockPanKou_Narrow)",
        "host": "hq", "a": "GetStockPanKou_Narrow", "c": "StockL2Data",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_msgbar": {
        "desc": "个股消息速递(MessageBarInfo)",
        "host": "hq", "a": "MessageBarInfo", "c": "StockMessageBar",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_realtime": {
        "desc": "个股盯盘实时(StockDPRealData)",
        "host": "hq", "a": "StockDPRealData", "c": "StockYiDongKanPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "f10_concept": {
        "desc": "个股F10概念题材(GetConceptJXBKw23)",
        "host": "article", "a": "GetConceptJXBKw23", "c": "StockF10Basic",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "f10_company": {
        "desc": "个股F10公司资料(GetCompanyInfo)",
        "host": "article", "a": "GetCompanyInfo", "c": "StockF10Basic",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "f10_holder": {
        "desc": "个股F10股本股东(GetGuDong)",
        "host": "his", "a": "GetGuDong", "c": "YiDianCangWei",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "f10_valuation": {
        "desc": "个股F10估值市盈率TTM(GetValuation)",
        "host": "article", "a": "GetValuation", "c": "StockF10Basic",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "f10_indicators": {
        "desc": "个股F10主要指标(GetMainIndicators)",
        "host": "article", "a": "GetMainIndicators", "c": "StockF10Basic",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_limit_reason_his": {
        "desc": "个股涨停原因历史(GetDayZhangTing)",
        "host": "his", "a": "GetDayZhangTing", "c": "HisLimitResumption",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID", "st"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "sector_ranking": {
        "desc": "板块排名(RealRankingInfo,实时/历史)",
        "host": "hq", "a": "RealRankingInfo", "c": "ZhiShuRanking",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st", "Order", "Date"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "morning_bidding": {
        "desc": "竞价委买列表(MorningBiddingList)",
        "host": "hq", "a": "MorningBiddingList", "c": "HomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st", "Order", "Index"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_bid": {
        "desc": "个股竞价(GetStockBid)",
        "host": "hq", "a": "GetStockBid", "c": "StockL2Data",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "main_monitor": {
        "desc": "主力监控(GetMainMonitor_w30)",
        "host": "hq", "a": "GetMainMonitor_w30", "c": "StockYiDongKanPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID", "st", "Order", "money"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "weituo": {
        "desc": "委托档(GetWeiTuo_W14)",
        "host": "hq", "a": "GetWeiTuo_W14", "c": "StockL2Data",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID", "st", "vol", "tur"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_pankou5": {
        "desc": "盘口五档(GetStockPanKou)",
        "host": "hq", "a": "GetStockPanKou", "c": "StockL2Data",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_kline": {
        "desc": "个股日K线(GetKLineDay_W14)",
        "host": "his", "a": "GetKLineDay_W14", "c": "StockLineData",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["StockID"], "optional": ["Type", "st", "Index", "Is_FS"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_trend_temp": {
        "desc": "实时涨幅分时(GetStockTrendIncremental)",
        "host": "hq", "a": "GetStockTrendIncremental", "c": "StockL2Data",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID", "Type"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "limit_review": {
        "desc": "涨停复盘带炸板率(GetPlateInfo_w38@DailyLimitResumption)",
        "host": "l2", "a": "GetPlateInfo_w38", "c": "DailyLimitResumption",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["st", "Index"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "sector_stocks": {
        "desc": "板块成分股带涨幅可回溯(ZhiShuStockList_W8)",
        "host": "his", "a": "ZhiShuStockList_W8", "c": "ZhiShuRanking",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["PlateID"], "optional": ["Date", "st", "Type", "Order", "RStart", "REnd", "Index", "old", "TSZB", "IsZZ", "IsKZZType", "filterType", "TSZB_Type"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "bkjj": {
        "desc": "板块竞价异动(GetBKJJ_W36)",
        "host": "hq", "a": "GetBKJJ_W36", "c": "StockBidYiDong",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "bkjj_stock": {
        "desc": "异动板块个股(GetBKJJBL)",
        "host": "hq", "a": "GetBKJJBL", "c": "StockBidYiDong",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["StockID", "st", "Type"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "sector_range": {
        "desc": "板块区间统计(GetInterviewsByDateZS)",
        "host": "l2", "a": "GetInterviewsByDateZS", "c": "StockLineData",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["DStart", "DEnd", "st", "Index", "Type"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_range": {
        "desc": "个股区间统计/全市场个股涨幅榜(GetInterviewsByDateStock)",
        "host": "l2", "a": "GetInterviewsByDateStock", "c": "StockLineData",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        # 2026-12-15 实测：全市场5578只一次拿全(st=6000)，Type=2才是全市场(0/1返空)，
        # Order=0涨幅升序/1、2降序；当日可取(l2实时)。字段 [3]涨幅% [10]题材串(顿号分隔)
        # [12]资金标签 [14]主力净额——打分卡②「全市场7%以上家数按题材排名」严格数据源。
        "required": [], "optional": ["DStart", "DEnd", "st", "Index", "Type", "Order"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "stock_limit_reason_today": {
        "desc": "个股涨停原因当日(GetKLineZhangTing)",
        "host": "hq0", "a": "GetKLineZhangTing", "c": "StockLineData",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": ["StockID"], "optional": [],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "holder_change": {
        "desc": "股东变更(GuDongRenShu)",
        "host": "lhb", "a": "GuDongRenShu", "c": "YiDianCangWei",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Order", "st"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（GitHub 两份接口文档，参数/域名已实测）
    "his_daban_list": {
        "desc": "历史打板列表(HisDaBanList,触板/炸板)",
        "host": "his", "a": "HisDaBanList", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        "required": [], "optional": ["Day", "Type", "st", "Index", "Is_st", "Filter", "FilterGem", "FilterMotherboard", "FilterTIB", "Order", "PidType"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（wolfjkd/tradex-hub KPL_API_MAP.md，本机实测坐实）
    "broken_stocks": {
        "desc": "破板/未封住涨停个股(DailyLimitPerformance2,按连板层级分组)",
        "host": "his", "a": "DailyLimitPerformance2", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        # 2026-12-15 实测坑：①必带 PidType(1首板/2二板/3三板/4四板)，缺则 errcode=1020；
        #   ②必带 st=50，否则 info[0] 只返9条(info[1]=该层真实总数)，漏数；
        #   ③info=[股票列表, 该层总数]，返回 [0]代码 [1]名称 [4]价格 [5]涨幅% [6]题材串(顿号) 
        #   [10]成交额(万元) [11]主力净额 [14]振幅；
        #   ④当日 his 未入库报1020，历史日 Day=YYYY-MM-DD 正常。全市场77只=35+32+8+2。
        #   打分卡④板块炸板率=破板/(封板+破板)，需按 PidType 1~4 各调一次拼全。
        "required": [], "optional": ["Day", "Type", "PidType", "st", "Index"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-15 新增（wolfjkd/tradex-hub KPL_API_MAP.md，本机实测坐实）
    "daily_limit_index": {
        "desc": "涨停天梯指数(DailyLimitIndex,各连板层级家数,盘中可取)",
        "host": "his", "a": "DailyLimitIndex", "c": "HisHomeDingPan",
        "apiv": "w50", "auth": True, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        # 2026-12-15 实测：info=[首板,2板,3板,4板,≥5板] 各层级股票家数。
        #   12-14 实测 [35,10,3,1,1]，与 zt_tianti 梯队各层长度 [35,10,3,1,1] 逐项吻合
        #   (6连板西安饮食归入≥5板档)。盘中可取、不受反爬占位串"longhuvip.com"影响。
        #   ⚠️ 历史回溯必须用 his 域+Day=YYYY-MM-DD；hq/l2 域的 HomeDingPan 即使传历史 Day
        #      也只返当日实时快照(12-14 返回 [34,5,1,0,0]=当日非历史)，勿用。
        "required": [], "optional": ["Day", "Date"],
        "result": [],  # 字段映射待按需补（call 命令不依赖）
    },
    # 2026-12-21 新增（GitHub jinhao2003/kaipanla-crawler 199★，本机 kaipanla.com 域实测 err=0）
    "ytfp_bkhx": {
        "desc": "板块涨停核心(GetYTFP_BKHX,按题材分组的涨停梯队核心,叠加 zt_tianti)",
        "host": "hq", "a": "GetYTFP_BKHX", "c": "FuPanLa",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        # 实测：List[].{ZSCode,ZSName,Count,TD[]}；TD[].{TDType,Stock[]}；Stock[].{StockID,StockName,Tips}。
        #   TDType=0 龙头/最高板、1 跟风、2 更多（12-18 海南板块 TDType0=海马汽车5天3板）。
        #   hq 域不传 Date 取最近交易日快照；his 域+Date 回溯（github 源码做法）。
        "required": [], "optional": ["Date"],
        "result": ["List"],
    },
    "ytfp_sctd": {
        "desc": "市场梯队(GetYTFP_SCTD,按身位档分组的连板个股)",
        "host": "hq", "a": "GetYTFP_SCTD", "c": "FuPanLa",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        # 实测：List[].{Tip,Stocks[]}；Tip=0/1/2/3 身位档，Stocks[].{StockID,Name,Tips(几天几板)}。
        #   Tip0=市场最高身位(12-18 电子城7天4板/海马汽车5天3板)，逐档递降。
        #   hq 域不传 Date 取最近交易日；his 域+Date 回溯。
        "required": [], "optional": ["Date"],
        "result": ["List"],
    },
    "etf_ranking": {
        "desc": "ETF涨幅榜(ETFStockRanking,当日实时+历史Date,分页)",
        "host": "hq", "a": "ETFStockRanking", "c": "NewStockRanking",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        # 实测：info=ETF行(21列)，Count=总数；行[0]代码[1]名称[2]价[3]涨幅%。
        #   Order=1 涨幅降序；st=30 每页条数；Index=页起点(0/30/...)；Type=1；PidType=0；Filtration=0。
        #   日期参数 Date；不传取当日实时。
        "required": [], "optional": ["Date", "Order", "st", "Index", "Type", "PidType", "Filtration"],
        "result": ["info", "Count", "Date"],
    },
    "limit_num": {
        "desc": "实时涨跌停家数(MarketStockZDNum,去ST实际封板,仅当日)",
        "host": "hq", "a": "MarketStockZDNum", "c": "HomeDingPan",
        "apiv": "w50", "auth": False, "legacy_ver": False,
        "fixed_apiv": "w50", "fixed_version": "6.5.30.0", "fixed_phone_os": "2",
        # 实测：info={SJZT,SJDT}（12-21 当日实时 '86'/'10'）。SJZT=实际涨停、SJDT=实际跌停。
        #   服务端忽略日期，只回调用当天实时快照、不可回溯（12-21 传 Date=12-18 仍返当日 86/10，
        #   用户 12-21 核对当天涨停=86 印证）；勿与历史日 zhangfu_detail 的 SJZT 跨日对比。
        #   与 mood_limits 互为核对源。
        "required": [], "optional": [],
        "result": ["info"],
    },
}

# 与 E:/WYTrader/download/kplmrg.py 的 CSV 列名保持兼容。
# 2026-12-03 实测修正一处占位名：「强度2」→ 强度（与 plate_info.List[1] 恒等）。
# 第 5 列曾按跨板块涨跌家数推断为「涨跌幅(%)」，但 2026-12-05 用户在 App 页面
# 找不到对应显示值，决定忽略该列，故恢复老 CSV 原列名「未知」。
# 状态统一：与 stock_plates.flag、lhb_list.Count 同为「⏸ 已忽略」（2026-12-05 用户要求），
# 语义都是暂时不管、不起作用；数据仍照常落盘，只是不赋予含义、不参与解读。
PLATE_INFO_COLS = ["排名", "强度", "成交额", "主力净额", "未知", "涨停数", "涨停封单", "大单封单"]
PANKOU_COLS = ["成交", "换手", "市盈", "主买", "主卖", "净额", "上涨", "下跌", "平盘", "流通值", "总市值", "强度"]
STOCK_PLATE_COLS = ["板块", "题材", "强度", "top_code", "top_name", "power", "flag"]

# ---------- 中文字段对照（2026-12-03 逐接口实测核对，详见 references/field-audit.md） ----------
# (适用接口, 原键, 中文名, 单位, 判定)
FIELD_TABLE = [
    ("通用", "errcode", "错误码", "", "✅ 0=成功"),
    ("通用", "ttag", "服务端处理耗时", "秒", "⚠️"),
    ("通用", "t", "响应耗时", "秒", "❓"),
    ("plate_info", "List", "板块指标数组", "", "✅ 8 元素位置数组"),
    ("plate_info", "List[4]", "第5列(已忽略)", "", "⏸ 已忽略：App 页面无对应值（与 flag/Count 同状态）"),
    ("plate_info", "Time", "快照时间戳", "Unix秒", "✅"),
    ("plate_info", "Date", "数据日期", "", "✅ 与请求 Date 参数无关"),
    ("plate_info", "Min", "数据起始时间", "HHMM", "⚠️ 当日 0925"),
    ("plate_info", "Max", "数据截止时间", "HHMM", "⚠️ 当日 1500"),
    ("plate_history", "Date", "历史数据日期", "", "✅ 2026-12-05 抓包命中：由请求 Date 指定，真正生效（非回显）"),
    ("plate_history", "List", "板块指标数组(历史)", "", "✅ 与 plate_info 同为 8 元素数组，复用 PLATE_INFO_COLS"),
    ("plate_history", "MinDay", "该板块最早可用历史日", "", "✅ 新字段，如 801584=2017-10-12；超出范围返回空 List/1020"),
    ("plate_history", "RStart/REnd", "盘中时间区间入参", "HHMM", "✅ 留空=全天 0925~1500；可切任意时段如 1000~1030"),
    ("plate_history", "Min", "数据起始时间", "HHMM", "✅ 全天 0925"),
    ("plate_history", "Max", "数据截止时间", "HHMM", "✅ 全天 1500"),
    ("plate_history", "Time", "快照时间戳", "Unix秒", "✅"),
    ("plate_pankou", "pankou", "盘口指标数组", "", "✅ 12 元素"),
    ("plate_pankou", "time", "快照时间戳", "Unix秒", "✅"),
    ("plate_pankou", "code", "板块ID", "", "✅"),
    ("parent_plate", "ParentPlateCode", "上级板块ID", "", "✅ 与 kpl_list.csv 一致"),
    ("son_plate", "List", "子板块列表", "", "✅ [ID, 名称, 强度]"),
    ("stock_plates", "info", "个股题材列表", "", "✅ 每行 7 列"),
    ("lhb_list", "Time", "数据日期", "", "✅"),
    ("lhb_list", "Total", "上榜股票总数", "家", "✅"),
    ("lhb_list", "Count", "后台计数字段(已忽略)", "", "⏸ 已忽略：App 页面无对应显示值，疑似后台使用（与第5列/flag 同状态）"),
    ("lhb_list", "UserType", "用户类型", "", "❓ UI 配置"),
    ("lhb_list", "Status", "状态", "", "❓ UI 配置"),
    ("lhb_list.list", "ID", "股票代码", "", "✅"),
    ("lhb_list.list", "Name", "股票简称", "", "✅"),
    ("lhb_list.list", "IncreaseAmount", "涨跌幅", "%", "✅ 带 % 字符串"),
    ("lhb_list.list", "D3", "3日涨幅偏离值达标(上榜类型)", "", "✅ 用户 2026-12-05 确认；实测取值 0/1/3"),
    ("lhb_list.list", "BuyIn", "龙虎榜买入额", "元", "✅"),
    ("lhb_list.list", "JoinNum", "关联营业部数", "个", "✅ 用户 2026-12-05 确认；= 各榜单 ToBusinessCount 之和"),
    ("lhb_list.list", "Turnover", "成交额", "元", "✅"),
    ("lhb_list.list", "CircPrice", "流通市值", "元", "✅"),
    ("lhb_list.list", "Amplitude", "振幅", "%", "✅"),
    ("lhb_list.list", "TurnoverRatio", "换手率", "%", "✅"),
    ("lhb_list.list", "Capitalization", "总市值", "元", "✅"),
    ("stock_lhb_dates", "Name", "股票名称", "", "✅"),
    ("stock_lhb_dates", "Time", "上榜日期", "", "✅ 受 Time 参数控制"),
    ("stock_lhb_dates", "OnTimeList", "历史上榜日期列表", "", "✅"),
    ("stock_lhb_dates", "KlineDay", "K线区间", "", "⚠️ {S,E}"),
    ("stock_lhb_dates", "CurPrice", "当日收盘价", "元", "✅"),
    ("stock_lhb_dates", "QuoteChange", "涨跌幅", "%", "✅"),
    ("stock_lhb_dates", "TurnoverRatio", "换手率", "%", "✅"),
    ("stock_lhb_dates", "Circulation", "流通市值", "亿元", "✅ 用户 2026-12-05 确认：页面显示「流通市值」，单位亿元"),
    ("stock_lhb_dates", "BuyIn", "龙虎榜买入额", "元", "✅"),
    ("stock_lhb_dates", "Turnover", "成交额", "元", "⚠️"),
    ("stock_lhb_dates", "List", "龙虎榜明细", "", "✅"),
    ("stock_lhb_dates", "Group", "买卖分组", "", "❓ {Buy,Sell}"),
    ("stock_lhb_dates", "ToBusinessCount", "各榜单关联营业部数(可加总)", "个", "✅ 如 3+3=6、4+5=9，加总等于 JoinNum"),
    ("stock_lhb_dates", "lbnum", "连板数", "", "❓"),
    ("stock_lhb_dates", "lbStart", "连板起始", "", "❓"),
    ("stock_lhb_dates", "DZJY", "大宗交易", "", "⚠️"),
    ("detail", "BuyList", "买入席位明细", "", "✅"),
    ("detail", "SellList", "卖出席位明细", "", "✅"),
    ("detail", "BuyTotal", "买入合计", "元", "✅"),
    ("detail", "SellTotal", "卖出合计", "元", "✅"),
    ("detail", "UpReason", "上榜原因", "", "✅"),
    ("seat", "ID", "席位ID", "", "✅"),
    ("seat", "Name", "营业部名称", "", "✅"),
    ("seat", "Day", "日期", "", "✅"),
    ("seat", "StockID", "股票代码", "", "✅"),
    ("seat", "Buy", "买入额", "元", "✅"),
    ("seat", "Sell", "卖出额", "元", "✅"),
    ("seat", "PX", "席位排名", "", "✅"),
    ("seat", "LogID", "记录ID", "", "✅"),
    ("seat", "Type", "买卖类型", "", "⚠️ 1=买"),
    ("seat", "ReasonType", "上榜原因类型", "", "⚠️"),
    ("seat", "YouZiIcon", "游资标识", "", "⚠️"),
    ("seat", "IsDY", "是否独营", "", "❓"),
    ("seat", "AssocIcon", "关联图标", "", "❓ UI 配置"),
    ("seat", "ExpendablesIcon", "消耗品图标", "", "❓ UI 配置"),
    ("seat", "UserGroupIcon", "用户组图标", "", "❓ UI 配置"),
    ("seat", "UserGroupIconN", "用户组图标(新)", "", "❓ UI 配置"),
    ("seat", "GroupID", "分组ID", "", "❓"),
    ("seat", "GroupIcon", "分组图标", "", "❓ UI 配置"),
    ("nodes", "ipList", "行情节点列表", "", "✅ 带认证参数时 6 节点(ip:8080/ip:17000)；裸调返回 null"),
    ("nodes", "hqList", "行情服务器列表", "", "✅ 带认证时 [apphwshhq]"),
    ("nodes", "defIP", "默认IP", "", "✅ 带认证时 1.94.128.64:8080"),
    ("nodes", "serverStatus", "服务状态", "", "❓ 0"),
    ("nodes", "endpoints", "域名清单(pgi/resi/page/user/icon/res/log/lhb/his/article/px/upchina/hotfix/kh/userData/pcWeb)", "", "✅ 带认证时返回，裸调全空"),
    # ---------- 2026-12-05 整合自 D:/QClaw/stock/fetch_*.py（HisHomeDingPan 系列）----------
    ("index_data", "StockList", "指数行情列表", "", "✅ 4 条：上证/深证/创业板/科创50"),
    ("index_data.list", "StockID", "指数代码", "", "✅ 如 SH000001"),
    ("index_data.list", "prod_name", "指数名称", "", "✅"),
    ("index_data.list", "last_px", "最新点位", "点", "✅"),
    ("index_data.list", "increase_amount", "涨跌额", "点", "✅"),
    ("index_data.list", "increase_rate", "涨跌幅", "%", "✅ 带 % 字符串"),
    ("index_data.list", "turnover", "成交额", "元", "✅"),
    ("market_capacity", "info", "市场量能", "", "✅ date/last/trends 等"),
    ("market_capacity.info", "date", "数据日期", "", "✅"),
    ("market_capacity.info", "last", "今日沪深量能(不含京)", "万元", "✅ 12-04=202326068万=20232.61亿≈本地沪+深 20230亿；与 yclnstr「20232亿」一致"),
    ("market_capacity.info", "s_zrcs", "昨日沪深量能(不含京)", "万元", "✅ 12-04 调=162827030万=16282.70亿（前一交易日）"),
    ("market_capacity.info", "s3_zrtj", "3日前沪深量能(不含京)", "万元", "✅ 12-04 调=178203686万=17820.37亿；命名 `s3`=3日前 + `zrtj`（同 `zrcs` 族）"),
    ("market_capacity.info", "yclnstr", "量能描述", "", "✅ 如 20232亿(24.26%,增量3949亿)"),
    ("market_capacity.info", "ycln", "量能(格式化)", "", "✅"),
    ("market_capacity.info", "csbl", "量能变化率", "%", "⚠️"),
    ("market_capacity.info", "color", "颜色标识", "", "❓ UI"),
    ("market_capacity.info", "time", "快照时间戳", "Unix秒", "✅"),
    ("market_capacity.info", "trends", "分时量能序列", "", "❓ 241 点 × 9 元素，含义未逐列确认"),
    ("market_sentiment", "info", "情绪历史序列", "", "✅ 一行一日，st 控制条数"),
    ("market_sentiment.info", "Day", "日期", "", "✅"),
    ("market_sentiment.info", "strong", "情绪强度", "", "✅"),
    ("market_sentiment.info", "ztjs", "涨停家数", "家", "✅"),
    ("market_sentiment.info", "lbgd", "连板高度", "板", "✅"),
    ("market_sentiment.info", "df_num", "大幅回撤家数", "家", "⚠️ 原脚本两处注释冲突（大幅回撤/跌停家数），实测不等于跌停家数，待 App 对照"),
    ("market_sentiment", "tip", "情绪提示文案", "", "✅ 原文坐实 strong 阈值 75 高/25 低（过高释放亏钱效应风险、过低反弹回暖需求）"),
    ("weight_perf", "info", "权重表现", "", "✅ {SZ:上涨, XD:下跌}"),
    ("weight_perf.info", "SZ", "上涨板块", "", "✅ 每项 6 元素"),
    ("weight_perf.info", "XD", "下跌板块", "", "✅ 每项 6 元素"),
    ("zhangfu_detail", "info", "涨跌幅统计", "", "✅ dict"),
    ("zhangfu_detail.info", "ZT", "涨停家数", "家", "✅"),
    ("zhangfu_detail.info", "SJZT", "实际涨停", "家", "✅"),
    ("zhangfu_detail.info", "STZT", "ST涨停", "家", "✅"),
    ("zhangfu_detail.info", "DT", "跌停家数", "家", "✅"),
    ("zhangfu_detail.info", "SJDT", "实际跌停", "家", "✅"),
    ("zhangfu_detail.info", "STDT", "ST跌停", "家", "✅"),
    ("zhangfu_detail.info", "SZJS", "上涨家数", "家", "✅"),
    ("zhangfu_detail.info", "XDJS", "下跌家数", "家", "✅"),
    ("zhangfu_detail.info", "szln", "上证量能(当日)", "万元", "✅ 12-07=73322067万=7332.21亿=sh999999 当日 amount 精确相等"),
    ("zhangfu_detail.info", "qscln", "沪深量能(当日·不含京)", "万元", "✅ 12-07=157431923万=15743.19亿≈本地沪+深 15742亿"),
    ("zhangfu_detail.info", "s_zrcs", "上证量能(前一交易日)", "万元", "✅ 12-07 调=93416026万=9341.60亿=sh999999 12-04 amount"),
    ("zhangfu_detail.info", "q_zrcs", "沪深量能(前一交易日·不含京)", "万元", "✅ 12-07 调=202326068万=20232.61亿≈本地 12-04 沪+深 20230亿"),
    ("zhangfu_detail.info", "ZSZDFB", "涨跌幅分布串", "", "⚠️ 逗号分隔"),
    ("zhangfu_detail.info", "sign", "市场情绪描述", "", "✅ 如 市场人气低迷"),
    ("zhangfu_detail.info", "数字键 -10..10", "各涨跌幅区间家数", "家", "✅ 实测 -10~10 共 21 档"),
    ("zhangfu_detail", "date", "数据日期", "", "✅"),
    ("zt_expression", "info", "涨停表现指标", "", "✅ 12 元素 = 11 数值 + 1 描述文本"),
    # 2026-12-05 涨停天梯（zt_tianti）：StockList 按连板梯队分组，每组是 15 元素位置数组。
    # 梯队文本（如「10天7板」「6连板」）与末三列强相关但非完全等价，逐列含义以 App 对照为准。
    ("zt_tianti.StockList", "0", "股票代码", "", "✅ 6 位数字"),
    ("zt_tianti.StockList", "1", "股票名称", "", "✅"),
    ("zt_tianti.StockList", "2", "连板数", "板", "✅ 用户 2026-12-05 确认=连板数（当前连续涨停板数）；荣联=2 但文本 10天7板 不矛盾，连板数≠区间累计板数"),
    ("zt_tianti.StockList", "3", "首次封板时间戳", "s", "✅ 实测 2026-12-03 09:32:21"),
    ("zt_tianti.StockList", "4", "所属题材代码", "", "✅ 如 801218"),
    ("zt_tianti.StockList", "5", "所属题材名称", "", "✅ 如 华为概念"),
    ("zt_tianti.StockList", "6", "一字板", "", "✅ 用户 2026-12-05 确认=一字板（1/0）；12-03 仅 5 只为 1"),
    ("zt_tianti.StockList", "7", "有无题材", "", "✅ 用户 2026-12-05 确认=有无题材（1有/0无）；实测 89/89 精确等价于题材涨停家数≥2，独苗(=1)归「其他」"),
    ("zt_tianti.StockList", "8", "题材涨停家数", "家", "✅ 与 ZhuShuList 家数一致（华为概念=12）"),
    ("zt_tianti.StockList", "9", "个股流通市值", "元", "❓ 6993830121≈70亿，推测流通市值，待 App 对照"),
    ("zt_tianti.StockList", "10", "题材流通市值合计", "元", "❓ 15172774983≈152亿，同题材各行相同，待 App 对照"),
    ("zt_tianti.StockList", "11", "梯队文本", "", "✅ 如 10天7板 / 6连板，空串表示首板"),
    ("zt_tianti.StockList", "12", "T字板", "", "✅ 用户 2026-12-05 确认=T字板（1/0）；12-03 仅 3 只为 1"),

    ("zt_tianti.StockList", "13", "区间涨停板数", "板", "⚠️ 推断=梯队文本 N天M板 的 M（10天7板→7），与第2列连板数不同；待用户确认"),
    ("zt_tianti.StockList", "14", "区间天数", "天", "⚠️ 推断=梯队文本 N天M板 的 N（10天7板→10）；待用户确认"),
    ("zt_tianti.ZhuShuList", "0", "题材代码", "", "✅ 如 801235；其他题材该位为空串"),
    ("zt_tianti.ZhuShuList", "1", "题材名称", "", "✅ 如 化工 / 其他"),
    ("zt_tianti.ZhuShuList", "2", "涨停家数", "家", "✅ 与 StockList 分组统计一致"),
    ("zt_tianti.ZhuShuList", "3", "题材流通市值合计", "元", "✅ 与 StockList 第10列一致"),
    ("zt_tianti.ZhuShuList", "4", "成分股代码串", "", "✅ 逗号分隔的 6 位代码"),
    ("zt_tianti", "Date", "数据日期", "", "✅ 与入参 Date 一致"),
    # 2026-12-05 盘面亮点 GetPMSL_PMLD：List 每项 8 字段；StockList 每行 2 列（代码+名称）
    ("pmsl_pmld", "date", "数据日期", "", "✅ 与入参 Date 一致（顶层小写 date）"),
    ("pmsl_pmld.List", "TagName", "亮点标签", "", "✅ 中文标签名，如 大单一字/T字板/弱转强，见 TAG_ID_NAME"),
    ("pmsl_pmld.List", "TagID", "标签ID", "", "✅ 数字ID，跨3天实测与 TagName 一一对应且稳定"),
    ("pmsl_pmld.List", "TagShuXing", "标签属性", "", "⚠️ 0=杀跌类、1=北交所/高弹性、2=其余正面；数据归纳，待用户确认"),
    ("pmsl_pmld.List", "StockList", "关联个股", "", "✅ 二维数组，每行 [代码,名称]，实测多为 1 只"),
    ("pmsl_pmld.List", "TimeMin", "亮点时间", "", "✅ 时间戳，转本地如 2026-12-03 09:25:00"),
    ("pmsl_pmld.List", "ZSCode", "题材代码", "", "✅ 如 801001"),
    ("pmsl_pmld.List", "ZSName", "题材名称", "", "✅ 如 芯片 / 华为概念"),
    ("pmsl_pmld.List", "Detail", "亮点描述", "", "✅ 完整中文描述，如「芯片昊华科技大单一字首板涨停」"),
    ("pmsl_pmld.List.StockList", "0", "股票代码", "", "✅ 6 位数字"),
    ("pmsl_pmld.List.StockList", "1", "股票名称", "", "✅"),
    # 2026-12-06 平均股价分时 GetZsTrend（SH880003）
    ("zs_trend", "code", "指数代码", "", "✅ 固定 SH880003，可用 --stock 传其它指数代码"),
    ("zs_trend", "day", "数据日期", "YYYYMMDD", "✅ 服务端返回的最近交易日（Date/Day 入参被忽略）"),
    ("zs_trend", "preclose_px", "昨收", "点", "✅ 字符串，如 23.77"),
    ("zs_trend", "lprice", "最新/收盘价", "点", "✅ 数值，如 22.82；盘中为最新、收盘后为当日收盘"),
    ("zs_trend", "hprice", "最高价", "点", "✅ 数值，如 24.19（当日最高）"),
    ("zs_trend", "trend", "分时序列", "", "✅ 241 点，每点 [HH:MM, 价, 均价, 分钟成交额(元), 标识]"),
    ("zs_trend.trend", "0", "时间", "HH:MM", "✅ 09:30~11:30 + 13:01~15:00 共 241 点"),
    ("zs_trend.trend", "1", "分钟价", "点", "✅ 如 23.94"),
    ("zs_trend.trend", "2", "均价", "点", "✅ 如 23.938（分时均线值）"),
    ("zs_trend.trend", "3", "分钟成交量", "股", "✅ 2026-12-06 对照日K确认：合计≈12.5亿股＝日K vol(1249738653)；非成交额（成交额看K线 bal）"),
    ("zs_trend.trend", "4", "标识", "", "⚠️ 0/1/2 三档，疑为涨跌/集合竞价标记，待 App 对照"),
    ("zs_trend", "time", "快照时间戳", "Unix秒", "✅ 如 1796370357"),
    ("zs_trend", "time2", "时间戳2", "Unix秒", "❓ 与 time 不同的另一时间戳，含义待对照"),
    ("zs_trend", "ttag", "标记", "", "❓ 小数，含义待对照"),
    # 2026-12-06 指数K线 GetZhiShuKLine（zs_kline）
    ("zs_kline", "x", "日期序列", "", "✅ YYYYMMDD 数组；分钟K为 YYYYMMDDHHMM（实测 Type=5/30/60）"),
    ("zs_kline", "y", "K线序列", "", "✅ 每条 [开,收,高,低] 4 元素（12-04=[23.94,22.82,24.19,22.82] 与分时/日K对上）"),
    ("zs_kline.y", "0", "开盘价", "点", "✅"),
    ("zs_kline.y", "1", "收盘价", "点", "✅"),
    ("zs_kline.y", "2", "最高价", "点", "✅"),
    ("zs_kline.y", "3", "最低价", "点", "✅"),
    ("zs_kline", "vol", "成交量", "股", "✅ 12-04=1249738653（≈12.5亿股），与分时 trend 第4列合计同量级"),
    ("zs_kline", "bal", "成交额", "元", "✅ 12-04=2023260682391（20232亿），与 market_capacity.last/yclnstr 精确一致＝全市场量能"),
    ("zs_kline", "Total", "返回条数", "", "✅ 与 st 一致（st=2000 实测返回 1678 条历史）"),
    ("zs_kline", "MinDay", "最早可用日", "YYYYMMDD", "✅ 实测 20180102"),
    ("zs_kline", "RedisDate", "缓存日期", "", "❓ 实测 2026-09-03，含义待对照"),
    ("zs_kline", "Time", "时间戳", "Unix秒", "✅"),
    ("zs_kline", "ttag", "标记", "", "❓ 小数，含义待对照"),
    # 2026-12-08 急跌/大面股 SharpWithdrawal（sharp_withdrawal）：info 每行 7 列
    ("sharp_withdrawal", "股票代码", "股票代码", "", "✅"),
    ("sharp_withdrawal", "股票名称", "股票名称", "", "✅"),
    ("sharp_withdrawal", "当日涨跌幅", "当日涨跌幅(%)", "%", "✅ 如 -19.3"),
    ("sharp_withdrawal", "当日回撤", "当日回撤(%)", "%", "✅ (收盘−当日最高)/最高×100，用户 2026-12-08 确认、与本地日线核对吻合"),
    ("sharp_withdrawal", "收盘价", "当日收盘价(元)", "元", "✅"),
    ("sharp_withdrawal", "标志位", "标志位", "", "❓ 实测 0，含义待对照"),
    ("sharp_withdrawal", "题材", "所属题材", "", "✅ 顿号分隔，如「光刻机、送转填权」"),
    # 2026-12-08 涨跌统计 MarketZDTJ（market_zdtj）：info 31 键（汇总 + -11..11 各档）
    ("market_zdtj", "涨停家数", "涨停家数(含ST)", "家", "✅ = ZT"),
    ("market_zdtj", "实际涨停", "实际涨停(去ST)", "家", "✅ = SJZT"),
    ("market_zdtj", "ST涨停", "ST涨停家数", "家", "✅ = STZT"),
    ("market_zdtj", "跌停家数", "跌停家数(含ST)", "家", "✅ = DT"),
    ("market_zdtj", "实际跌停", "实际跌停(去ST)", "家", "✅ = SJDT"),
    ("market_zdtj", "ST跌停", "ST跌停家数", "家", "✅ = STDT"),
    ("market_zdtj", "上涨家数", "上涨家数", "家", "✅ = SZJS"),
    ("market_zdtj", "下跌家数", "下跌家数", "家", "✅ = XDJS"),
    ("market_zdtj", "涨跌幅区间", "涨跌幅区间(档)", "%", "✅ -11..11；±11 档=20cm 涨跌停，与 zhangfu_detail 的 21 档不同"),
    ("market_zdtj", "股票数量", "该档股票数量", "家", "✅"),
    # 2026-12-08 打板头 HisDaBanHeadInfo（daban_head）
    ("daban_head", "当日涨停", "当日涨停(家,含ST)", "家", "✅ = tZhangTing，= market_zdtj.ZT"),
    ("daban_head", "当日封板率", "当日封板率(%)", "%", "✅ = tFengBan = 1−炸板率，与 zt_expression.info[7] 交叉验证一致"),
    ("daban_head", "当日跌停", "当日跌停(家,含ST)", "家", "✅ = tDieTing，= market_zdtj.DT"),
    ("daban_head", "对照日涨停", "上一交易日实际涨停(家,去ST)", "家", "✅ = lZhangTing，用户 2026-12-08 确认口径去 ST"),
    ("daban_head", "对照日封板率", "上一交易日封板率(%)", "%", "✅ = lFengBan"),
    ("daban_head", "对照日跌停", "上一交易日实际跌停(家,去ST)", "家", "✅ = lDieTing"),
    # 2026-12-08 市场情绪标签汇总 GetTabSummary（tab_summary，小写 date）
    ("tab_summary", "大盘涨跌", "大盘涨跌幅(%)", "%", "✅ = market.changePct"),
    ("tab_summary", "量能", "量能(含北交所)", "", "✅ = market.predictVolume，与 market_capacity Type=4 逐字一致"),
    ("tab_summary", "量能变化", "量能变化率(%)", "%", "✅ = market.predictChange"),
    ("tab_summary", "情绪值", "情绪值(活跃股走势)", "%", "✅ = sentiment.value，与 sentiment_chart.current 逐字一致（12-03/04/07 三天全中）→ 与页面「活跃股走势」同一指标"),
    ("tab_summary", "情绪标签", "情绪标签", "", "✅ = sentiment.sign，如「冰点」"),
    ("tab_summary", "板块强度数", "板块强度数", "个", "✅ = boardStrength.count"),
    ("tab_summary", "板块回撤数", "板块回撤数", "个", "✅ = boardStrength.drawbackNum"),
    # 2026-12-08 情绪分时曲线 GetSentimentChart（sentiment_chart_today / sentiment_chart_five_days）
    ("sentiment_chart", "时间", "时间(HHMM)", "", "✅ 0930~1500 共 241 点"),
    ("sentiment_chart", "值", "活跃股走势(%)", "%", "✅ 页面「活跃股走势」分钟值；= tab_summary.情绪值 同口径"),
    ("sentiment_chart", "当前值", "活跃股走势-收盘(%)", "%", "✅ 页面「活跃股走势」收盘值（12-07 -3.104335 / 12-08 1.445627）"),
    ("sentiment_chart", "最高", "活跃股走势-最高(%)", "%", "✅ today=当日最高(12-07 +0.444119@0936) / five_days顶层=5日最高，口径不同勿混"),
    ("sentiment_chart", "最低", "活跃股走势-最低(%)", "%", "✅ today=当日最低(12-07 -3.882421@1436) / five_days顶层=5日最低"),
    ("sentiment_chart", "活跃阈值", "短线活跃阈值(%)", "%", "✅ =2，由 sentiment_tip 的 tip 原文坐实"),
    ("sentiment_chart", "冰点阈值", "冰点阈值(%)", "%", "✅ =-1，同上"),
    ("sentiment_chart", "ttag", "ttag(待确认)", "", "❓ 每次略变，疑时间戳"),
    # 2026-12-08 情绪阈值提示 GetSentimentTip（sentiment_tip）
    ("sentiment_tip", "提示文案", "提示文案", "", "✅ 原文「注:盘中情绪>2%代表短线活跃，<-1%代表冰点」"),
    ("sentiment_tip", "活跃阈值", "短线活跃阈值(%)", "%", "✅ =activeThreshold=2"),
    ("sentiment_tip", "冰点阈值", "冰点阈值(%)", "%", "✅ =frozenThreshold=-1"),
    # 2026-12-08 客户端配置开关 L2DateShowHid（l2_date_show_hid）：全字段待确认、仅存档
    ("l2_date_show_hid", "隐藏品种", "隐藏品种代码(待确认)", "", "❓ 31 个外盘品种（XAUUSD/EURUSD/N225…），疑成交量隐藏白名单"),
    ("l2_date_show_hid", "提示标题", "提示标题(待确认)", "", "✅ 文本明确：系统只提供 2024-03-28 后历史数据"),
    ("l2_date_show_hid", "港股提示", "港股提示(待确认)", "", "✅ 文本明确：港股只提供 2025-06-18 后历史数据"),
    # 2026-12-08 当日盯盘聚合 ModuleVersatile（module_versatile，无日期、l2 实时）
    #   块名全称已确认：JJZTWM=竞价涨停委买 / PZLD=市场雷达 / WPQC=尾盘抢筹 /
    #   JJYDBK=竞价异动板块 / JJYDGG=竞价异动个股 / JJYDGG2=竞价异动个股2（后三块需积分权限）
    ("module_versatile", "股票代码", "股票代码", "", "✅ JJZTWM 第 1 列"),
    ("module_versatile", "股票名称", "股票名称", "", "✅ JJZTWM 第 2 列"),
    ("module_versatile", "金额", "封单金额(元,待确认)", "", "⚠️ 第 3 列，已排除成交额(实际3.87/1.07/0.60亿)；块名=竞价涨停委买，故疑封单额或竞价委买额，未定"),
    ("module_versatile", "涨幅", "涨停涨幅(%)", "%", "✅ 第 4 列=round(昨收*1.1,2)/昨收-1，三票精确吻合"),
    # 2026-12-08 首页/复盘总览 GetInfo@Index@l2（home_getinfo，无日期、当日实时）
    #   DaBanList 与 his 域交叉一致：SZJS 5235≈本地日线 5234、tZhangTing 108=market_sentiment.ztjs、
    #   lFengBan 68.9189=12-07 daban_head.tFengBan、ZHQD 84=strong
    ("home_getinfo", "DaBanList.SZJS", "上涨家数", "家", "✅ 与本地日线自算 5234 差 1"),
    ("home_getinfo", "DaBanList.XDJS", "下跌家数", "家", "✅ 同上，312 完全一致"),
    ("home_getinfo", "DaBanList.tZhangTing", "当日涨停家数(去ST)", "家",
     "✅ 108 = market_sentiment.ztjs（去ST口径，12-07 ztjs=51 vs 复盘表含ST=53）；本地按 10/20/30% 档位判定 111 家（该算法天然排除 ST，ST 限 5%），含 ST 应约 117 → 确认去 ST"),
    ("home_getinfo", "DaBanList.tDieTing", "当日跌停家数(去ST)", "家",
     "✅ 12-08=4，用户 App 页面核对「就是显示 4 个」；本地含 ST 全量 10 家（600180/600198/600537/603359/000409/000826/002036/002065/300338/920023）其中 6 家是 ST，非 ST 恰 4 家 → **去 ST 口径**"),
    ("home_getinfo", "DaBanList.tFengBan", "当日封板率", "%", "✅ 81.203，与 daban_head 的 tFengBan 同源"),
    ("home_getinfo", "DaBanList.lZhangTing", "昨涨停家数(去ST)", "家", "✅ 51 = 12-07 market_sentiment.ztjs=51"),
    ("home_getinfo", "DaBanList.lDieTing", "昨跌停家数(去ST)", "家", "✅ 42 = 12-07 daban_head.lDieTing"),
    ("home_getinfo", "DaBanList.lFengBan", "昨封板率", "%", "✅ 68.9189 = 12-07 daban_head.tFengBan 精确一致"),
    ("home_getinfo", "DaBanList.ZHQD", "情绪强度", "", "✅ 84 = market_sentiment.strong 当日值"),
    ("home_getinfo", "DaBanList.ZRZTJ", "昨涨停今表现", "%", "✅ =801900 当日指数涨幅（3.358，页面3.36%）；当日不能取 801900.List[4]（0.83，口径不同）"),
    ("home_getinfo", "DaBanList.ZRLBJ", "昨连板今表现", "%", "✅ =801902 当日指数涨幅（5.209，zs_kline 精确反算）"),
    ("home_getinfo", "DaBanList.PPJS", "今日平盘家数", "家", "✅ 32＝本地自算 12-08 平盘 33（12-07 为 135，故确为当日）；与 SZJS/XDJS 同口径"),
    ("home_getinfo", "DaBanList.szln", "上证量能(万元·今日)", "万元", "✅ 74314196 万＝7431.42 亿＝sh999999 当日 amount 精确一致"),
    ("home_getinfo", "DaBanList.qscln", "沪深量能(万元·今日·不含京)", "万元", "✅ 155774071 万＝15577.41 亿≈本地沪+深 15576 亿（不含北交所）"),
    ("home_getinfo", "DaBanList.hsjln", "沪深京量能(万元·今日)", "万元", "✅ 156874631 万＝15687.46 亿＝沪深 15577+北证 110"),
    ("home_getinfo", "DaBanList.s_zrcs", "昨日上证量能(万元)", "万元", "✅ 73322067 万＝7332.21 亿＝sh999999 12-07 amount 精确一致（与 s_zrtj 同值）"),
    ("home_getinfo", "DaBanList.q_zrcs", "昨日沪深量能(万元)", "万元", "✅ 157431923 万＝15743.19 亿≈本地 12-07 沪+深 15742 亿（与 q_zrtj 同值）"),
    ("home_getinfo", "DaBanList.hsj_zrcs", "昨日沪深京量能(万元)", "万元", "✅ 158524015 万＝15852.40 亿＝昨日沪深 15743.19+北证 109.21（与 hsj_zrtj 同值）"),
    ("home_getinfo", "DaBanList.s_zrtj", "昨日上证量能(万元·同 s_zrcs)", "万元", "✅ 与 s_zrcs 逐字相同，同口径别名"),
    ("home_getinfo", "DaBanList.q_zrtj", "昨日沪深量能(万元·同 q_zrcs)", "万元", "✅ 与 q_zrcs 逐字相同，同口径别名"),
    ("home_getinfo", "DaBanList.hsj_zrtj", "昨日沪深京量能(万元·同 hsj_zrcs)", "万元", "✅ 与 hsj_zrcs 逐字相同；12-07 Type4 的 15852 亿即此值"),
    ("stock_tags", "List", "代码→标签列表", "", "✅ dict{代码: [{ID,Name}]}"),
    ("stock_tags", "zdlist", "标签标的代码数组", "", "✅ 顺序与 List 键序一致"),
    ("stock_tags.list", "ID", "标签ID", "", "✅ 12-08 全为 99818(=重点监控)；其他标签 ID 未知"),
    ("stock_tags.list", "Name", "标签名称", "", "✅ 原文直读，如「重点监控」，不额外解释用途"),
    # 2026-12-21 新增四接口（GitHub jinhao2003/kaipanla-crawler，本机 12-18 快照实测）
    ("ytfp_bkhx", "List", "题材核心列表", "", "✅ List[].{ZSCode,ZSName,Count,TD[]}"),
    ("ytfp_bkhx.list", "ZSCode", "题材代码", "", "✅ 如 801115(海南)/801584(数字经济)"),
    ("ytfp_bkhx.list", "ZSName", "题材名称", "", "✅ 原文直读"),
    ("ytfp_bkhx.list", "Count", "该题材涨停核心数", "家", "✅ 字符串数字(如'9')"),
    ("ytfp_bkhx.list", "TD", "分层个股", "", "✅ TD[].{TDType,Stock[]}，TDType=0龙头/1跟风/2更多"),
    ("ytfp_bkhx.list.TD.Stock", "StockID", "股票代码", "", "✅ 6位代码"),
    ("ytfp_bkhx.list.TD.Stock", "StockName", "股票名称", "", "✅ 原文直读"),
    ("ytfp_bkhx.list.TD.Stock", "Tips", "身位描述", "", "✅ 如「5天3板」，空串=首板/跟风"),
    ("ytfp_sctd", "List", "身位梯队列表", "", "✅ List[].{Tip,Stocks[]}"),
    ("ytfp_sctd.list", "Tip", "身位档", "", "✅ 0/1/2/3，0=市场最高身位"),
    ("ytfp_sctd.list", "Stocks", "该档个股", "", "✅ Stocks[].{StockID,Name,Tips}"),
    ("ytfp_sctd.list.Stocks", "StockID", "股票代码", "", "✅ 6位代码"),
    ("ytfp_sctd.list.Stocks", "Name", "股票名称", "", "✅ 原文直读"),
    ("ytfp_sctd.list.Stocks", "Tips", "身位描述", "", "✅ 如「7天4板」"),
    ("etf_ranking", "info", "ETF行(21列)", "", "✅ [0]代码[1]名称[2]价[3]涨幅%，其余列待坐实"),
    ("etf_ranking", "Count", "ETF总数", "只", "✅ 分页用；实测 info 30 行/页"),
    ("etf_ranking", "Date", "数据日期", "", "✅ 当日实时或指定历史日"),
    ("limit_num", "info.SJZT", "实际涨停家数(去ST)", "家", "✅ 12-21 当日实时 '86'；服务端忽略日期、仅当日"),
    ("limit_num", "info.SJDT", "实际跌停家数(去ST)", "家", "✅ 12-21 当日实时 '10'"),
]

# CSV 列名 → 中文全名（按接口分组，避免「强度」在两个接口里含义不同）
CN_BY_API: Dict[str, Dict[str, str]] = {
    "plate_info": {
        "排名": "强度排名(名)", "强度": "板块强度(点)", "成交额": "成交额(元)",
        "主力净额": "主力净额(元)", "未知": "第5列(已忽略)", "涨停数": "涨停家数(家)",
        "涨停封单": "涨停封单额(元)", "大单封单": "大单封单额(元)",
        "板块": "板块ID", "题材": "题材名称",
    },
    # plate_history 与 plate_info 共用 PLATE_INFO_COLS（列名相同），另加历史元信息列。
    "plate_history": {
        "排名": "强度排名(名)", "强度": "板块强度(点)", "成交额": "成交额(元)",
        "主力净额": "主力净额(元)", "未知": "第5列(已忽略)", "涨停数": "涨停家数(家)",
        "涨停封单": "涨停封单额(元)", "大单封单": "大单封单额(元)",
        "板块": "板块ID", "题材": "题材名称", "数据日期": "数据日期",
        "数据起始": "盘中区间起(HHMM)", "数据截止": "盘中区间止(HHMM)",
        "最早可用日": "该板块最早可用历史日", "快照时间戳": "快照时间戳(Unix秒)",
    },
    "plate_pankou": {
        "成交": "成交额(元)", "换手": "换手率(%)", "市盈": "市盈率(倍)",
        "主买": "主买额(元)", "主卖": "主卖额(元)", "净额": "主力净额(元)",
        "上涨": "上涨家数(家)", "下跌": "下跌家数(家)", "平盘": "平盘家数(家)",
        "流通值": "流通市值(元)", "总市值": "总市值(元)", "强度": "板块强度(点)",
    },
    "stock_plates": {
        "板块": "题材ID", "题材": "题材名称", "强度": "题材强度/关联权重",
        "top_code": "龙头股代码", "top_name": "龙头股名称",
        "power": "龙头股涨跌幅(%)", "flag": "标志位(已忽略)",
    },
    "lhb_list": {
        "Count": "后台计数字段(已忽略)",
    },
    "lhb_list.list": {
        "ID": "股票代码", "Name": "股票简称", "IncreaseAmount": "涨跌幅(%)",
        "D3": "3日涨幅偏离值达标(上榜类型)", "BuyIn": "龙虎榜买入额(元)", "JoinNum": "关联营业部数",
        "Turnover": "成交额(元)", "CircPrice": "流通市值(元)", "Amplitude": "振幅(%)",
        "TurnoverRatio": "换手率(%)", "Capitalization": "总市值(元)",
    },
    "stock_lhb_dates": {
        "Circulation": "流通市值(亿元)",
    },
    "seat": {
        "ID": "席位ID", "Name": "营业部名称", "Day": "日期", "StockID": "股票代码",
        "Buy": "买入额(元)", "Sell": "卖出额(元)", "PX": "席位排名", "LogID": "记录ID",
        "Type": "买卖类型", "ReasonType": "上榜原因类型", "YouZiIcon": "游资标识",
        "IsDY": "是否独营", "AssocIcon": "关联图标",
        "ExpendablesIcon": "消耗品图标", "UserGroupIcon": "用户组图标",
        "UserGroupIconN": "用户组图标(新)", "GroupID": "分组ID", "GroupIcon": "分组图标",
    },
    # 2026-12-05 整合自 D:/QClaw/stock/fetch_*.py
    "index_data": {
        "日期": "日期", "指数代码": "指数代码", "指数名称": "指数名称",
        "最新价": "最新点位(点)", "涨跌额": "涨跌额(点)", "涨跌幅": "涨跌幅(%)",
        "成交额": "成交额(元)",
    },
    "market_capacity": {
        "日期": "数据日期", "今日量能": "今日沪深量能(万元,不含京)",
        "昨日量能": "昨日沪深量能(万元,不含京)",
        "量能描述": "量能描述", "颜色标识": "颜色标识", "量能变化率": "量能变化率(%)",
        "快照时间戳": "快照时间戳(Unix秒)",
    },
    "market_sentiment": {
        "日期": "日期", "情绪强度": "情绪强度", "涨停家数": "涨停家数(家)",
        "连板高度": "连板高度(板)", "大幅回撤": "大幅回撤家数(家)【待App核对】",
    },
    "weight_perf": {
        "日期": "日期", "方向": "方向", "板块代码": "板块代码", "板块名称": "板块名称",
        "板块涨跌幅": "板块涨跌幅(%)", "领涨股代码": "领涨股代码", "领涨股名称": "领涨股名称",
        "领涨股涨跌幅": "领涨股涨跌幅(%)", "领跌股代码": "领跌股代码", "领跌股名称": "领跌股名称",
        "领跌股涨跌幅": "领跌股涨跌幅(%)",
    },
    "zhangfu_detail": {
        "日期": "日期", "涨停家数": "涨停家数(家)", "实际涨停": "实际涨停(家)",
        "ST涨停": "ST涨停(家)", "跌停家数": "跌停家数(家)", "实际跌停": "实际跌停(家)",
        "ST跌停": "ST跌停(家)", "上涨家数": "上涨家数(家)", "下跌家数": "下跌家数(家)",
        "上证量能": "上证量能(元)", "全市场量能": "全市场量能(元)",
        "上证昨日量能": "上证昨日量能(元)", "全市场昨日量能": "全市场昨日量能(元)",
        "市场情绪": "市场情绪描述", "涨跌幅区间": "涨跌幅区间(%)", "股票数量": "股票数量(家)",
    },
    "zt_expression": {
        "日期": "日期", "描述": "描述文本",
        "一板": "一板家数(家)", "二板": "二板家数(家)", "三板": "三板家数(家)",
        "高度板": "高度板家数(家)", "连板晋级率": "连板晋级率(%)", "二板晋级率": "二板晋级率(%)",
        "三板晋级率": "三板晋级率(%)", "炸板率": "炸板率(%)",
        "昨日涨停今表现": "昨日涨停今表现(%)", "昨日连板今表现": "昨日连板今表现(%)",
        "昨日炸板今表现": "昨日炸板今表现(%)",
    },
    # 涨跌统计（MarketZDTJ）：取行方法输出汇总 dict + 分档 rows，共用中文 key
    "market_zdtj": {
        "日期": "日期", "涨停家数": "涨停家数(家)", "实际涨停": "实际涨停(家)",
        "ST涨停": "ST涨停(家)", "跌停家数": "跌停家数(家)", "实际跌停": "实际跌停(家)",
        "ST跌停": "ST跌停(家)", "上涨家数": "上涨家数(家)", "下跌家数": "下跌家数(家)",
        "涨跌幅区间": "涨跌幅区间(%)", "股票数量": "股票数量(家)",
    },
    # 打板头信息/封板率对比（HisDaBanHeadInfo）：nums 六指标，取行方法展平成一行
    "daban_head": {
        "日期": "数据日期",
        "当日涨停": "当日涨停(家,含ST)", "当日封板率": "当日封板率(%)", "当日跌停": "当日跌停(家,含ST)",
        "对照日涨停": "上一交易日实际涨停(家,去ST)", "对照日封板率": "上一交易日封板率(%)", "对照日跌停": "上一交易日实际跌停(家,去ST)",
    },
    # 市场情绪标签汇总（GetTabSummary）：取行方法展平成一行
    "tab_summary": {
        "日期": "数据日期",
        "大盘涨跌": "大盘涨跌幅(%)", "量能": "量能(含北交所)", "量能变化": "量能变化率(%)",
        "情绪值": "情绪值", "情绪标签": "情绪标签",
        "板块强度数": "板块强度数(只)", "板块回撤数": "板块回撤数(只)",
    },
    # 急跌/大面股：info 每行 7 列
    "sharp_withdrawal": {
        "日期": "数据日期", "序号": "排序序号",
        "股票代码": "股票代码", "股票名称": "股票名称",
        "当日涨跌幅": "当日涨跌幅(%)", "当日回撤": "当日回撤(%)",
        "收盘价": "当日收盘价(元)", "标志位": "标志位", "题材": "题材",
    },
    # 风向标历史：top/bottom 展平成行，每项 [代码,名称,涨跌幅%,题材]
    "weather_vane_his": {
        "日期": "数据日期", "方向": "向上/向下", "序号": "排序序号",
        "股票代码": "股票代码", "股票名称": "股票名称",
        "涨跌幅": "涨跌幅(%)", "题材": "题材",
    },
    # 情绪分时曲线：2026-12-08 用户页面核对坐实 = 页面「活跃股走势」的分钟值/收盘/最高/最低，
    #   与 tab_summary 的「情绪值」同一指标（current 逐字一致）。
    "sentiment_chart": {
        "模式": "模式", "日期": "数据日期", "时间": "时间(HHMM)",
        "值": "活跃股走势(%)", "当前值": "活跃股走势-收盘(%)",
        "最高": "活跃股走势-最高(%)", "最低": "活跃股走势-最低(%)",
        "活跃阈值": "短线活跃阈值(%)", "冰点阈值": "冰点阈值(%)", "ttag": "ttag(待确认)",
        "5日最高": "活跃股走势-5日最高(%)", "5日最低": "活跃股走势-5日最低(%)",
    },
    # 情绪提示文案：activeThreshold/frozenThreshold 已由 tip 文案坐实（>2%活跃 / <-1%冰点）
    "sentiment_tip": {
        "提示文案": "提示文案", "活跃阈值": "短线活跃阈值(%)", "冰点阈值": "冰点阈值(%)", "ttag": "ttag(待确认)",
    },
    # 客户端配置开关（L2DateShowHid）：含义用户不知、不拍板，一律标待确认
    "l2_date_show_hid": {
        "DC": "DC(待确认)", "ZM": "ZM(待确认)", "MX": "MX(待确认)", "DL": "DL(待确认)", "KZ": "KZ(待确认)",
        "TYDDC": "TYDDC(待确认)", "TYDZM": "TYDZM(待确认)",
        "创业板状态": "创业板状态(待确认)", "_PH全状态": "_PH全状态(待确认)",
        "提示标题": "提示标题(待确认)", "标题日期": "标题日期(待确认)",
        "港股提示": "港股提示(待确认)", "港股提示日期": "港股提示日期(待确认)",
        "隐藏品种": "隐藏品种代码(待确认)", "ttag": "ttag(待确认)",
    },
    # 当日盯盘聚合 ModuleVersatile：块名全称已确认（竞价涨停委买/市场雷达/尾盘抢筹/竞价异动三兄弟）
    "module_versatile": {
        "股票代码": "股票代码", "股票名称": "股票名称", "金额": "封单金额(元,待确认)", "涨幅": "涨停涨幅(%)",
        "日期": "数据日期", "状态": "提醒状态", "提醒内容": "提醒内容", "提醒内容简": "提醒内容(简)",
        "连板状态": "连板状态", "板块类型": "板块类型(待确认)", "状态颜色": "状态颜色(待确认)", "涨跌幅": "涨跌幅(待确认)",
        "提醒时间": "提醒时间(Unix秒)", "总数": "提醒总数(条)", "快照时间": "快照时间(Unix秒)",
    },
    # 首页/复盘总览（GetInfo@Index@l2，当日实时）：打板核心指标 + 各榜
    "home_getinfo": {
        "日期": "数据日期", "快照时间": "快照时间(Unix秒)", "页面标题": "页面标题",
        "数据源标记": "数据源标记(待确认)", "空模块": "当日为空的模块",
        "上涨家数": "上涨家数(家)", "下跌家数": "下跌家数(家)",
        "涨停家数": "涨停家数(家,含ST)", "跌停家数": "跌停家数(家,含ST)",
        "封板率": "封板率(%)", "昨涨停家数(去ST)": "昨涨停家数(家,去ST)",
        "昨跌停家数(去ST)": "昨跌停家数(家,去ST)", "昨封板率": "昨封板率(%)",
        "情绪强度": "情绪强度", "昨涨停今表现": "昨涨停今表现(%)", "昨连板今表现": "昨连板今表现(%)",
        "平盘家数": "平盘家数(家)",
        "今日上证量能(万元)": "今日上证量能(万元)", "今日沪深量能(万元)": "今日沪深量能(万元)",
        "今日沪深京量能(万元)": "今日沪深京量能(万元)",
        "昨日上证量能(万元)": "昨日上证量能(万元)", "昨日沪深量能(万元)": "昨日沪深量能(万元)",
        "昨日沪深京量能(万元)": "昨日沪深京量能(万元)",
        "昨日上证_zrtj(同值别名)": "昨日上证量能_zrtj(万元,同值别名)",
        "昨日沪深_zrtj(同值别名)": "昨日沪深量能_zrtj(万元,同值别名)",
        "昨日沪深京_zrtj(同值别名)": "昨日沪深京量能_zrtj(万元,同值别名)",
        "板块名称": "板块名称", "板块代码": "板块代码", "涨跌幅": "涨跌幅(%)", "题材": "题材",
        "方向": "方向", "涨停统计": "近10日档位(待确认)", "连板说明": "连板说明",
        "现价": "现价(元)", "昨收": "昨收(元)", "异动状态": "异动状态",
    },
    # 个股标签（InfoGR@Theme，当日、不可回溯）
    "stock_tags": {
        "序号": "序号(同 zdlist 顺序)", "股票代码": "股票代码", "标签ID": "标签ID",
        "标签名称": "标签名称(原文)",
    },
    # 情绪页当日实时（2026-12-14 报告）：MoodNumCount 的 list 键
    "mood_breadth": {
        "数据日期": "数据日期", "接收时间": "本机接收时间(接口无时间戳)",
        "上涨家数": "上涨家数(家)", "下跌家数": "下跌家数(家)",
        "涨停家数": "涨停家数(家,含ST)", "跌停家数": "跌停家数(家,含ST)",
        "实际量能": "实际量能(原值,单位待核实)", "昨日量能": "昨日量能(原值,单位待核实)",
        "量能变化率": "量能变化率(口径待核实)", "颜色标识": "颜色标识(未对应曲线)",
    },
    # 情绪页涨跌停核对（RiseFallAnalysis）：info 位置数组，第 0/1 列已坐实
    "mood_limits": {
        "数据日期": "数据日期", "接收时间": "本机接收时间(接口无时间戳)",
        "涨停家数": "涨停家数(家,含ST)", "跌停家数": "跌停家数(家,含ST)",
        "第3列": "第3列(待确认)", "第4列": "第4列(待确认)",
        "第5列": "第5列(待确认)", "第6列": "第6列(待确认)",
    },
    # 涨跌分布 21 档（AppNews Type=70 收盘播报）
    "mood_dist": {
        "日期": "数据日期", "播报时间": "播报时间(HH:MM:SS)", "新闻ID": "新闻ID",
        "上涨家数": "上涨家数(家,含涨停)", "下跌家数": "下跌家数(家,含跌停)",
        "涨停家数": "涨停家数(家)", "跌停家数": "跌停家数(家)",
        "实际涨停": "实际涨停(除ST)", "实际跌停": "实际跌停(除ST)",
        "涨1-3档": "涨幅第1~3档合计(家)", "涨4-7档": "涨幅第4~7档合计(家)",
        "涨8-10档": "涨幅第8~10档合计(家)",
        "跌1-3档": "跌幅第1~3档合计(家)", "跌4-7档": "跌幅第4~7档合计(家)",
        "跌8-10档": "跌幅第8~10档合计(家)",
        "平盘档": "平盘家数", "分档核对": "分档合计+涨跌停=SZJS/XDJS 核对",
    },
    # 涨停天梯：个股分组与题材汇总的列含义不同，分两个 scope（--cn 时分别映射）
    "zt_tianti.stock": {
        "日期": "数据日期", "梯队": "连板梯队", "排名": "组内序号",
        "股票代码": "股票代码", "股票名称": "股票名称", "连板数": "连板数(板)",
        "首次封板时间": "首次封板时间", "题材代码": "题材代码", "题材名称": "题材名称",
        "一字板": "一字板(1是/0否)", "有无题材": "有无题材(1有/0无)",
        "题材涨停家数": "题材涨停家数(家)", "个股流通市值": "个股流通市值(元)",
        "题材流通市值": "题材流通市值(元)", "梯队文本": "梯队文本",
        "T字板": "T字板(1是/0否)", "区间涨停板数": "区间涨停板数(板)", "区间天数": "区间天数(天)",
    },
    "zt_tianti.zhushu": {
        "日期": "数据日期", "题材代码": "题材代码", "题材名称": "题材名称",
        "涨停家数": "涨停家数(家)", "题材流通市值": "题材流通市值(元)",
        "成分股代码": "成分股代码(逗号分隔)",
    },
    # 盘面亮点：每条亮点一行（标签+个股+题材+描述）
    "pmsl_pmld": {
        "日期": "数据日期", "序号": "序号", "亮点时间": "亮点时间",
        "标签ID": "标签ID", "亮点标签": "亮点标签", "标签属性": "标签属性(0杀跌/1特殊/2正面)",
        "股票代码": "股票代码", "股票名称": "股票名称",
        "题材代码": "题材代码", "题材名称": "题材名称", "亮点描述": "亮点描述",
    },
    # 2026-12-06 平均股价分时 GetZsTrend
    "zs_trend": {
        "指数代码": "指数代码", "数据日期": "数据日期", "昨收": "昨收(点)",
        "最新价": "最新/收盘价(点)", "最高价": "最高价(点)", "涨跌幅": "涨跌幅(%)",
        "时间": "时间", "分钟价": "分钟价(点)", "均价": "均价(点)",
        "分钟成交量": "分钟成交量(股)", "标识": "标识",
    },
    "zs_kline": {
        "指数代码": "指数代码", "周期": "周期", "日期": "日期",
        "开盘": "开盘价(点)", "收盘": "收盘价(点)", "最高": "最高价(点)", "最低": "最低价(点)",
        "涨跌幅": "涨跌幅(%)", "MA10": "MA10(点)", "MA10偏离": "MA10偏离(%)", "均线环境": "均线环境",
        "成交量": "成交量(股)", "成交额": "成交额(元)",
        "成交额变化率": "成交额变化率(%)", "量能档位": "量能档位",
        "量能分": "量能分(0-65)", "价格分": "价格分(0-35)", "择时总分": "择时总分(0-100)",
        "择时状态": "择时状态(0/1/2)", "择时描述": "择时描述",
    },
    # 2026-12-21 新增四接口无 CN_BY_API 项：均无 rows() 方法、call 命令直接输出原始 JSON，
    # 中文名在 FIELD_TABLE（fields 命令可读）与 field-audit.md §18 维护，此处不重复声明。
}

# 盘面亮点 TagID -> 中文标签名（2026-12-05 跨 12-02/03/04 三天实测一一对应且稳定）
TAG_ID_NAME = {
    5: "大长腿", 6: "权重拉升", 7: "权重杀跌", 11: "领先身位", 13: "T字板",
    19: "尾盘炸板回封", 24: "趋势新高", 39: "人气股杀跌", 41: "弱转强",
    45: "北交所", 47: "大单一字", 48: "竞价加单", 51: "反包结构",
    52: "直线拉升", 53: "高弹性", 54: "人气股反抽",
}


def cn_name(api: str, key: str) -> str:
    """查中文字段名：先按接口精确匹配，再按通用表兜底。"""
    if api in CN_BY_API and key in CN_BY_API[api]:
        return CN_BY_API[api][key]
    for scope, k, cn, _unit, _flag in FIELD_TABLE:
        if k == key and (scope == api or scope == "通用"):
            return cn
    return key


def rename_cn(rows: List[Dict[str, Any]], api: Any) -> List[Dict[str, Any]]:
    """把行字典的键换成中文名（--cn 用）。

    api 可以是单个接口名，也可以是多个（如 daily 同时含板块指标与盘口列）。
    找不到映射的键保持原样。
    """
    apis = [api] if isinstance(api, str) else list(api)

    def lookup(key: str) -> str:
        for a in apis:
            if a in CN_BY_API and key in CN_BY_API[a]:
                return CN_BY_API[a][key]
        for scope, k, cn, _unit, _flag in FIELD_TABLE:
            if k == key and (scope in apis or scope == "通用"):
                return cn
        return key

    return [{lookup(k): v for k, v in r.items()} for r in rows]


def field_rows(api: Optional[str] = None) -> List[tuple]:
    """供 `kpl_fetch.py fields` 打印对照表；按接口名前缀匹配子分组（如 index_data.list）。"""
    if api is None:
        return list(FIELD_TABLE)
    return [r for r in FIELD_TABLE
            if r[0] == api or r[0].startswith(api + ".") or r[0] == "通用"]


class KPLApiError(RuntimeError):
    """接口调用失败（网络、HTTP、JSON、业务空响应）。"""


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """读取配置；环境变量优先级最高。

    查找顺序：显式 path > $KPL_CONFIG > ./kpl_config.json（skill 目录）>
    ~/.workbuddy/kpl_config.json；都找不到则返回带占位符的默认配置。
    """
    candidates = []
    if path:
        candidates.append(path)
    if _env("KPL_CONFIG"):
        candidates.append(_env("KPL_CONFIG"))
    here = os.path.dirname(os.path.abspath(__file__))
    candidates += [
        os.path.join(here, "kpl_config.json"),
        os.path.join(os.path.dirname(here), "kpl_config.json"),
        os.path.expanduser("~/.workbuddy/kpl_config.json"),
    ]
    cfg: Dict[str, Any] = {}
    for p in candidates:
        if p and os.path.isfile(p):
            with open(p, "r", encoding="utf-8-sig") as f:
                cfg = json.load(f)
            break

    cfg = dict(cfg or {})
    cfg.setdefault("device_id", "")
    cfg.setdefault("token", "")
    cfg.setdefault("user_id", "")
    cfg.setdefault("version", "5.23.0.1")
    cfg.setdefault("version_legacy", "5.19.0.0")
    cfg.setdefault("phone_os_new", "2")
    cfg.setdefault("phone_os_new_legacy", "1")
    cfg.setdefault("apiv", "w44")
    cfg.setdefault("apiv_legacy", "w40")
    cfg.setdefault("user_agent", DEFAULT_UA)
    # 2026-12-05 主域迁移：默认全部走 kaipanla.com；legacy_domain 开关可整体回退。
    # 老配置里往往把 longhuvip.com 写死在 hosts 里（会覆盖 DEFAULT_HOSTS），这里做对称归一化：
    # 只替换主域字面量，自定义代理/其他域名原样保留，避免「改了默认值却没生效」的坑。
    legacy = (str(cfg.get("legacy_domain", "")).lower() in ("1", "true", "yes")
              or _env("KPL_LEGACY_DOMAIN").lower() in ("1", "true", "yes"))
    base = LEGACY_HOSTS if legacy else DEFAULT_HOSTS
    hosts = dict(base)
    for k, v in (cfg.get("hosts") or {}).items():
        if not isinstance(v, str):
            continue
        hosts[k] = (v.replace("kaipanla.com", "longhuvip.com") if legacy
                    else v.replace("longhuvip.com", "kaipanla.com"))
    cfg["hosts"] = hosts
    cfg["legacy_domain"] = legacy
    cfg.setdefault("node_url", LEGACY_NODE_DISCOVERY_URL if legacy else NODE_DISCOVERY_URL)
    cfg.setdefault("timeout", 15)
    cfg.setdefault("retry", 2)
    cfg.setdefault("sleep", 0.6)
    # 观测元数据：仅记录，不改变 w40/w44 请求行为。
    # 2026-08-04 的另一份报告显示客户端已到 6.2.30.2 / w47（见 socket-protocol.md §1）
    cfg.setdefault("observed_client_version", "6.2.30.2")
    cfg.setdefault("observed_api_version", "w47")
    cfg.setdefault("observed_at", "2026-08-04")

    for env_key, cfg_key in (
        ("KPL_DEVICE_ID", "device_id"),
        ("KPL_TOKEN", "token"),
        ("KPL_USER_ID", "user_id"),
        ("KPL_VERSION", "version"),
    ):
        if _env(env_key):
            cfg[cfg_key] = _env(env_key)
    return cfg


def config_from_legacy(legacy_path: str) -> Dict[str, Any]:
    """从原抓包代码 kplapi.py 里提取凭据，生成配置字典。

    不把用户的真实 Token/DeviceID 写进 skill 源码：只在运行时从
    用户自己的文件读入，落到用户本地的 kpl_config.json。
    """
    if not os.path.isfile(legacy_path):
        raise KPLApiError(f"找不到原抓包文件：{legacy_path}")
    with open(legacy_path, "r", encoding="utf-8-sig", errors="replace") as f:
        lines = f.readlines()
    # 原 kplapi.py 第 17 行有一行注释掉的旧 DeviceID，第 18 行才是生效值：
    # 必须先剔除整行注释，再取最后一次赋值，否则会抓到过期凭据。
    src = "\n".join(ln for ln in lines if not ln.lstrip().startswith("#"))

    def _grab(patterns, default="", last=False):
        for pat in patterns:
            hits = list(re.finditer(pat, src))
            if hits:
                m = hits[-1] if last else hits[0]
                return m.group(1).strip().rstrip(",")
        return default

    # 直接构造默认配置，避免误读已有 config 里的旧值
    cfg = {
        "device_id": _grab([r"self\.DeviceID\s*=\s*['\"]([^'\"]+)['\"]", r"DeviceID['\"]\s*:\s*['\"]([^'\"]+)['\"]"], last=True),
        "token": _grab([r"['\"]Token['\"]\s*:\s*['\"]([^'\"]+)['\"]"]),
        "user_id": _grab([r"['\"]UserID['\"]\s*:\s*(\d+)"]),
        "version": _grab([r"self\.VerSion\s*=\s*['\"]([^'\"]+)['\"]", r"['\"]VerSion['\"]\s*:\s*['\"]([^'\"]+)['\"]"], "5.23.0.1"),
        "version_legacy": "5.19.0.0",
        "phone_os_new": "2",
        "phone_os_new_legacy": "1",
        "apiv": "w44",
        "apiv_legacy": "w40",
        "user_agent": DEFAULT_UA,
        "hosts": dict(DEFAULT_HOSTS),
        "node_url": NODE_DISCOVERY_URL,
        "timeout": 15,
        "retry": 2,
        "sleep": 0.6,
        "observed_client_version": "6.2.30.2",
        "observed_api_version": "w47",
        "observed_at": "2026-08-04",
    }
    # 原文件里 self.VerSion 是 5.19.0.0（老接口），w44 接口单独写死 5.23.0.1
    if cfg["version"].startswith("5.19"):
        cfg["version_legacy"] = cfg["version"]
        cfg["version"] = "5.23.0.1"
    return cfg


class KPLClient:
    """开盘啦接口客户端。

    用法：
        c = KPLClient()
        date, lst = c.call("plate_info", PlateID="801001", Date="2026-12-03")
        rows = c.plate_info_rows("801001", date="2026-12-03")   # 已拼好列名的 dict
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None,
                 config_path: Optional[str] = None, verbose: bool = False):
        self.cfg = config or load_config(config_path)
        self.verbose = verbose
        self._last_call_at = 0.0

    # ---------- 底层 ----------
    def _throttle(self):
        gap = float(self.cfg.get("sleep", 0.6))
        wait = gap - (time.time() - self._last_call_at)
        if wait > 0:
            time.sleep(wait)
        self._last_call_at = time.time()

    def _post(self, host_key: str, params: Dict[str, Any]) -> Dict[str, Any]:
        base = LEGACY_HOSTS if self.cfg.get("legacy_domain") else DEFAULT_HOSTS
        url = self.cfg["hosts"].get(host_key) or base[host_key]
        body = urllib.parse.urlencode(
            {k: v for k, v in params.items() if v is not None}
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": self.cfg.get("user_agent", DEFAULT_UA),
            "Connection": "Keep-Alive",
            "Accept-Encoding": "gzip",
        }
        last_err: Optional[Exception] = None
        for attempt in range(int(self.cfg.get("retry", 2)) + 1):
            self._throttle()
            try:
                req = urllib.request.Request(url, data=body, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=float(self.cfg.get("timeout", 15))) as resp:
                    raw = resp.read()
                    if "gzip" in (resp.headers.get("Content-Encoding") or "").lower():
                        raw = gzip.decompress(raw)
                    text = raw.decode("utf-8", errors="replace").lstrip("\ufeff").strip()
                if not text:
                    raise KPLApiError("响应为空（可能是 Token 失效或被风控）")
                data = json.loads(text)
                if not isinstance(data, dict):
                    raise KPLApiError(f"响应不是 JSON 对象：{text[:200]}")
                # 2026-12-03 实测：成功响应一律带 errcode="0"（或数字 0）。
                # 旧代码不检查，会把失败响应当空数据继续跑，批量任务静默出错。
                ec = data.get("errcode")
                if ec is not None and str(ec) not in ("0", "0.0", ""):
                    raise KPLApiError(
                        f"接口返回业务错误 errcode={ec}｜响应前 300 字：{text[:300]}"
                    )
                return data
            except (urllib.error.URLError, TimeoutError, OSError, gzip.BadGzipFile) as e:
                last_err = e
                if attempt < int(self.cfg.get("retry", 2)):
                    time.sleep(0.8 * (attempt + 1))
            except json.JSONDecodeError as e:
                raise KPLApiError(f"JSON 解析失败：{e}｜原文前 200 字：{text[:200]}") from e
        raise KPLApiError(f"网络请求失败（已重试）：{last_err}")

    # ---------- 节点发现（TLS 通道前置，公开、无需认证） ----------
    def node_ips(self, authenticated: bool = False) -> Dict[str, Any]:
        """调 getIPList 取可用行情节点。

        这只是 Node Resolver 的第一步。拿到节点不等于能调 Cmd 3007 / 2103：
        还缺 Protobuf 定义、帧格式、签名算法与合法会话，见 socket-protocol.md §9。

        ⚠️ 2026-12-08 抓包发现参数差异：裸调（无参数）实测返回 errcode=-1、ipList=null、
        所有域名为空；带认证参数（UserID/DeviceID/deviceId/VerSion/Token/PhoneOSNew/apiv=w50，
        抓包原样含重复的 deviceId/DeviceID 与 Red=0）则返回 errcode=0、ipList 6 节点 +
        完整域名清单。故默认仍走裸调（保持旧行为），需要真实节点时传 authenticated=True。
        """
        url = self.cfg.get("node_url") or NODE_DISCOVERY_URL
        if authenticated:
            # 抓包 2026-12-08 原样参数；apiv=w50/VerSion=6.5.30.0 与 config 默认(w44/5.23)不同，
            # 按抓包写死，勿用 config 值替换。deviceId 与 DeviceID 同值、抓包两者都带，保留。
            q = urllib.parse.urlencode({
                "Red": "0", "UserID": self.cfg.get("user_id", ""),
                "DeviceID": self.cfg.get("device_id", ""), "deviceId": self.cfg.get("device_id", ""),
                "VerSion": "6.5.30.0", "Token": self.cfg.get("token", ""),
                "PhoneOSNew": "2", "apiv": "w50",
            })
            url = f"{url}?{q}"
        headers = {
            "User-Agent": self.cfg.get("user_agent", DEFAULT_UA),
            "Accept-Encoding": "gzip",
        }
        self._throttle()
        try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=float(self.cfg.get("timeout", 15))) as resp:
                raw = resp.read()
                if "gzip" in (resp.headers.get("Content-Encoding") or "").lower():
                    raw = gzip.decompress(raw)
                text = raw.decode("utf-8", errors="replace").lstrip("\ufeff").strip()
        except (urllib.error.URLError, TimeoutError, OSError, gzip.BadGzipFile) as e:
            raise KPLApiError(f"节点发现失败（{url}）：{e}") from e

        # 报告未给出返回格式：先正则扫 IP[:PORT]，再兼容 {ip, port} 形式的 JSON
        nodes: List[str] = re.findall(
            r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{2,5})?\b", text)
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            obj = None
        items: Any = []
        if isinstance(obj, dict):
            items = obj.get("list") or obj.get("data") or obj.get("ips") or []
            if isinstance(items, dict):
                items = [items]
        elif isinstance(obj, list):
            items = obj
        for it in (items if isinstance(items, list) else []):
            if isinstance(it, dict):
                ip = it.get("ip") or it.get("IP") or it.get("host")
                port = it.get("port") or it.get("Port")
                if ip and port and f"{ip}:{port}" not in nodes:
                    nodes.append(f"{ip}:{port}")

        uniq: List[str] = []
        seen = set()
        for n in nodes:
            if n not in seen:
                seen.add(n)
                uniq.append(n)
        # 2026-12-08 抓包：带认证时 ipList 非 null，且返回整套域名清单（pgi/resi/page/...），
        # 把已知域名键摊到 endpoints 供调用方使用；裸调时 obj 错误、这些键为空，自然拿不到。
        endpoint_keys = ("hqList", "pgi", "resi", "page", "user", "icon", "res", "log", "lhb",
                         "his", "article", "px", "upchina", "hotfix", "kh", "userData", "pcWeb")
        endpoints = {k: obj.get(k) for k in endpoint_keys if isinstance(obj, dict) and obj.get(k)} if obj else {}
        return {
            "url": url,
            "nodes": uniq,
            "default_ip": (obj.get("defIP") if isinstance(obj, dict) else None),
            "errcode": (obj.get("errcode") if isinstance(obj, dict) else None),
            "endpoints": endpoints,
            "raw": text[:2000],
            "note": "节点动态轮换，勿写死；拿到节点不等于能调 Cmd 3007/2103，见 socket-protocol.md §9",
        }

    # ---------- 通用调用 ----------
    def call(self, api: str, **kwargs) -> Dict[str, Any]:
        """按 api 名调用，返回完整 JSON（dict）。

        例如：c.call("plate_info", PlateID="801001", Date="2026-12-03")
        """
        if api not in APIS:
            raise KPLApiError(f"未知接口 {api}，可用：{', '.join(APIS)}")
        spec = APIS[api]
        missing = [k for k in spec["required"] if not kwargs.get(k)]
        if missing:
            raise KPLApiError(f"{api} 缺少参数：{', '.join(missing)}")

        legacy = bool(spec.get("legacy_ver"))
        params: Dict[str, Any] = {
            "a": spec["a"],
            "c": spec["c"],
            "apiv": self.cfg["apiv_legacy"] if legacy else self.cfg["apiv"],
            "PhoneOSNew": self.cfg["phone_os_new_legacy"] if legacy else self.cfg["phone_os_new"],
            "DeviceID": self.cfg["device_id"],
            "VerSion": self.cfg["version_legacy"] if legacy else self.cfg["version"],
        }
        # 2026-12-05 抓包命中的历史接口：客户端版本为 w50 / 6.5.30.0 / PhoneOSNew=2，
        # 与旧接口不同。实测这些参数服务端并不校验（极简参数也能返回），按抓包原样还原最稳。
        for src, dst in (("fixed_apiv", "apiv"), ("fixed_version", "VerSion"),
                         ("fixed_phone_os", "PhoneOSNew")):
            if spec.get(src):
                params[dst] = spec[src]
        # GetPanKou 抓包里同时出现 'Apiv' 与 'apiv'，保留原样以防服务端校验
        if api == "plate_pankou":
            params["Apiv"] = self.cfg["apiv"]
        if spec.get("auth"):
            if not self.cfg.get("token"):
                raise KPLApiError(f"{api} 需要 Token，请先配置（kpl_fetch.py init 或 KPL_TOKEN）")
            params["Token"] = self.cfg["token"]
            if self.cfg.get("user_id"):
                params["UserID"] = self.cfg["user_id"]

        allowed = set(spec["required"]) | set(spec["optional"])
        for k, v in kwargs.items():
            if k in allowed and v is not None:
                params[k] = v
        # 默认值
        # 2026-12-03 实测：plate_info 的 Date、lhb_list 的 index/st 服务端一律忽略，
        # 保留仅为兼容旧调用。历史回溯请用 stock_lhb_dates 的 Time 参数（已验证有效）。
        if api == "stock_lhb_dates":
            params.setdefault("Type", 0)
        if api == "lhb_list":
            params.setdefault("index", 0)
            params.setdefault("st", 300)
        # 2026-12-05 整合的 HisHomeDingPan 系列默认值（沿用原 fetch_*.py 的取值）
        if api == "market_capacity":
            params.setdefault("Type", "0")
        if api == "market_sentiment":
            params.setdefault("Index", "0")
            params.setdefault("st", "1000")
        # 2026-12-05 盘面亮点：st=条数上限（抓包 20，实测 100 可拿当日全部），默认尽量拿全
        if api == "pmsl_pmld":
            params.setdefault("Index", "0")
            params.setdefault("st", "100")
        # 2026-12-08 首页/复盘总览：View 控制 1~11 个模块，抓包是全给，默认同样全给
        if api == "home_getinfo":
            params.setdefault("View", "1,2,3,4,5,6,7,8,9,10,11")
        # 2026-12-06 平均股价分时：默认 StockID=SH880003（用户唯一目标指数）
        # 2026-12-14 涨停表现升级新版：Is_New=1 是返回 14 元素（13 指标）的唯一开关
        #   （实测 apiv/VerSion 均不影响项数，只 Is_New 控制）。默认带上，才有四板/五板细分。
        if api == "zt_expression":
            params.setdefault("Is_New", "1")
        if api == "zs_trend":
            params.setdefault("StockID", "SH880003")
        # 2026-12-06 指数K线：默认平均股价日K、Index=0、st=600（够一年多）
        if api == "zs_kline":
            params.setdefault("StockID", "SH880003")
            params.setdefault("Type", "d")
            params.setdefault("Index", "0")
            params.setdefault("st", "600")
        # 2026-12-08 情绪分时曲线：mode 是区分当日/近5日的业务参数，按接口给默认值
        if api == "sentiment_chart_today":
            params.setdefault("mode", "today")
        if api == "sentiment_chart_five_days":
            params.setdefault("mode", "five_days")
        # 2026-12-15 破板个股：Type=5 状态码、st=50 取全该层（缺 st 只返9条）；
        #   PidType(1~4 连板层级) 由调用方指定，缺省给首板。
        if api == "broken_stocks":
            params.setdefault("Type", "5")
            params.setdefault("st", "50")
            params.setdefault("PidType", "1")

        if self.verbose:
            print(f"[KPL] {api} -> {spec['host']} {params}", flush=True)
        result = self._call_with_today_fallback(spec, params)
        if api == "zt_expression":
            self._fold_zt_expression(result)   # 新版13指标→老版11指标，原版存 info_v2
        return result

    # ---------- 涨停表现新旧口径归一化（2026-12-14）----------
    # 新版 Is_New=1 返回 info=13 指标+描述（家数4→5项、晋级率3→4项、其余后移2位），
    # 老版返回 11 指标+描述。下游（profit.py / _emotion_fetch_day / 文档索引）全按老版 11 项读，
    # 故在此把 13 指标折叠回 11：高度板=四板+五板+，三板晋级率取新版“三板→四板”，
    # 去掉“四板→五板”，炸板率/昨三项前移2位。原始 14 元素另存 info_v2（含全部细分），
    # 按需取用；老版 12 元素输入则原样返回（幂等）。
    # ⚠️ 三板晋级率口径与老版不同（老=合并高度板，新=三进四单档），见上方 APIS 注释。
    @staticmethod
    def _fold_zt_expression(data: dict) -> dict:
        if not isinstance(data, dict):
            return data
        info = data.get("info")
        if not isinstance(info, list) or len(info) < 13:
            return data                      # 老版 12 元素：无需折叠
        desc = info[-1] if isinstance(info[-1], str) else ""
        vals = info[:-1] if desc else info    # 13 个指标（去掉描述）
        if len(vals) < 13:
            return data
        b1, b2, b3, b4, b5 = vals[0], vals[1], vals[2], vals[3], vals[4]
        promo, promo2, promo3, promo4 = vals[5], vals[6], vals[7], vals[8]
        broken, yzt, ylt, yzt_break = vals[9], vals[10], vals[11], vals[12]
        data["info_v2"] = list(info)          # 保留新版原始（含四板/五板细分+描述）
        # 折叠为老版 11 指标：一板/二板/三板/高度板/连板晋级率/二板晋级率/三板晋级率/炸板率/昨涨停/昨连板/昨炸板
        def num(x):
            try:
                return x + 0
            except TypeError:
                return x
        height = num(b4) + num(b5) if isinstance(b4, (int, float)) and isinstance(b5, (int, float)) else (b4 or b5)
        data["info"] = [b1, b2, b3, height, promo, promo2, promo3, broken, yzt, ylt, yzt_break]
        if desc:
            data["info"].append(desc)
        return data

    # ---------- 当日主域回退（2026-12-07）----------
    # 背景：his 历史子域（apphis）的「当日」数据要盘后 1~3h 才入库，收盘后查当天会
    #   返回 errcode=1020 或业务空；而 hq 主域（apphwhq）有实时当天数据。
    #   实测 12-07 19:25：zt_tianti 主域 16 题材 / plate_history 8 字段 / pmsl_pmld 39 条。
    # 陷阱：主域**忽略 Date/Day 参数**，永远返回最新交易日（用 Date=12-04 问也回 12-07）。
    #   因此回退结果必须校验响应日期 == 请求日期，否则丢弃，绝不污染历史序列。
    # 触发条件：仅 his 子域接口；原调用抛错(1020)或业务字段全空时才回退；
    #   请求里没有日期参数（如 zs_kline）不回退。可用 cfg.today_fallback=False 关闭。
    @staticmethod
    def _biz_empty(spec: Dict[str, Any], data: Any) -> bool:
        if not isinstance(data, dict):
            return True
        keys = spec.get("result") or []
        if not keys:
            return False
        return all(data.get(k) in (None, "", [], {}) for k in keys)

    def _call_with_today_fallback(self, spec: Dict[str, Any], params: Dict[str, Any]):
        if not self.cfg.get("today_fallback", True) or spec.get("host") != "his":
            return self._post(spec["host"], params)
        primary_err = None
        data = None
        try:
            data = self._post(spec["host"], params)
        except KPLApiError as e:
            primary_err = e
        if primary_err is None and not self._biz_empty(spec, data):
            return data
        req_date = str(params.get("Date") or params.get("Day") or "")[:10]
        if not req_date or "-" not in req_date:
            if primary_err:
                raise primary_err
            return data
        try:
            alt = self._post("hq", params)
        except KPLApiError:
            if primary_err:
                raise primary_err
            return data
        got = str(alt.get("Date") or alt.get("date") or "")[:10]
        if got == req_date and not self._biz_empty(spec, alt):
            if self.verbose:
                print(f"[KPL] his 无 {req_date} 当日数据 → hq 主域回退命中 "
                      f"(a={spec.get('a')})", flush=True)
            return alt
        # 主域返回的是别的日期（忽略 Date），丢弃，避免把今日数据冒充历史
        if primary_err:
            raise primary_err
        return data

    def extract(self, api: str, data: Dict[str, Any]) -> Any:
        """从响应里取业务字段；单字段直接返回值，多字段返回 dict。"""
        keys = APIS[api]["result"]
        vals = {k: data.get(k) for k in keys}
        if all(v in (None, "", []) for v in vals.values()):
            raise KPLApiError(
                f"{api} 返回空数据，可能 Token/DeviceID 失效、接口改版或非交易时段。"
                f"响应前 300 字：{json.dumps(data, ensure_ascii=False)[:300]}"
            )
        return vals[keys[0]] if len(keys) == 1 else vals

    # ---------- 语义化封装 ----------
    def plate_info_rows(self, plate_id: str, date: Optional[str] = None) -> tuple:
        """返回 (date_str, list[dict])。

        列名兼容 kplmrg.py，并补上顶层时间元信息（Date 参数实测无效，
        服务端返回的 Date/Min/Max 才是这份快照的真实时间口径）。
        """
        kw = {"PlateID": str(plate_id)}
        if date:
            kw["Date"] = date
        d = self.call("plate_info", **kw)
        date_str = d.get("Date") or date or ""
        meta = {
            "数据日期": d.get("Date"),
            "快照时间戳": d.get("Time"),
            "数据起始": d.get("Min"),
            "数据截止": d.get("Max"),
        }
        raw = d.get("List") or []
        # 实测：List 是「一维 8 元素数组」，整个数组就是一行指标
        # （原 kplmrg.py 的 pd.DataFrame([result], columns=...) 正是此意）。
        # 只有 son_plate / stock_plates 的 List 才是二维多行。
        if raw and isinstance(raw[0], (list, tuple)):
            rows = [_zip_cols(PLATE_INFO_COLS, x) for x in raw]
        elif raw:
            rows = [_zip_cols(PLATE_INFO_COLS, raw)]
        else:
            rows = []
        for r in rows:
            r.update(meta)
        return date_str, rows

    def plate_history_rows(self, plate_id: str, date: str,
                           rstart: str = "", rend: str = "") -> tuple:
        """返回 (数据日期, list[dict], meta) —— 板块某一天的历史全景指标。

        2026-12-05 用户抓包命中：历史页走 apphis.kaipanla.com（独立域名），
        a/c 与当日 plate_info 相同，但 Date 参数在这里真正生效。
        - Date 必填 YYYY-MM-DD；不同交易日返回不同 List（非回显）。
        - RStart/REnd 可选，盘中时间区间 HHMM（如 0930/1000），留空=全天。
        - 无需 Token/UserID/DeviceID（实测去掉或乱写都照常返回）。
        - 非交易日 / 未来 / 无数据日：errcode=1020 或 List=[]，由调用方决定跳过。
        List 与 plate_info 同为 8 元素一维数组，复用 PLATE_INFO_COLS（含已忽略的第 5 列）。
        meta 额外带 MinDay（该板块最早可用历史日）、Min/Max（盘中区间）、快照时间戳。
        """
        kw: Dict[str, Any] = {"PlateID": str(plate_id), "Date": date}
        if rstart:
            kw["RStart"] = rstart
        if rend:
            kw["REnd"] = rend
        d = self.call("plate_history", **kw)
        meta = {
            "数据日期": d.get("Date"),
            "数据起始": d.get("Min"),
            "数据截止": d.get("Max"),
            "最早可用日": d.get("MinDay"),
            "快照时间戳": d.get("Time"),
        }
        raw = d.get("List") or []
        if raw and isinstance(raw[0], (list, tuple)):
            rows = [_zip_cols(PLATE_INFO_COLS, x) for x in raw]
        elif raw:
            rows = [_zip_cols(PLATE_INFO_COLS, raw)]
        else:
            rows = []
        for r in rows:
            r.update(meta)
        return str(d.get("Date") or date), rows, meta

    def plate_pankou_row(self, plate_id: str) -> Dict[str, Any]:
        d = self.call("plate_pankou", StockID=str(plate_id))
        raw = d.get("pankou") or []
        return _zip_cols(PANKOU_COLS, raw)

    def stock_plate_rows(self, stock_id: str) -> List[Dict[str, Any]]:
        d = self.call("stock_plates", StockID=_pure_code(stock_id))
        raw = d.get("info") or []
        return [x if isinstance(x, dict) else _zip_cols(STOCK_PLATE_COLS, x) for x in raw]

    def lhb_list(self) -> tuple:
        """返回 (数据日期, 股票列表, 元信息)。

        index/st 实测无效，服务端一次返回全量；Total 才是总数。
        """
        d = self.call("lhb_list")
        meta = {
            "总数": d.get("Total"),
            "后台计数(已忽略)": d.get("Count"),
            "用户类型": d.get("UserType"),
        }
        return str(d.get("Time") or ""), list(d.get("list") or []), meta

    def lhb_detail(self, stock_id: str, time: Optional[str] = None) -> Dict[str, Any]:
        """个股龙虎榜完整详情（22 个顶层字段 + 席位买卖明细）。

        原 kplmrg.py 只取了 OnTimeList，这里全部保留。
        `time` 实测可回溯历史（如 2022-11-29），不传则取最近一次上榜。
        """
        kw = {"StockID": _pure_code(stock_id)}
        if time:
            kw["Time"] = time
        return self.call("stock_lhb_dates", **kw)

    def lhb_dates(self, stock_id: str) -> List[str]:
        d = self.call("stock_lhb_dates", StockID=_pure_code(stock_id))
        return [str(x) for x in (d.get("OnTimeList") or [])]

    def parent_plate(self, plate_id: str) -> str:
        return str(self.call("parent_plate", StockID=str(plate_id)).get("ParentPlateCode") or "")

    def son_plates(self, plate_id: str) -> List[Any]:
        return list(self.call("son_plate", PlateID=str(plate_id)).get("List") or [])

    # ---------- 2026-12-05 整合自 D:/QClaw/stock/fetch_*.py ----------
    def index_rows(self, date: str) -> List[Dict[str, Any]]:
        """指数行情（GetZsReal）：返回 4 大指数的日期/代码/名称/点位/涨跌幅/成交额。"""
        d = self.call("index_data", Day=date)
        raw = d.get("StockList") or []
        rows = []
        for x in raw:
            if not isinstance(x, dict):
                continue
            rows.append({
                "日期": date,
                "指数代码": x.get("StockID"),
                "指数名称": x.get("prod_name"),
                "最新价": x.get("last_px"),
                "涨跌额": x.get("increase_amount"),
                "涨跌幅": x.get("increase_rate"),
                "成交额": x.get("turnover"),
            })
        return rows

    def capacity_row(self, date: str, type_: str = "0") -> Dict[str, Any]:
        """市场量能（MarketCapacity）：汇总一行。原始 241 点分时可用 call() 取 info.trends。

        type_（2026-12-08 用户抓包确认差异）：
          - "0"（默认，历史口径）：不含北交所，与四大指数成交额 zs_kline.bal 精确对齐（12-04=20232亿）。
          - "4"（app 页面口径）：含北交所全市场，12-04=20403亿 / 12-07=15852亿。
        两者变化率几乎一致（12-07 缩量 -22.19% vs -22.3%），量能档位判定不受影响，仅绝对数差 100~170亿。
        """
        d = self.call("market_capacity", Date=date, Type=type_)
        info = d.get("info") or {}
        return {
            "日期": info.get("date") or date,
            "口径Type": type_,
            "今日量能": info.get("last"),
            "昨日量能": info.get("s_zrcs"),
            "量能描述": info.get("yclnstr"),
            "颜色标识": info.get("color"),
            "量能变化率": info.get("csbl"),
            "快照时间戳": info.get("time"),
        }

    def capacity_trends(self, date: str, type_: str = "0") -> List[Dict[str, Any]]:
        """市场量能分时（info.trends）：每点 9 元素位置数组，未逐列确认含义故原样保留。

        type_ 口径同 capacity_row（"0" 不含北交所/"4" 含北交所 app 口径）。
        """
        d = self.call("market_capacity", Date=date, Type=type_)
        info = d.get("info") or {}
        out = []
        for i, row in enumerate(info.get("trends") or []):
            r = {"日期": info.get("date") or date, "口径Type": type_, "时点": row[0] if row else ""}
            for j, v in enumerate(list(row)[1:], 1):
                r[f"值{j}"] = v
            out.append(r)
        return out

    def sentiment_rows(self, st: str = "1000") -> tuple:
        """市场情绪历史序列（ChangeStatistics）：返回 (提示文案, rows)，一行一日。"""
        d = self.call("market_sentiment", st=str(st))
        rows = []
        for x in (d.get("info") or []):
            if not isinstance(x, dict):
                continue
            rows.append({
                "日期": x.get("Day"),
                "情绪强度": x.get("strong"),
                "涨停家数": x.get("ztjs"),
                "连板高度": x.get("lbgd"),
                "大幅回撤": x.get("df_num"),
            })
        return str(d.get("tip") or ""), rows

    def weight_rows(self, date: str) -> tuple:
        """权重表现（WeightPerformance）：返回 (上涨板块 rows, 下跌板块 rows)。"""
        d = self.call("weight_perf", Day=date)
        info = d.get("info") or {}

        def build(items, up: bool) -> List[Dict[str, Any]]:
            out = []
            for x in (items or []):
                if not isinstance(x, (list, tuple)) or len(x) < 6:
                    continue
                side = "领涨" if up else "领跌"
                out.append({
                    "日期": date, "方向": "上涨" if up else "下跌",
                    "板块代码": x[0], "板块名称": x[1], "板块涨跌幅": x[2],
                    f"{side}股代码": x[3], f"{side}股名称": x[4], f"{side}股涨跌幅": x[5],
                })
            return out

        return build(info.get("SZ"), True), build(info.get("XD"), False)

    def zhangfu_rows(self, date: str) -> tuple:
        """涨跌幅统计（HisZhangFuDetail）：返回 (汇总 dict, 各区间家数 rows)。"""
        d = self.call("zhangfu_detail", Day=date)
        info = d.get("info") or {}
        summary = {
            "日期": d.get("date") or date,
            "涨停家数": info.get("ZT"), "实际涨停": info.get("SJZT"), "ST涨停": info.get("STZT"),
            "跌停家数": info.get("DT"), "实际跌停": info.get("SJDT"), "ST跌停": info.get("STDT"),
            "上涨家数": info.get("SZJS"), "下跌家数": info.get("XDJS"),
            "上证量能": info.get("szln"), "全市场量能": info.get("qscln"),
            "上证昨日量能": info.get("s_zrcs"), "全市场昨日量能": info.get("q_zrcs"),
            "市场情绪": info.get("sign"),
        }
        dist = []
        for k in sorted((k for k in info if str(k).lstrip("-").isdigit()), key=lambda x: int(x)):
            dist.append({"日期": date, "涨跌幅区间": k, "股票数量": info[k]})
        return summary, dist

    def market_zdtj_rows(self, date: str) -> tuple:
        """涨跌统计（MarketZDTJ）：返回 (汇总 dict, 各区间家数 rows)。

        与 zhangfu_rows 区别：无量能/情绪字段，但含 ±11 档（20cm 涨跌停），
        info 31 键。Date 参数（非 Day），w50/6.5.30/Is_New=1。

        ⚠️ 2026-12-08 21:52 实测 `Date=2026-12-08` 仍 1020 —— 当日取不到，跟 zt_expression 同批等入库。
        ⚠️ `SZJS`/`XDJS` 与 ±档位求和不相等（12-07：正档合计 1503 vs SZJS 1556），要家数直接读 SZJS。
        """
        d = self.call("market_zdtj", Date=date, Is_New="1")
        info = d.get("info") or {}
        summary = {
            "日期": d.get("date") or date,
            "涨停家数": info.get("ZT"), "实际涨停": info.get("SJZT"), "ST涨停": info.get("STZT"),
            "跌停家数": info.get("DT"), "实际跌停": info.get("SJDT"), "ST跌停": info.get("STDT"),
            "上涨家数": info.get("SZJS"), "下跌家数": info.get("XDJS"),
        }
        dist = []
        for k in sorted((k for k in info if str(k).lstrip("-").isdigit()), key=lambda x: int(x)):
            dist.append({"日期": date, "涨跌幅区间": k, "股票数量": info[k]})
        return summary, dist

    def mood_breadth_row(self) -> Dict[str, Any]:
        """情绪页市场宽度（MoodNumCount@MarketMood@l2，当日实时、免 Token）：返回一行。

        一次拿到 上涨/下跌/涨停/跌停家数 + 当日/昨日量能 + 量能变化率 + 颜色标识，
        是 his 域 market_zdtj（当日 1020 等入库）的**当日实时替代**。
        ⚠️ 2026-12-14 实测：与 home_getinfo 打板核心、market_sentiment.ztjs 三源逐字一致
           （涨停50/跌停6/上涨3743/下跌1673）。接口无行情时间戳，记本机接收时间。
        ⚠️ 报告标注待核实：qscln/q_zrcs 币种单位·缩放·市场范围、bl 是同比还是环比、
           color 对应哪条曲线——一律原样保留、不硬填含义、不参与档位判定。
        """
        d = self.call("mood_breadth")
        b = d.get("list") or {}
        if not isinstance(b, dict) or not b:
            raise KPLApiError("mood_breadth 返回 list 为空（报告坑：缺 User-Agent 会 errcode=0 但空表）")
        return {
            "数据日期": "",
            "接收时间": time.strftime("%Y-%m-%d %H:%M:%S"),
            "上涨家数": b.get("SZJS"), "下跌家数": b.get("XDJS"),
            "涨停家数": b.get("ZTJS"), "跌停家数": b.get("DTJS"),
            "实际量能": b.get("qscln"), "昨日量能": b.get("q_zrcs"),
            "量能变化率": b.get("bl"), "颜色标识": b.get("color"),
        }

    def mood_limits_row(self) -> Dict[str, Any]:
        """情绪页涨跌停核对（RiseFallAnalysis@HomeDingPan@l2，当日实时、免 Token）：返回一行。

        info 每行 [涨停, 跌停, ...]；报告实测 [47,7,…] 与 mood_breadth.ZTJS/DTJS 交叉吻合，
        12-14 实测 [50,6,44,4,45.6522,42,"2026-12-14"]。第 0/1 列已坐实，第 2~5 列
        报告未给含义 → 原样保留、标待确认，不猜口径。
        """
        d = self.call("mood_limits")
        info = d.get("info") or []
        row = info[0] if info and isinstance(info[0], (list, tuple)) else []
        if not row:
            raise KPLApiError("mood_limits 返回 info 为空（报告坑：缺 User-Agent 会 errcode=0 但空表）")
        out = {
            "数据日期": row[6] if len(row) > 6 else "",
            "接收时间": time.strftime("%Y-%m-%d %H:%M:%S"),
            "涨停家数": row[0] if len(row) > 0 else None,
            "跌停家数": row[1] if len(row) > 1 else None,
        }
        for i, v in enumerate(list(row)[2:6], start=3):
            out[f"第{i}列"] = v
        return out

    # ---------- 涨跌分布 21 档（AppNews Type=70 收盘播报，2026-12-14）----------
    # 键位与 zhangfu_detail.info / market_zdtj.info 完全同口径：
    #   1..10 = 上涨各档（不含涨停）、0 = 平盘、-1..-10 = 下跌各档（不含跌停），
    #   ZT/DT = 涨停/跌停家数，SJZT/SJDT = 实际涨停/实际跌停，SZJS/XDJS = 上涨/下跌家数。
    # 自洽校验（实测 12-11/12-14 均成立）：sum(1..10) + ZT == SZJS；sum(-1..-10) + DT == XDJS。
    _DIST_UP = [str(i) for i in range(10, 0, -1)]      # 涨 10 档→1 档
    _DIST_DOWN = [str(-i) for i in range(1, 11)]       # 跌 1 档→10 档
    # App 页面上只显示 4 档（2026-12-14 用户确认）：
    #   上涨三档 = 第1~3档 / 第4~7档 / 第8~10档，加上 0 = 平盘档。
    #   即 10 个上涨档按 3+4+3 折叠，下跌侧同理镜像（-1~-3 / -4~-7 / -8~-10）。
    _DIST_FOLD = [("涨1-3档", [1, 2, 3]), ("涨4-7档", [4, 5, 6, 7]), ("涨8-10档", [8, 9, 10]),
                  ("跌1-3档", [-1, -2, -3]), ("跌4-7档", [-4, -5, -6, -7]),
                  ("跌8-10档", [-8, -9, -10])]

    @staticmethod
    def _parse_dist_item(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """把一条 AppNews 条目解析成分布行；不含 ZDTJ_info 则返回 None。"""
        p0 = item.get("Param0") or ""
        if "ZDTJ_info" not in p0:
            return None
        try:
            info = (json.loads(p0) or {}).get("ZDTJ_info") or {}
        except Exception:                              # noqa: BLE001
            return None
        if not info:
            return None
        ts = item.get("Time")
        try:
            dt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ts)))
        except Exception:                              # noqa: BLE001
            dt = ""
        row: Dict[str, Any] = {
            "日期": dt[:10], "播报时间": dt[11:], "新闻ID": item.get("ID"),
            "上涨家数": info.get("SZJS"), "下跌家数": info.get("XDJS"),
            "涨停家数": info.get("ZT"), "跌停家数": info.get("DT"),
            "实际涨停": info.get("SJZT"), "实际跌停": info.get("SJDT"),
        }
        # 页面口径 4 档（3+4+3 折叠 + 平盘）
        KPLClient.fill_dist_fold(row, info)
        row["平盘档"] = info.get("0")
        for k in KPLClient._DIST_UP:
            row["涨%s档" % k] = info.get(k)
        row["平盘档"] = info.get("0")
        for k in KPLClient._DIST_DOWN:
            row["跌%s档" % k.lstrip("-")] = info.get(k)
        # 自洽校验：分档合计 + 涨跌停 = 涨跌家数
        try:
            up = sum(int(info.get(k) or 0) for k in KPLClient._DIST_UP) + int(info.get("ZT") or 0)
            dn = sum(int(info.get(k) or 0) for k in KPLClient._DIST_DOWN) + int(info.get("DT") or 0)
            row["分档核对"] = "OK" if (up == int(info.get("SZJS") or -1)
                                    and dn == int(info.get("XDJS") or -1)) else "差异"
        except Exception:                              # noqa: BLE001
            row["分档核对"] = ""
        return row

    @staticmethod
    def fill_dist_fold(row: Dict[str, Any], info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """补齐页面 4 档合计。info 为原始 ZDTJ_info；缺省时从行内的「涨N档/跌N档」回算
        （用于读旧版留档 CSV，避免历史文件缺列）。"""
        for name, keys in KPLClient._DIST_FOLD:
            if row.get(name) not in (None, "", "None"):
                continue
            try:
                if info is not None:
                    row[name] = sum(int(info.get(str(k)) or 0) for k in keys)
                else:
                    pfx = "涨" if name.startswith("涨") else "跌"
                    row[name] = sum(int(row.get("%s%d档" % (pfx, abs(k))) or 0) for k in keys)
            except Exception:                          # noqa: BLE001
                row[name] = None
        return row

    def mood_dist_scan(self, max_pages: int = 70, st: int = 15) -> List[Dict[str, Any]]:
        """翻页扫 AppNews，收集**所有**含 ZDTJ_info 的收盘播报，按日期升序返回。

        实测 2026-12-14：每页 15 条、Index 步长 15，退 ~65 页可覆盖约 42 个交易日
        （2026-10-16~12-14），每交易日恰 1 条（15:05~15:12）。
        """
        found: Dict[str, Dict[str, Any]] = {}
        for page in range(max_pages):
            d = self.call("mood_dist", Index=str(page * st), st=str(st))
            items = d.get("List") or []
            if not items:
                break
            for it in items:
                row = self._parse_dist_item(it)
                if row and row["日期"] and row["日期"] not in found:
                    found[row["日期"]] = row
        return [found[k] for k in sorted(found)]

    def mood_dist_row(self, date: Optional[str] = None, max_pages: int = 70) -> Dict[str, Any]:
        """取某一交易日的涨跌分布 21 档（默认最新一条）。

        ⚠️ 该接口不是「按日期查」，只能翻页找当天的收盘播报 → 指定历史日期会从头翻页，
           已找到即停；超出自带回溯窗口（约 42 个交易日）则报错，不做静默兜底。
        """
        if not date:
            d = self.call("mood_dist", Index="0", st="15")
            for it in d.get("List") or []:
                row = self._parse_dist_item(it)
                if row:
                    return row
            raise KPLApiError("mood_dist 首屏无收盘播报（可能未到 15:05，或当日休市）")
        target = date.replace("/", "-")
        for page in range(max_pages):
            d = self.call("mood_dist", Index=str(page * 15), st="15")
            items = d.get("List") or []
            if not items:
                break
            for it in items:
                row = self._parse_dist_item(it)
                if row and row["日期"] == target:
                    return row
            # 已翻过目标日（按时间倒序），提前结束
            last_dt = time.strftime("%Y-%m-%d", time.localtime(int(items[-1]["Time"])))
            if last_dt < target:
                break
        raise KPLApiError("mood_dist 未找到 %s 的收盘播报（AppNews 只自带约 42 个交易日回溯窗口，"
                          "更早请用 zhangfu_detail/market_zdtj）" % target)

    def tab_summary_row(self, date: str) -> Dict[str, Any]:
        """市场情绪标签汇总（GetTabSummary）：展平成一行。

        ⚠️ 日期参数是小写 `date`（大写 Date/Day 一律 1020），本接口用 HisMarketSentiment controller。
        三段字段：market{大盘涨跌%,量能(含北交所=Type4口径),量能变化率%}、
        sentiment{情绪值,情绪标签}、boardStrength{板块强度数,板块回撤数}。
        当日 his/hq 均未入库报 1020，历史日期正常。
        """
        d = self.call("tab_summary", date=date)
        m = d.get("market") or {}
        s = d.get("sentiment") or {}
        b = d.get("boardStrength") or {}
        return {
            "日期": d.get("date") or date,
            "大盘涨跌": m.get("changePct"), "量能": m.get("predictVolume"), "量能变化": m.get("predictChange"),
            "情绪值": s.get("value"), "情绪标签": s.get("sign"),
            "板块强度数": b.get("count"), "板块回撤数": b.get("drawbackNum"),
        }

    def daban_head_row(self, date: str) -> Dict[str, Any]:
        """打板头信息/封板率对比（HisDaBanHeadInfo）：返回 nums 六指标一行。

        t=当日（含ST，=MarketZDTJ ZT/DT）；l=上一交易日（去ST实际涨跌停，=SJZT/SJDT，用户2026-12-08确认）。
        tFengBan=当日封板率（=1−炸板率，已与 zt_expression.info[7] 交叉验证一致）；
        lFengBan=上一交易日封板率。⚠️ t含ST/l去ST口径不对称。his 当日未入库报 1020。
        """
        d = self.call("daban_head", Day=date)
        n = d.get("nums") or {}
        return {
            "日期": date,
            "当日涨停": n.get("tZhangTing"), "当日封板率": n.get("tFengBan"), "当日跌停": n.get("tDieTing"),
            "对照日涨停": n.get("lZhangTing"), "对照日封板率": n.get("lFengBan"), "对照日跌停": n.get("lDieTing"),
        }

    def zt_expression_row(self, date: str) -> Dict[str, Any]:
        """涨停表现（ZhangTingExpression）：12 元素 = 11 指标 + 末尾描述文本。"""
        d = self.call("zt_expression", Day=date)
        raw = list(d.get("info") or [])
        cols = ["一板", "二板", "三板", "高度板", "连板晋级率", "二板晋级率", "三板晋级率",
                "炸板率", "昨日涨停今表现", "昨日连板今表现", "昨日炸板今表现"]
        desc = raw[-1] if raw and isinstance(raw[-1], str) else ""
        vals = raw[:-1] if desc else raw
        row = {"日期": date, "描述": desc}
        for i, v in enumerate(vals):
            row[cols[i] if i < len(cols) else f"指标{i+1}"] = v
        return row

    def tianti_rows(self, date: str) -> tuple:
        """涨停天梯（GetZhangTingTianTi_W47）：返回 (个股分组行, 题材汇总行)。

        StockList 是按连板梯队分组的二维数组，外层每组是一档梯队（第 0 组最高、末组首板，
        中间可能有空组）；内层每行 15 列。展平时保留「梯队」组号与「排名」组内序号。
        ZhuShuList 每行 5 列（题材汇总）。
        """
        d = self.call("zt_tianti", Date=date)
        data_date = d.get("Date") or date
        stock_cols = ["股票代码", "股票名称", "连板数", "首次封板时间", "题材代码", "题材名称",
                      "一字板", "有无题材", "题材涨停家数", "个股流通市值", "题材流通市值",
                      "梯队文本", "T字板", "区间涨停板数", "区间天数"]
        stock_rows: List[Dict[str, Any]] = []
        for gi, group in enumerate(d.get("StockList") or []):
            for ri, raw in enumerate(group or []):
                seq = list(raw or [])
                row: Dict[str, Any] = {"日期": data_date, "梯队": gi, "排名": ri + 1}
                for i, v in enumerate(seq):
                    row[stock_cols[i] if i < len(stock_cols) else f"第{i+1}列"] = v
                if "首次封板时间" in row and isinstance(row["首次封板时间"], (int, float)):
                    try:
                        row["首次封板时间"] = time.strftime(
                            "%Y-%m-%d %H:%M:%S", time.localtime(row["首次封板时间"]))
                    except (ValueError, OSError, OverflowError):
                        pass
                stock_rows.append(row)
        zs_cols = ["题材代码", "题材名称", "涨停家数", "题材流通市值", "成分股代码"]
        zs_rows: List[Dict[str, Any]] = []
        for raw in d.get("ZhuShuList") or []:
            seq = list(raw or [])
            row = {"日期": data_date}
            for i, v in enumerate(seq):
                row[zs_cols[i] if i < len(zs_cols) else f"第{i+1}列"] = v
            zs_rows.append(row)
        return stock_rows, zs_rows

    def sharp_withdrawal_rows(self, date: str) -> tuple:
        """急跌/大面股（SharpWithdrawal）：返回 (个股行, 总数num)。

        info 每行 7 列：[代码, 名称, 当日涨跌幅%, 当日回撤%(收盘相对当日最高),
        当日收盘价, 标志位, 题材串]；接口只给前 10 条，num 为急跌股总数。
        """
        d = self.call("sharp_withdrawal", Day=date, Is_New="1")
        data_date = d.get("date") or date
        cols = ["股票代码", "股票名称", "当日涨跌幅", "当日回撤", "收盘价", "标志位", "题材"]
        rows: List[Dict[str, Any]] = []
        for ri, raw in enumerate(d.get("info") or []):
            seq = list(raw or [])
            row: Dict[str, Any] = {"日期": data_date, "序号": ri + 1}
            for i, v in enumerate(seq):
                row[cols[i] if i < len(cols) else f"第{i+1}列"] = v
            rows.append(row)
        return rows, d.get("num")

    def weather_vane_rows(self, date: str) -> List[Dict[str, Any]]:
        """风向标历史（HisWeatherVane）：返回 top(向上)/bottom(向下) 各3只展平行。

        data_date 以接口回显 day 为准（回溯多日实测回显正确）；每项 [代码,名称,涨跌幅%,题材]。
        与 home 当日 CWeatherVaneList 同源：12-17 bottom 与当日 XD 逐字一致。
        """
        d = self.call("weather_vane_his", Day=date)
        data_date = d.get("day") or date
        if str(d.get("errcode")) not in ("0", "", "None"):
            raise KPLApiError(f"weather_vane_his errcode={d.get('errcode')}")
        cols = ["股票代码", "股票名称", "涨跌幅", "题材"]
        rows: List[Dict[str, Any]] = []
        for side, label in (("top", "向上"), ("bottom", "向下")):
            for i, raw in enumerate(d.get(side) or []):
                seq = list(raw or [])
                row: Dict[str, Any] = {"日期": data_date, "方向": label, "序号": i + 1}
                for j, v in enumerate(seq):
                    row[cols[j] if j < len(cols) else f"第{j+1}列"] = v
                rows.append(row)
        return rows

    def sentiment_chart_today_points(self, date: str) -> List[Dict[str, Any]]:
        """情绪分时曲线-当日（mode=today）：把 points 展平成分钟行。

        ⚠️ 走 his 子域 + 小写 date + HisMarketSentiment controller，当日 his 未入库报 1020，
        历史日期（如 12-07）正常。✅ 2026-12-08 用户页面核对：「值」就是页面**活跃股走势**
        的分钟值（单位 %）。顶层 meta（current/highest/lowest/thresholds/ttag）
        另由 sentiment_chart_today_meta() 返回，不与分钟行混在一起。
        """
        d = self.call("sentiment_chart_today", date=date, mode="today")
        data_date = d.get("date") or date
        rows: List[Dict[str, Any]] = []
        for p in d.get("points") or []:
            rows.append({
                "日期": data_date,
                "时间": p.get("time"),
                "值": p.get("value"),
            })
        return rows

    def sentiment_chart_today_meta(self, date: str) -> Dict[str, Any]:
        """活跃股走势-当日：顶层元信息一行（收盘/最高/最低，当日口径）。"""
        d = self.call("sentiment_chart_today", date=date, mode="today")
        th = d.get("thresholds") or {}
        return {
            "日期": d.get("date") or date,
            "模式": d.get("mode"),
            "当前值": d.get("current"),
            "最高": d.get("highest"),
            "最低": d.get("lowest"),
            "活跃阈值": th.get("active"),
            "冰点阈值": th.get("frozen"),
            "ttag": d.get("ttag"),
        }

    def sentiment_chart_five_days(self) -> tuple:
        """活跃股走势-近5日（mode=five_days，无日期参数）：返回 (每日 meta, 分钟行)。

        顶层 highest/lowest 为 **5 日全局**（非当日），摊到每日 meta 的「最高/最低」；
        每日 current（活跃股走势收盘值）放该日 meta。
        ⚠️ 与 today 的当日极值口径不同，勿混。
        """
        d = self.call("sentiment_chart_five_days", mode="five_days")
        th = d.get("thresholds") or {}
        meta_rows: List[Dict[str, Any]] = []
        point_rows: List[Dict[str, Any]] = []
        for day in d.get("days") or []:
            dd = day.get("date")
            meta_rows.append({
                "日期": dd,
                "当前值": day.get("current"),
                "5日最高": d.get("highest"),
                "5日最低": d.get("lowest"),
                "模式": d.get("mode"),
            })
            for p in day.get("points") or []:
                point_rows.append({
                    "日期": dd,
                    "时间": p.get("time"),
                    "值": p.get("value"),
                })
        return meta_rows, point_rows

    def sentiment_tip_row(self) -> Dict[str, Any]:
        """情绪提示文案+阈值（GetSentimentTip）：一行。

        ⚠️ tip 原文「盘中情绪>2%代表短线活跃，<-1%代表冰点」坐实了
        activeThreshold=2 / frozenThreshold=-1 的含义，且证明 sentiment_chart 的
        value/current 单位是 %。本接口无日期参数、走 l2 域、需 Token。
        """
        d = self.call("sentiment_tip")
        return {
            "提示文案": d.get("tip"),
            "活跃阈值": d.get("activeThreshold"),
            "冰点阈值": d.get("frozenThreshold"),
            "ttag": d.get("ttag"),
        }

    def l2_date_show_hid_row(self) -> Dict[str, Any]:
        """客户端配置开关（L2DateShowHid）：展平成一行，全部字段原样保留、标待确认。

        ⚠️ 本接口不含任何行情数据，仅为抓包档案完整而收录；字段含义用户明确不知、不拍板。
        hiddleVolume 是外盘品种代码列表，用逗号拼成一个字符串放一行。
        """
        d = self.call("l2_date_show_hid")
        vol = d.get("hiddleVolume") or []
        return {
            "DC": d.get("DC"), "ZM": d.get("ZM"), "MX": d.get("MX"), "DL": d.get("DL"), "KZ": d.get("KZ"),
            "TYDDC": d.get("TYDDC"), "TYDZM": d.get("TYDZM"),
            "创业板状态": d.get("CYBState"), "_PH全状态": d.get("PH_AllState"),
            "提示标题": d.get("Title"), "标题日期": d.get("Title_Date"),
            "港股提示": d.get("HKNotice"), "港股提示日期": d.get("HKNoticeDate"),
            "隐藏品种": ",".join(str(x) for x in vol), "ttag": d.get("ttag"),
        }

    def module_versatile_blocks(self) -> Dict[str, Any]:
        """当日盯盘聚合（ModuleVersatile）：把 6 个块分别展平成行，返回 {块名: rows/dict}。

        ⚠️ 无日期参数、走 l2 域、需 Token，返回当日实时（抓包 day=2026-12-08）。
        块名全称（2026-12-08 用户核对页面确认）：
        - JJZTWM = 竞价涨停委买：list 每行 [代码, 名称, 金额(疑封单额), 涨幅%]，展平成行；day 为数据日期。
        - PZLD   = 市场雷达：list 每行是 dict（status/content/stockid/LBstatus 等），原样展平 + num 总数。
        - WPQC   = 尾盘抢筹：List 每行 7 列（脱敏代码/名称 + 金额 + 时间戳），原样保留。
        - JJYDBK = 竞价异动板块 / JJYDGG = 竞价异动个股 / JJYDGG2 = 竞价异动个股2：
          需积分开通权限，默认账号看不了，List=[] + isHide 是权限位而非「今日无异动」。
        """
        d = self.call("module_versatile")
        out: Dict[str, Any] = {"快照时间": d.get("time")}
        jj = d.get("JJZTWM") or {}
        out["JJZTWM"] = [{
            "日期": jj.get("day"), "股票代码": r[0], "股票名称": r[1],
            "金额": r[2] if len(r) > 2 else None, "涨幅": r[3] if len(r) > 3 else None,
        } for r in (jj.get("list") or []) if isinstance(r, (list, tuple))]
        pz = d.get("PZLD") or {}
        out["PZLD"] = list(pz.get("list") or [])
        out["PZLD_total"] = pz.get("num")
        wp = d.get("WPQC") or {}
        out["WPQC"] = list(wp.get("List") or [])
        out["WPQC_day"] = wp.get("Day")
        # 空块也保留，便于调用方知道接口结构完整
        for blk in ("JJYDBK", "JJYDGG", "JJYDGG2"):
            out[blk] = d.get(blk) or {}
        return out

    def home_getinfo_blocks(self) -> Dict[str, Any]:
        """首页/复盘总览聚合（GetInfo@Index@l2）：把 11 个模块整理成中文键的结构。

        ⚠️ 无日期参数、走 l2 域、需 Token，返回**当日实时**（2026-12-08 实测 Day=2026-12-08）。
        这是继 module_versatile 之后**第二条当日实时主通道**，重点是 `打板核心`：
        SZJS 上涨家数 / XDJS 下跌家数 / tZhangTing 当日涨停 / tDieTing 当日跌停（两者均**去 ST**）/
        tFengBan 当日封板率% / lZhangTing·lDieTing·lFengBan 上一交易日同项 /
        ZHQD 情绪强度 / ZRZTJ 昨日涨停今表现% / ZRLBJ 昨日连板今表现%。
        已数值交叉验证（2026-12-08）：SZJS=5235≈本地日线 5233、tZhangTing=108=market_sentiment.ztjs、
        lFengBan=68.9189=12-07 daban_head.tFengBan、ZHQD=84=market_sentiment.strong。

        量能六件套（2026-12-08 全部坐实，单位万元）：
          szln / qscln / hsjln = **今日** 上证 / 沪深(不含京) / 沪深京；
          s_zrcs=q_zrcs=hsj_zrcs 与 s_zrtj=q_zrtj=hsj_zrtj 六字段**两两逐字同值**，都是**昨日**同档量能（别名，非两个口径）；
          实证：s_zrtj=73322067万=7332.21亿＝sh999999 12-07 amount 精确相等；q_zrtj=15743.19亿＝本地沪+深 15742亿；
          hsj_zrtj=15852.40亿＝15743.19+北证50 109.21。

        `PPJS`=今日平盘家数（32 vs 本地 12-08 平盘 33；12-07 平盘为 135，故确为当日值）。
        各 List 的列位置只坐实了前几列（见 references/api.md §10.10），未知列按序号保留并标「待确认」。
        """
        d = self.call("home_getinfo")
        db = d.get("DaBanList") or {}
        out: Dict[str, Any] = {
            "日期": d.get("Day"), "快照时间": d.get("Time"),
            "页面标题": d.get("PHBTitle"), "数据源标记": d.get("DataSource"),
            "打板核心": {
                "上涨家数": db.get("SZJS"), "下跌家数": db.get("XDJS"),
                "涨停家数": db.get("tZhangTing"), "跌停家数": db.get("tDieTing"),
                "封板率": db.get("tFengBan"),
                "昨涨停家数(去ST)": db.get("lZhangTing"), "昨跌停家数(去ST)": db.get("lDieTing"),
                "昨封板率": db.get("lFengBan"),
                "情绪强度": db.get("ZHQD"),
                "昨涨停今表现": db.get("ZRZTJ"), "昨连板今表现": db.get("ZRLBJ"),
                "平盘家数": db.get("PPJS"),
                "今日上证量能(万元)": db.get("szln"), "今日沪深量能(万元)": db.get("qscln"),
                "今日沪深京量能(万元)": db.get("hsjln"),
                "昨日上证量能(万元)": db.get("s_zrcs"), "昨日沪深量能(万元)": db.get("q_zrcs"),
                "昨日沪深京量能(万元)": db.get("hsj_zrcs"),
                "昨日上证_zrtj(同值别名)": db.get("s_zrtj"),
                "昨日沪深_zrtj(同值别名)": db.get("q_zrtj"),
                "昨日沪深京_zrtj(同值别名)": db.get("hsj_zrtj"),
            },
            "板块涨幅榜": [
                {"板块名称": r[0], "涨跌幅": r[1], "板块代码": r[2]}
                for r in (d.get("BaceFaceList") or []) if isinstance(r, (list, tuple)) and len(r) >= 3
            ],
        }
        cw = d.get("CWeatherVaneList") or {}
        out["风向标"] = {
            "上涨": [{"股票代码": r[0], "股票名称": r[1], "涨跌幅": r[2], "题材": r[3]}
                   for r in (cw.get("SZ") or []) if isinstance(r, (list, tuple)) and len(r) >= 4],
            "下跌": [{"股票代码": r[0], "股票名称": r[1], "涨跌幅": r[2], "题材": r[3]}
                   for r in (cw.get("XD") or []) if isinstance(r, (list, tuple)) and len(r) >= 4],
        }
        out["复盘榜"] = [
            {"股票代码": r[0], "股票名称": r[1], "涨跌幅": r[2], "第4列(待确认)": r[3],
             "第5列(待确认)": r[4], "题材": r[5], "题材带分(待确认)": r[6],
             "第8列(待确认)": r[7], "第9列(待确认)": r[8]}
            for r in (d.get("PHBList") or []) if isinstance(r, (list, tuple)) and len(r) >= 9
        ]
        out["资金风口"] = [
            {"股票代码": r[0], "股票名称": r[1], "第3列(待确认,疑万元)": r[2],
             "涨跌幅": r[3], "题材": r[4]}
            for r in (d.get("ZQFKList") or []) if isinstance(r, (list, tuple)) and len(r) >= 5
        ]
        # PLZ 语义未确认：5 只票今日多数没涨停，第 3 列「10日100%」与本地日线 10 日涨幅不吻合
        # （常山北明算 80.38%、金沃股份算 61.42%，两者都标 100%），故只标「档位(待确认)」不拍板。
        out["PLZ列表(语义待确认)"] = [
            {"股票代码": r[0], "股票名称": r[1], "近10日档位(待确认)": r[2], "第4列(待确认)": r[3],
             "连板说明": r[4], "涨跌幅": r[5], "现价": r[6], "第8列(待确认,疑换手率)": r[7],
             "异动状态": r[8], "涨跌幅重复": r[9], "题材": r[10],
             "日期": r[18] if len(r) > 18 else None,
             "昨收": r[19] if len(r) > 19 else None}
            for r in (d.get("PLZList") or []) if isinstance(r, (list, tuple)) and len(r) > 10
        ]
        out["空模块"] = [k for k in ("ErBanList", "EBList", "JJJYList", "JJXTList",
                                     "TKGKList", "ZDJKList", "WXHJList", "ZLSCList",
                                     "FKYDSixList") if not d.get(k)]
        return out

    def stock_tags_rows(self) -> List[Dict[str, Any]]:
        """个股标签（InfoGR@Theme@lhb）：把 List{代码: [{ID,Name}]} 展平成「一标的一行」。

        2026-12-08 用户抓包收录。返回 `List` + `zdlist`（代码数组，顺序与 List 键序一致）。
        12-08 实测 9 个标的全部挂同一个标签 `ID=99818 / Name=重点监控`，其中含 1 只可转债
        （111012），故名单**跨股票+转债**；标的内当日涨跌互异（-9.19%~+6.06%），
        可见它是「标签/角标」而不是「今日异动榜」。

        ⚠️ 无日期参数（Date/Day/date 各种写法实测都不生效），只回当前值 → **不可回溯**；
        ⚠️ 只见过 99818 一种标签，其他 ID 未知，故 `Name` 一律原文直读，不推断用途。
        每个标的若挂多个标签，按接口顺序展开成多行（`序号` 用 zdlist 下标，便于还原分组）。
        """
        d = self.call("stock_tags")
        lst = d.get("List") or {}
        order = [str(c) for c in (d.get("zdlist") or [])]
        codes = order + [str(c) for c in lst.keys() if str(c) not in order]
        rows: List[Dict[str, Any]] = []
        for idx, code in enumerate(codes):
            tags = lst.get(code) or []
            if not tags:
                rows.append({"序号": idx, "股票代码": code, "标签ID": None, "标签名称": None})
                continue
            for t in tags:
                rows.append({
                    "序号": idx, "股票代码": code,
                    "标签ID": t.get("ID") if isinstance(t, dict) else None,
                    "标签名称": t.get("Name") if isinstance(t, dict) else str(t),
                })
        return rows

    def pmld_rows(self, date: str, st: str = "100") -> List[Dict[str, Any]]:
        """盘面亮点（GetPMSL_PMLD）：每条亮点展平成一行。

        List 每项 8 字段；StockList 是 [[代码,名称],...]（实测多为 1 只），
        多只时代码/名称用逗号拼接。返回行按接口原顺序（亮点评测为 TimeMin 升序）。
        st = 条数上限，默认 100 尽量拿全。
        """
        d = self.call("pmsl_pmld", Date=date, st=st)
        data_date = d.get("date") or date
        rows: List[Dict[str, Any]] = []
        for i, item in enumerate(d.get("List") or []):
            if not isinstance(item, dict):
                continue
            stocks = item.get("StockList") or []
            codes: List[str] = []
            names: List[str] = []
            for st in stocks:
                seq = list(st or [])
                if len(seq) >= 1:
                    codes.append(str(seq[0]))
                if len(seq) >= 2:
                    names.append(str(seq[1]))
            tm = item.get("TimeMin")
            tm_str = ""
            if isinstance(tm, (int, float)):
                try:
                    tm_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(tm))
                except (ValueError, OSError, OverflowError):
                    tm_str = str(tm)
            else:
                tm_str = str(tm or "")
            rows.append({
                "日期": data_date,
                "序号": i + 1,
                "亮点时间": tm_str,
                "标签ID": item.get("TagID"),
                "亮点标签": item.get("TagName") or TAG_ID_NAME.get(item.get("TagID"), ""),
                "标签属性": item.get("TagShuXing"),
                "股票代码": ",".join(codes),
                "股票名称": ",".join(names),
                "题材代码": item.get("ZSCode") or "",
                "题材名称": item.get("ZSName") or "",
                "亮点描述": item.get("Detail") or "",
            })
        return rows

    def broken_stocks_all(self, date: str, pidtypes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """破板个股全量（DailyLimitPerformance2）：按连板层级 1~4 各取一次拼全去重。

        该接口单次只返回某一 PidType 层级，且 info[0] 需 st=50 才取全（否则仅9条）。
        本方法逐层抓取、展平成行，按代码去重。当日 his 未入库报 1020（历史日正常）。
        2026-12-15 加当日实时兜底：复盘日==今天且 his 报 1020 时，改走 hq 主域
        c=HomeDingPan（当日实时快照，字段位与 his 完全相同），避免当日复盘④缺数。
        历史日不兜底（hq 只返当日快照，回退会把今日数据冒充历史）。
        返回每行字段：代码/名称/价格/涨幅%/题材串/成交额(万元)/主力净额/振幅/连板层级。
        """
        pidtypes = pidtypes or ["1", "2", "3", "4"]
        seen: set = set()
        rows: List[Dict[str, Any]] = []
        is_today = (date == time.strftime("%Y-%m-%d"))
        for pt in pidtypes:
            try:
                d = self.call("broken_stocks", Day=date, PidType=pt, st="50")
            except KPLApiError:
                if not is_today:
                    raise
                # 当日 his 未入库 → hq 主域当日实时源（c=HomeDingPan，字段位同 his）
                d = self._post("hq", {
                    "a": "DailyLimitPerformance2", "c": "HomeDingPan", "apiv": "w50",
                    "PhoneOSNew": "2", "VerSion": "6.5.30.0",
                    "Type": "5", "PidType": pt, "st": "50",
                })
            info = d.get("info")
            if not (isinstance(info, list) and info and isinstance(info[0], list)):
                continue
            for x in info[0]:
                code = str(x[0]) if len(x) > 0 else ""
                if not code or code in seen:
                    continue
                seen.add(code)
                rows.append({
                    "代码": code,
                    "名称": str(x[1]).strip() if len(x) > 1 else "",
                    "价格": x[4] if len(x) > 4 else None,
                    "涨幅%": x[5] if len(x) > 5 else None,
                    "题材串": str(x[6]) if len(x) > 6 else "",
                    "成交额(万元)": x[10] if len(x) > 10 else None,
                    "主力净额": x[11] if len(x) > 11 else None,
                    "振幅": x[14] if len(x) > 14 else None,
                    "连板层级": pt,
                })
        return rows


def _zip_cols(cols: List[str], values: Any) -> Dict[str, Any]:
    if isinstance(values, dict):
        return dict(values)
    seq = list(values or [])
    if len(seq) < len(cols):
        seq += [None] * (len(cols) - len(seq))
    return dict(zip(cols, seq[:len(cols)]))


def _pure_code(code: str) -> str:
    """去掉 .SH/.SZ/.BJ 后缀，保留 6 位数字。"""
    return re.sub(r"\.(SH|SZ|BJ)$", "", str(code).strip(), flags=re.I)


def add_exchange_suffix(code: str) -> str:
    """6 位代码 -> 带交易所后缀（与 WYTrader/kplmrg.py 一致）。"""
    c = _pure_code(code)
    if not c:
        return c
    if c[0] == "6":
        return f"{c}.SH"
    if c[0] in ("0", "3", "1"):
        return f"{c}.SZ"
    if c[0] in ("8", "4", "9"):
        return f"{c}.BJ"
    return c
