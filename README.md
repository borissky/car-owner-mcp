# 车主助手 MCP · Car Owner Assistant MCP

> 车亮灯别硬想，先查一下。—— 给普通车主的汽车知识 MCP 服务器
> *Dashboard light on? Don't panic — look it up first.*

一个零依赖的 [MCP (Model Context Protocol)](https://modelcontextprotocol.io) 服务器，让任何 AI 助手（Claude、Cursor 等）都能像一位汽车工程专家一样，帮车主解读故障码、警示灯、保养周期和用车成本。

A zero-dependency MCP server that gives any AI assistant the ability to explain OBD-II trouble codes, dashboard warning lights, maintenance schedules, and ownership costs for everyday car owners — in plain Chinese, with severity, drivability advice, and repair-cost ranges in RMB.

## 工具 Tools

| 工具 Tool | 功能 What it does |
|---|---|
| `decode_obd_code` | 输入 OBD 故障码（如 `P0300`），返回中文含义、所属系统、严重程度、能否继续驾驶、建议处理、大致维修费用。内置 68 个常见故障码（P/C/B/U 四类），未收录的码按编码规则给出结构化提示。 |
| `warning_light` | 输入警示灯名称/俗称（如「机油灯」「胎压灯」），返回含义、颜色、紧急程度、该怎么做。内置 20 个常见警示灯。 |
| `maintenance_due` | 输入车型类型（燃油车/纯电车/混动车）、当前里程、上次保养里程与日期，返回保养到期判断与本次应做项目清单。 |
| `ownership_cost` | 估算年用车成本，油车/电车分开切换：`vehicle_type="gas"`（油车）用 `fuel_consumption_l_per_100km`（百公里油耗 L，默认 8.0）与 `fuel_price_rmb_per_l`（油价 元/L，默认 7.8）；`vehicle_type="ev"`（电车）用 `electricity_consumption_kwh_per_100km`（百公里电耗 kWh，默认 14）、`electricity_price_rmb_per_kwh`（电价 元/kWh，默认 0.6）与可选 `charging_service_fee_rmb_per_kwh`（充电服务费 元/kWh，默认 0）。`annual_km`（年里程）必填，保险/停车/其他可调，保养费默认油车 2500 元、电车 1200 元。返回含 `vehicle_type`/`vehicle_type_zh`、`energy_detail` 能耗明细（油车年耗油量 L；电车年耗电量 kWh 及电费/服务费拆分）、分项成本（`breakdown_rmb` 能源项油车为 `fuel`、电车为 `electricity`）、月均与每公里成本。兼容旧调用：不传 `vehicle_type` 时按 `energy_type` 推断（含「电」→电车，否则→油车），旧参数 `consumption_per_100km`/`energy_price` 仍可用。 |

## 运行 Run

只需要 Python 3.9+，无第三方依赖：

```bash
python3 server.py
```

服务器通过 stdio 以 JSON-RPC 2.0 与 MCP 客户端通信。

### 接入 Claude Desktop

在 `claude_desktop_config.json` 中加入：

```json
{
  "mcpServers": {
    "car-owner-assistant": {
      "command": "python3",
      "args": ["/absolute/path/to/car-owner-mcp/server.py"]
    }
  }
}
```

### 自测 Self-test

```bash
python3 tests/test_server.py
```

自测会以子进程方式启动服务器，走完整 MCP 协议（initialize → tools/list → 逐个调用 4 个工具）并断言返回。

## 示例 Example

问 AI 助手：「我的车报了 P0420，还能开吗？修一下多少钱？」

助手调用 `decode_obd_code` 后可回答：三元催化器效率低（1列），严重程度「注意」，可正常驾驶，建议先排除氧传感器和失火问题再决定是否换催化器，费用约 ¥500–8000，年检前必须处理。

## 数据说明 Data

- `data/obd_codes.json`：基于 SAE J2012 / ISO 15031-6 通用故障码定义整理，中文说明为车主向解读；维修费用为中国市场大致区间（人民币，含工时），仅供参考。
- `data/warning_lights.json`：20 个常见仪表警示灯，含颜色惯例与处置建议。

## 免责声明 Disclaimer

本工具提供的信息仅供参考，不能替代专业检测。涉及制动、转向、安全气囊、高压电等安全系统的故障，请到正规维修机构检修；红色警示灯亮起时请立即停车处理。

Information provided is for reference only and does not replace professional diagnosis. For safety-critical systems, please visit a qualified repair shop.

## License

MIT
