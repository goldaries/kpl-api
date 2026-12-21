# kpl-api

开盘啦（KPL / kaipanla.com）数据抓取工具集 —— Python 3 实现，纯标准库（无需 requests/pandas）。

把开盘啦 App 的独有数据接口（板块强度、题材归属、龙虎榜、涨停天梯、盘面亮点、复盘盯盘、情绪周期等）封装成可复用客户端 + CLI，附带逐接口实测的字段对照表。共 **102 个接口**，覆盖 HTTP `index.php` 表单接口（w40/w44）、TLS/Protobuf 行情通道知识，以及一批复盘分析脚本。

## 免责声明

> 本项目通过抓包逆向开盘啦 App 的公开数据接口，仅供**个人学习与研究使用**。
> - 接口归属开盘啦及其运营方，本项目与开盘啦**无任何关联**；
> - 接口可能随时改版、限流或失效，不保证长期可用；
> - 使用者应自行遵守目标服务的使用条款，控制请求频率，不得用于商业用途或大规模抓取；
> - 本项目不含任何真实 Token / 设备标识 / 用户凭据，需使用者自行配置；
> - 由此产生的任何法律风险由使用者自行承担。

## 安装

```bash
git clone <your-repo-url> kpl-api
cd kpl-api
python --version   # 需要 Python 3.8+，无需第三方依赖
```

## 配置凭据

部分接口需要 Token / DeviceID。两种方式：

**方式一：环境变量（推荐，不落盘）**

```bash
export KPL_TOKEN="你的Token"
export KPL_DEVICE_ID="你的DeviceID"
export KPL_USER_ID="你的UserID"
```

**方式二：配置文件** —— 复制模板后填写：

```bash
cp kpl_config.example.json kpl_config.json
# 编辑 kpl_config.json 填入真实凭据；该文件已在 .gitignore 中，不会提交
```

配置查找顺序：`kpl_config.json`（脚本同级/上级）> `$KPL_CONFIG` > `~/.workbuddy/kpl_config.json` > 内置占位符默认值。大多数接口免 Token 也可调用。

如果手上有旧抓包代码（如 `kplapi.py`），可自动生成配置：

```bash
python scripts/kpl_fetch.py init --legacy /path/to/kplapi.py
```

## 快速开始

```bash
cd scripts

# 列出全部接口
python kpl_fetch.py list

# 调单个接口（输出 JSON）
python kpl_fetch.py call plate_info --plate 801001
python kpl_fetch.py call zt_tianti --date 2026-12-18

# 查看某接口的字段中文对照
python kpl_fetch.py fields --api plate_info

# 复盘数据一键落盘
python kpl_fetch.py review --date 2026-12-18 --out ../out

# 连通性自检
python kpl_fetch.py selftest
```

接口清单、参数、字段说明见 [`docs/api.md`](docs/api.md)；字段逐位核对见 [`docs/field-audit.md`](docs/field-audit.md)；TLS/Protobuf 通道见 [`docs/socket-protocol.md`](docs/socket-protocol.md)。

## 目录结构

```
kpl-api/
├── scripts/
│   ├── kpl_client.py        # 核心：接口注册(APIS)、请求、字段表、配置加载
│   ├── kpl_fetch.py         # CLI 入口：list/call/fields/review/init/selftest
│   ├── sector_watch.py      # 板块关注池
│   ├── sector_universe.py   # 板块合集（代码->名称/层级）
│   ├── mainline.py          # 主线判定
│   ├── lineage.py           # 主线生命周期
│   ├── loss_effect.py       # 亏钱效应
│   ├── loss_structure.py    # 亏钱结构
│   ├── profit.py            # 赚钱效应
│   ├── sector_profit.py     # 板块赚钱效应
│   ├── section_plate.py     # 板块分段
│   └── sync_tdx.py          # 通达信自定义板块同步
├── docs/                    # 接口/字段/协议文档
├── kpl_config.example.json  # 凭据模板（占位符）
├── LICENSE
└── .gitignore
```

`kpl_client.py` + `kpl_fetch.py` 是核心抓取层，零本地依赖、开箱即用；其余为复盘分析脚本，部分依赖本地通达信日线或归档数据，均通过环境变量配置路径（见下）。

## 环境变量

| 变量 | 用途 |
|---|---|
| `KPL_TOKEN` / `KPL_DEVICE_ID` / `KPL_USER_ID` / `KPL_VERSION` | 接口凭据 |
| `KPL_CONFIG` | 指定配置文件路径 |
| `KPL_LEGACY_DOMAIN` | 置 1 回退旧域 longhuvip.com |
| `KPL_TDX_VIPDOC` | 本地通达信日线目录（默认 `C:\new_tdx\vipdoc`，Linux/Mac 需设置） |
| `KPL_TDX_BLOCKNEW` | 通达信自定义板块目录（默认 `C:\new_tdx\T0002\blocknew`） |
| `KPL_AITRADE_DIR` | 老复盘 `tdx_blocks.py` 所在目录（固定梯队板块功能，缺失时自动跳过） |
| `KPL_LOSS_ARCHIVE_DIR` | 亏钱结构归档目录 |
| `KPL_WATCH_CACHE_GLOB` | 板块关注池快照 glob |

## 许可

MIT —— 见 [`LICENSE`](LICENSE)。再次强调：许可仅覆盖本项目代码，不覆盖开盘啦的接口与数据。
