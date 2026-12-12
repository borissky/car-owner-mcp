#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
车主助手 MCP 服务器 (Car Owner Assistant MCP Server)

一个零依赖的 MCP (Model Context Protocol) 服务器，通过 stdio 与 AI 客户端通信，
为普通车主提供 4 个工具：
  1. decode_obd_code  —— OBD 故障码解读（含义/严重程度/能否驾驶/处理建议/维修费用）
  2. warning_light    —— 仪表警示灯解读（含义/紧急程度/该怎么做）
  3. maintenance_due  —— 保养到期判断（下次保养项目与时间）
  4. ownership_cost   —— 年用车成本估算

运行：  python3 server.py
协议：  MCP over stdio (JSON-RPC 2.0)，兼容 Claude Desktop / Cursor / 各类 MCP 客户端。
依赖：  仅 Python 3.9+ 标准库。
"""

import json
import math
import os
import sys
from datetime import date, datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")

SERVER_NAME = "car-owner-assistant"
SERVER_VERSION = "1.0.0"
DEFAULT_PROTOCOL = "2024-11-05"


def _load_json(filename):
    with open(os.path.join(DATA_DIR, filename), encoding="utf-8") as f:
        return json.load(f)


OBD_CODES = {c["code"].upper(): c for c in _load_json("obd_codes.json")["codes"]}
WARNING_LIGHTS = _load_json("warning_lights.json")["lights"]

# ---------------------------------------------------------------------------
# 工具 1：OBD 故障码解读
# ---------------------------------------------------------------------------

_CODE_PREFIX_MEANING = {
    "P": "动力总成（发动机/变速箱）",
    "C": "底盘（制动/转向/悬架）",
    "B": "车身（气囊/车身电控）",
    "U": "车载网络通讯",
}


def _generic_code_hint(code):
    """数据集未收录时，按 OBD-II 编码规则给出结构化提示。"""
    if len(code) >= 2 and code[0] in _CODE_PREFIX_MEANING:
        scope = "厂家自定义" if len(code) > 1 and code[1] in "13" else "通用标准"
        return (
            f"该故障码未收录在内置数据集中。按编码规则：首字母 {code[0]} 表示"
            f"{_CODE_PREFIX_MEANING[code[0]]}系统，第二位数字表示{scope}故障码。"
            "建议用诊断仪读取冻结帧数据，并查阅该车型维修手册确认具体含义；"
            "若伴随动力下降、异响或红色警示灯，请立即停车并联系救援。"
        )
    return "故障码格式不正确：OBD-II 故障码由 1 个字母（P/C/B/U）加 4 位数字组成，例如 P0300。"


def tool_decode_obd_code(args):
    code = str(args.get("code", "")).strip().upper()
    if not code:
        return {"error": "请提供故障码，例如 P0300。"}
    hit = OBD_CODES.get(code)
    if hit is None:
        return {
            "code": code,
            "found": False,
            "hint_zh": _generic_code_hint(code),
        }
    return {
        "code": hit["code"],
        "found": True,
        "system_zh": hit["system"],
        "title_zh": hit["title_zh"],
        "title_en": hit["title_en"],
        "description_zh": hit["description_zh"],
        "severity_zh": hit["severity"],
        "drivable_zh": hit["drivable"],
        "action_zh": hit["action_zh"],
        "repair_cost_rmb": {"min": hit["cost_min"], "max": hit["cost_max"]},
        "disclaimer_zh": "费用为中国市场大致区间（含工时），实际以检测结果为准；涉及安全系统的故障请到店检修。",
    }


# ---------------------------------------------------------------------------
# 工具 2：仪表警示灯解读
# ---------------------------------------------------------------------------

def tool_warning_light(args):
    query = str(args.get("query", "")).strip().lower()
    if not query:
        return {"error": "请提供警示灯名称或描述，例如「机油灯」「胎压灯」。"}
    for light in WARNING_LIGHTS:
        names = [light["name"].lower()] + [a.lower() for a in light.get("aliases", [])]
        if query in names or any(query in n or n in query for n in names):
            return {
                "found": True,
                "name": light["name"],
                "color_zh": light["color"],
                "meaning_zh": light["meaning_zh"],
                "urgency_zh": light["urgency"],
                "action_zh": light["action_zh"],
            }
    return {
        "found": False,
        "hint_zh": (
            "未匹配到该警示灯。通用原则：红色灯=危险，立即停车处理；"
            "黄色/橙色灯=警告，尽快检修；绿色/蓝色=状态提示。"
            "可尝试用「机油灯」「水温灯」「胎压灯」「ABS灯」等常见叫法查询，"
            "或查阅车辆用户手册的仪表章节。"
        ),
        "available_lights": [l["name"] for l in WARNING_LIGHTS],
    }


# ---------------------------------------------------------------------------
# 工具 3：保养到期判断
# ---------------------------------------------------------------------------

# (项目, 里程间隔km, 时间间隔月, 说明) —— 燃油车通用基准
_FUEL_ITEMS = [
    ("机油 + 机油滤清器", 10000, 12, "全合成机油基准；半合成/矿物油请按 5000-7500km"),
    ("空气滤清器", 20000, 24, "灰尘大的地区提前检查"),
    ("空调滤清器", 20000, 12, "有异味提前更换"),
    ("火花塞", 60000, 0, "铂金约4万、铱金约8-10万，以手册为准"),
    ("刹车油", 40000, 24, "吸水性液体，按时间更换更重要"),
    ("变速箱油", 60000, 0, "自动变速箱重力/循环换油以手册为准"),
    ("防冻冷却液", 100000, 60, "长效型可更久，检查冰点与液位"),
    ("刹车片检查", 30000, 0, "厚度低于3mm更换，前轮磨损更快"),
    ("轮胎检查/换位", 10000, 12, "花纹低于1.6mm或满5-6年更换"),
    ("电瓶检测", 0, 36, "一般寿命3-4年，入冬前检测"),
]

_EV_ITEMS = [
    ("整车检查（底盘/制动/灯光）", 10000, 12, "纯电小保养以检查为主"),
    ("空调滤清器", 20000, 12, "有异味提前更换"),
    ("刹车油", 40000, 24, "动能回收使刹车片更耐用，刹车油仍需按时换"),
    ("减速器油", 60000, 0, "以厂家手册为准"),
    ("电机/电池冷却液", 100000, 60, "以厂家手册为准"),
    ("刹车片检查", 40000, 0, "电车刹车片寿命通常更长"),
    ("轮胎检查/换位", 10000, 12, "电车扭矩大，轮胎磨损更快"),
    ("低压电瓶检测", 0, 36, "小电瓶亏电是电车常见抛锚原因"),
]

_HYBRID_ITEMS = [
    ("机油 + 机油滤清器", 10000, 12, "混动车型发动机工作时间少，仍按里程/时间先到为准"),
    ("空气滤清器", 20000, 24, ""),
    ("空调滤清器", 20000, 12, ""),
    ("火花塞", 100000, 0, "混动多用铱金火花塞，以手册为准"),
    ("刹车油", 40000, 24, ""),
    ("变速箱/混动系统油液", 80000, 0, "以厂家手册为准"),
    ("防冻冷却液（含逆变器回路）", 100000, 60, ""),
    ("刹车片检查", 40000, 0, "动能回收使刹车片更耐用"),
    ("轮胎检查/换位", 10000, 12, ""),
    ("电瓶检测", 0, 36, ""),
]

_VEHICLE_ITEMS = {
    "燃油车": _FUEL_ITEMS,
    "纯电车": _EV_ITEMS,
    "混动车": _HYBRID_ITEMS,
}


def _parse_date(s):
    if not s:
        return None
    return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()


def tool_maintenance_due(args):
    vehicle_type = str(args.get("vehicle_type", "燃油车")).strip()
    items = _VEHICLE_ITEMS.get(vehicle_type)
    if items is None:
        return {"error": f"vehicle_type 仅支持：{list(_VEHICLE_ITEMS.keys())}"}
    try:
        current_km = float(args["current_km"])
        last_km = float(args.get("last_service_km", 0))
    except (KeyError, TypeError, ValueError):
        return {"error": "请提供 current_km（当前里程，公里），可选 last_service_km（上次保养里程）。"}
    last_date = _parse_date(args.get("last_service_date"))
    today = _parse_date(args.get("today")) or date.today()

    driven_since = max(current_km - last_km, 0)
    months_since = None
    if last_date:
        months_since = (today.year - last_date.year) * 12 + (today.month - last_date.month) + (
            today.day - last_date.day
        ) / 30.0

    due_now, upcoming = [], []
    for name, km_interval, month_interval, note in items:
        reasons = []
        if km_interval:
            # 以当前总里程对间隔取模，判断是否跨过下一个保养节点
            next_node = (int(current_km) // km_interval + 1) * km_interval
            km_left = next_node - current_km
            if driven_since >= km_interval or km_left <= 1000:
                reasons.append(f"里程已达/接近 {next_node}km 节点（还差 {int(km_left)}km）")
        if month_interval and months_since is not None and months_since >= month_interval:
            reasons.append(f"距上次保养已 {months_since:.0f} 个月（周期 {month_interval} 个月）")
        entry = {"item_zh": name, "note_zh": note}
        if reasons:
            entry["reason_zh"] = "；".join(reasons)
            due_now.append(entry)
        else:
            upcoming.append(entry)

    # 小保养（机油/整车检查）到期判断单独给出
    base_km = 10000
    km_since_service = driven_since
    overdue_km = km_since_service - base_km
    if overdue_km >= 0:
        verdict = f"已超期：距上次保养 {int(km_since_service)}km，超过 {base_km}km 基准 {int(overdue_km)}km，建议尽快保养。"
    elif km_since_service >= base_km - 1000:
        verdict = f"即将到期：距上次保养 {int(km_since_service)}km，还剩约 {int(base_km - km_since_service)}km。"
    else:
        verdict = f"未到期：距上次保养 {int(km_since_service)}km，还剩约 {int(base_km - km_since_service)}km。"
    if months_since is not None and months_since >= 12:
        verdict += f" 且距上次保养已 {months_since:.0f} 个月，时间上也已到期（里程/时间先到为准）。"

    return {
        "vehicle_type": vehicle_type,
        "current_km": current_km,
        "km_since_last_service": km_since_service,
        "verdict_zh": verdict,
        "due_now": due_now,
        "upcoming_items": upcoming,
        "disclaimer_zh": "间隔为通用基准，具体以车辆保养手册为准；严苛工况（短途、拥堵、灰尘大）应缩短周期。",
    }


# ---------------------------------------------------------------------------
# 工具 4：年用车成本估算
# ---------------------------------------------------------------------------

_VEHICLE_TYPE_ZH = {"gas": "油车", "ev": "电车"}


def _ownership_number(args, name, default, legacy_name=None):
    """取数值参数：专属新参数优先，其次旧参数，最后默认值。非法时抛 ValueError。"""
    if name in args and args[name] is not None:
        raw, used = args[name], name
    elif legacy_name and legacy_name in args and args[legacy_name] is not None:
        raw, used = args[legacy_name], legacy_name
    else:
        return float(default)
    if isinstance(raw, bool):
        raise ValueError(f"{used} 必须是数字，收到：{raw!r}")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{used} 必须是数字，收到：{raw!r}")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{used} 必须是非负有限数字，收到：{raw!r}")
    return value


def tool_ownership_cost(args):
    if not isinstance(args, dict):
        return {"error": "参数必须是对象，请提供 annual_km（年行驶里程，公里）等字段。"}

    # vehicle_type：显式传入优先；未传时兼容旧调用，按 energy_type 推断
    energy_type_raw = str(args.get("energy_type", "") or "").strip()
    vehicle_type_raw = args.get("vehicle_type")
    if vehicle_type_raw is None or str(vehicle_type_raw).strip() == "":
        vehicle_type = "ev" if "电" in energy_type_raw else "gas"
    else:
        vehicle_type = str(vehicle_type_raw).strip().lower()
        if vehicle_type not in _VEHICLE_TYPE_ZH:
            return {
                "error": "vehicle_type 仅支持 \"gas\"（油车）或 \"ev\"（电车），"
                         f"收到：{vehicle_type_raw!r}。不传 vehicle_type 时按旧参数 energy_type 推断"
                         "（含「电」为电车，否则为油车）。"
            }
    is_ev = vehicle_type == "ev"

    try:
        if "annual_km" not in args or args["annual_km"] is None:
            return {"error": "请提供 annual_km（年行驶里程，公里，必填且须大于 0）。"}
        annual_km = _ownership_number(args, "annual_km", 0)
        if annual_km <= 0:
            return {"error": f"annual_km 必须大于 0，收到：{args['annual_km']!r}。"}

        insurance = _ownership_number(args, "insurance_rmb", 4500)
        # 保养费默认值按车型区分：油车 2500，电车 1200
        maintenance = _ownership_number(args, "maintenance_rmb", 1200 if is_ev else 2500)
        parking = _ownership_number(args, "parking_rmb", 3600)
        other = _ownership_number(args, "other_rmb", 1200)  # 洗车、违章预留等

        if is_ev:
            consumption = _ownership_number(
                args, "electricity_consumption_kwh_per_100km", 14,
                legacy_name="consumption_per_100km")
            electricity_price = _ownership_number(
                args, "electricity_price_rmb_per_kwh", 0.6,
                legacy_name="energy_price")
            service_fee = _ownership_number(
                args, "charging_service_fee_rmb_per_kwh", 0)
        else:
            consumption = _ownership_number(
                args, "fuel_consumption_l_per_100km", 8.0,
                legacy_name="consumption_per_100km")
            fuel_price = _ownership_number(
                args, "fuel_price_rmb_per_l", 7.8,
                legacy_name="energy_price")
    except ValueError as exc:
        return {"error": str(exc)}

    annual_energy_amount = annual_km / 100.0 * consumption
    if is_ev:
        electricity_cost = annual_energy_amount * electricity_price
        service_fee_cost = annual_energy_amount * service_fee
        energy_cost = electricity_cost + service_fee_cost
        energy_key = "electricity"
        energy_detail = {
            "electricity_consumption_kwh_per_100km": consumption,
            "electricity_price_rmb_per_kwh": electricity_price,
            "charging_service_fee_rmb_per_kwh": service_fee,
            "effective_price_rmb_per_kwh": round(electricity_price + service_fee, 4),
            "annual_electricity_kwh": round(annual_energy_amount, 1),
            "electricity_cost_rmb": round(electricity_cost),
            "charging_service_fee_rmb": round(service_fee_cost),
            "total_energy_cost_rmb": round(energy_cost),
        }
        energy_type = "电"
    else:
        energy_cost = annual_energy_amount * fuel_price
        energy_key = "fuel"
        energy_detail = {
            "fuel_consumption_l_per_100km": consumption,
            "fuel_price_rmb_per_l": fuel_price,
            "annual_fuel_l": round(annual_energy_amount, 1),
            "fuel_cost_rmb": round(energy_cost),
        }
        # 保留旧调用传入的油品名（如柴油）；与油车冲突的「电」则归一为汽油
        energy_type = energy_type_raw if energy_type_raw and "电" not in energy_type_raw else "汽油"

    total = energy_cost + insurance + maintenance + parking + other
    return {
        "vehicle_type": vehicle_type,
        "vehicle_type_zh": _VEHICLE_TYPE_ZH[vehicle_type],
        "energy_type": energy_type,
        "annual_km": annual_km,
        "energy_detail": energy_detail,
        "breakdown_rmb": {
            energy_key: round(energy_cost),
            "insurance": round(insurance),
            "maintenance": round(maintenance),
            "parking": round(parking),
            "other": round(other),
        },
        "total_annual_rmb": round(total),
        "monthly_rmb": round(total / 12),
        "cost_per_km_rmb": round(total / annual_km, 2),
        "note_zh": (
            f"按{_VEHICLE_TYPE_ZH[vehicle_type]}估算；未含折旧、贷款利息与大修预留；"
            "保险/保养/停车为可调默认值（保养默认油车 2500 元、电车 1200 元），请按自身情况修改参数。"
            + ("电费含充电服务费拆分，家充通常无服务费。" if is_ev else "")
        ),
    }


# ---------------------------------------------------------------------------
# MCP 工具注册表
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "decode_obd_code",
        "description": "解读 OBD-II 故障码：返回中文含义、所属系统、严重程度、能否继续驾驶、建议处理方式和大致维修费用区间（人民币）。内置 70+ 常见故障码（P/C/B/U 四类）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "故障码，例如 P0300、C0035、U0100"}
            },
            "required": ["code"],
        },
        "_handler": tool_decode_obd_code,
    },
    {
        "name": "warning_light",
        "description": "解读汽车仪表警示灯：输入警示灯名称或俗称（如「机油灯」「胎压灯」），返回含义、颜色、紧急程度和该怎么做。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "警示灯名称或描述，例如 机油灯 / 胎压警告 / ABS灯"}
            },
            "required": ["query"],
        },
        "_handler": tool_warning_light,
    },
    {
        "name": "maintenance_due",
        "description": "判断车辆保养是否到期：输入车型类型（燃油车/纯电车/混动车）、当前里程、上次保养里程与日期，返回到期判断和本次应做的保养项目清单。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vehicle_type": {"type": "string", "enum": ["燃油车", "纯电车", "混动车"], "description": "车型类型"},
                "current_km": {"type": "number", "description": "当前总里程（公里）"},
                "last_service_km": {"type": "number", "description": "上次保养时的里程（公里）"},
                "last_service_date": {"type": "string", "description": "上次保养日期，格式 YYYY-MM-DD（可选）"},
            },
            "required": ["vehicle_type", "current_km"],
        },
        "_handler": tool_maintenance_due,
    },
    {
        "name": "ownership_cost",
        "description": "估算年用车成本，油车/电车分开切换：vehicle_type=\"gas\"（油车，用百公里油耗与油价）或 \"ev\"（电车，用百公里电耗、电价与可选充电服务费）；输入年行驶里程，可选保险/保养/停车费用，返回 vehicle_type、energy_detail 能耗明细、分项成本（breakdown_rmb 能源项油车为 fuel、电车为 electricity）、年总成本、月均与每公里成本（人民币）。兼容旧调用：不传 vehicle_type 时按 energy_type 推断（含「电」为电车，否则油车），旧参数 consumption_per_100km/energy_price 仍可用（专属新参数优先）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vehicle_type": {"type": "string", "enum": ["gas", "ev"], "description": "车型类型：gas=油车，ev=电车。不传时按旧参数 energy_type 推断（含「电」→ev，否则→gas）"},
                "annual_km": {"type": "number", "exclusiveMinimum": 0, "description": "年行驶里程（公里，必填，须大于 0）"},
                "fuel_consumption_l_per_100km": {"type": "number", "minimum": 0, "default": 8.0, "description": "【油车 gas】百公里油耗（L，默认 8.0）"},
                "fuel_price_rmb_per_l": {"type": "number", "minimum": 0, "default": 7.8, "description": "【油车 gas】油价（元/L，默认 7.8）"},
                "electricity_consumption_kwh_per_100km": {"type": "number", "minimum": 0, "default": 14, "description": "【电车 ev】百公里电耗（kWh，默认 14）"},
                "electricity_price_rmb_per_kwh": {"type": "number", "minimum": 0, "default": 0.6, "description": "【电车 ev】电价（元/kWh，默认 0.6）"},
                "charging_service_fee_rmb_per_kwh": {"type": "number", "minimum": 0, "default": 0, "description": "【电车 ev】充电服务费（元/kWh，可选，默认 0；家充通常为 0，公共充电桩另收）"},
                "consumption_per_100km": {"type": "number", "minimum": 0, "description": "【兼容旧调用】百公里油耗（L）或电耗（kWh）；与专属新参数同时传入时以新参数为准"},
                "energy_price": {"type": "number", "minimum": 0, "description": "【兼容旧调用】油价（元/L）或电价（元/kWh）；与专属新参数同时传入时以新参数为准"},
                "energy_type": {"type": "string", "description": "【兼容旧调用】能源类型，如 汽油/柴油/电；未传 vehicle_type 时据此推断车型（含「电」→ev，否则→gas）"},
                "insurance_rmb": {"type": "number", "minimum": 0, "default": 4500, "description": "年保险费（可选，默认 4500）"},
                "maintenance_rmb": {"type": "number", "minimum": 0, "description": "年保养维修费（可选，默认油车 2500、电车 1200）"},
                "parking_rmb": {"type": "number", "minimum": 0, "default": 3600, "description": "年停车费（可选，默认 3600）"},
                "other_rmb": {"type": "number", "minimum": 0, "default": 1200, "description": "其他年费用如洗车（可选，默认 1200）"},
            },
            "required": ["annual_km"],
        },
        "_handler": tool_ownership_cost,
    },
]

_TOOL_MAP = {t["name"]: t for t in TOOLS}


def _public_tools():
    return [{k: v for k, v in t.items() if not k.startswith("_")} for t in TOOLS]


# ---------------------------------------------------------------------------
# MCP over stdio (JSON-RPC 2.0)
# ---------------------------------------------------------------------------

def _send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(req_id, result):
    _send({"jsonrpc": "2.0", "id": req_id, "result": result})


def _error(req_id, code, message):
    _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def handle_message(msg):
    method = msg.get("method", "")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        _result(req_id, {
            "protocolVersion": params.get("protocolVersion", DEFAULT_PROTOCOL),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    elif method.startswith("notifications/"):
        return  # 通知无需回复
    elif method == "ping":
        _result(req_id, {})
    elif method == "tools/list":
        _result(req_id, {"tools": _public_tools()})
    elif method == "tools/call":
        name = params.get("name", "")
        arguments = params.get("arguments") or {}
        tool = _TOOL_MAP.get(name)
        if tool is None:
            _error(req_id, -32602, f"Unknown tool: {name}")
            return
        try:
            output = tool["_handler"](arguments)
            is_error = isinstance(output, dict) and "error" in output
        except Exception as exc:  # 工具内部异常也以 MCP 错误内容返回，不崩溃
            output = {"error": f"工具执行异常：{exc}"}
            is_error = True
        _result(req_id, {
            "content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False, indent=2)}],
            "structuredContent": output,
            "isError": is_error,
        })
    elif req_id is not None:
        _error(req_id, -32601, f"Method not found: {method}")


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        handle_message(msg)


if __name__ == "__main__":
    main()
