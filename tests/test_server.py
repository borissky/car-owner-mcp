#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""车主助手 MCP 服务器自测：以子进程方式启动 server.py，走完整 MCP 协议验证。"""
import json
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def rpc(proc, obj, expect_reply=True):
    proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    if not expect_reply:
        return None
    line = proc.stdout.readline()
    assert line, "服务器无响应"
    return json.loads(line)


def call_tool(proc, req_id, name, arguments):
    resp = rpc(proc, {
        "jsonrpc": "2.0", "id": req_id, "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })
    assert "result" in resp, f"{name} 调用失败: {resp}"
    return resp["result"]["structuredContent"]


def main():
    proc = subprocess.Popen(
        [sys.executable, os.path.join(BASE, "server.py")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
    )
    passed = 0
    try:
        # 1) initialize
        resp = rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                                     "clientInfo": {"name": "selftest", "version": "1.0"}}})
        assert resp["result"]["serverInfo"]["name"] == "car-owner-assistant"
        rpc(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_reply=False)
        print("✅ initialize 握手成功"); passed += 1

        # 2) tools/list
        resp = rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = [t["name"] for t in resp["result"]["tools"]]
        assert names == ["decode_obd_code", "warning_light", "maintenance_due", "ownership_cost"], names
        print(f"✅ tools/list 返回 4 个工具: {names}"); passed += 1

        # 3) decode_obd_code 已知码
        out = call_tool(proc, 3, "decode_obd_code", {"code": "p0300"})
        assert out["found"] and out["title_zh"] == "多缸随机失火" and out["repair_cost_rmb"]["max"] > 0
        print(f"✅ decode_obd_code P0300 -> {out['title_zh']} / {out['severity_zh']} / {out['drivable_zh']}"); passed += 1

        # 4) decode_obd_code 未知码走通用解读
        out = call_tool(proc, 4, "decode_obd_code", {"code": "P9999"})
        assert out["found"] is False and "动力总成" in out["hint_zh"]
        print("✅ decode_obd_code 未知码返回结构化提示"); passed += 1

        # 5) warning_light
        out = call_tool(proc, 5, "warning_light", {"query": "机油灯"})
        assert out["found"] and out["urgency_zh"] == "立即停车"
        print(f"✅ warning_light 机油灯 -> {out['name']} / {out['urgency_zh']}"); passed += 1

        # 6) maintenance_due 超期判断
        out = call_tool(proc, 6, "maintenance_due", {
            "vehicle_type": "燃油车", "current_km": 68500,
            "last_service_km": 56000, "last_service_date": "2025-06-01", "today": "2026-12-12"})
        assert "已超期" in out["verdict_zh"] and len(out["due_now"]) >= 1
        print(f"✅ maintenance_due -> {out['verdict_zh'][:40]}… 本次应做 {len(out['due_now'])} 项"); passed += 1

        # 7) ownership_cost 油车（gas）显式调用
        out = call_tool(proc, 7, "ownership_cost", {
            "vehicle_type": "gas", "annual_km": 15000,
            "fuel_consumption_l_per_100km": 8.0, "fuel_price_rmb_per_l": 7.8,
            "insurance_rmb": 4500, "maintenance_rmb": 2500, "parking_rmb": 3600, "other_rmb": 1200})
        assert out["vehicle_type"] == "gas" and out["vehicle_type_zh"] == "油车", out
        assert out["breakdown_rmb"]["fuel"] == 9360 and "electricity" not in out["breakdown_rmb"], out
        assert out["energy_detail"]["annual_fuel_l"] == 1200, out
        assert out["total_annual_rmb"] == 9360 + 4500 + 2500 + 3600 + 1200
        print(f"✅ ownership_cost 油车 -> 燃油 ¥{out['breakdown_rmb']['fuel']}，年总成本 ¥{out['total_annual_rmb']}，每公里 ¥{out['cost_per_km_rmb']}"); passed += 1

        # 8) ownership_cost 电车（ev）：电价 + 充电服务费拆分，保养默认 1200
        out = call_tool(proc, 8, "ownership_cost", {
            "vehicle_type": "ev", "annual_km": 15000,
            "electricity_consumption_kwh_per_100km": 14,
            "electricity_price_rmb_per_kwh": 0.6,
            "charging_service_fee_rmb_per_kwh": 0.4,
            "insurance_rmb": 4500, "parking_rmb": 3600, "other_rmb": 1200})
        assert out["vehicle_type"] == "ev" and out["vehicle_type_zh"] == "电车", out
        assert out["breakdown_rmb"]["electricity"] == 2100 and "fuel" not in out["breakdown_rmb"], out
        assert out["energy_detail"]["annual_electricity_kwh"] == 2100, out
        assert out["energy_detail"]["electricity_cost_rmb"] == 1260, out
        assert out["energy_detail"]["charging_service_fee_rmb"] == 840, out
        assert out["breakdown_rmb"]["maintenance"] == 1200, out
        assert out["total_annual_rmb"] == 2100 + 4500 + 1200 + 3600 + 1200
        print(f"✅ ownership_cost 电车 -> 电费+服务费 ¥{out['breakdown_rmb']['electricity']}（电费 ¥{out['energy_detail']['electricity_cost_rmb']} + 服务费 ¥{out['energy_detail']['charging_service_fee_rmb']}），年总成本 ¥{out['total_annual_rmb']}，每公里 ¥{out['cost_per_km_rmb']}"); passed += 1

        # 9) ownership_cost 旧参数兼容：不传 vehicle_type，按 energy_type 推断
        out = call_tool(proc, 9, "ownership_cost", {
            "annual_km": 15000, "consumption_per_100km": 8.0, "energy_price": 7.8,
            "insurance_rmb": 4500, "maintenance_rmb": 2500, "parking_rmb": 3600, "other_rmb": 1200})
        assert out["vehicle_type"] == "gas" and out["breakdown_rmb"]["fuel"] == 9360, out
        assert out["total_annual_rmb"] == 9360 + 4500 + 2500 + 3600 + 1200, out
        out = call_tool(proc, 10, "ownership_cost", {
            "annual_km": 15000, "consumption_per_100km": 14, "energy_price": 1.0,
            "energy_type": "电"})
        assert out["vehicle_type"] == "ev" and out["breakdown_rmb"]["electricity"] == 2100, out
        assert out["breakdown_rmb"]["maintenance"] == 1200, out
        print("✅ ownership_cost 旧参数兼容 -> 无 vehicle_type 时油车/电车均推断正确"); passed += 1

        # 10) ownership_cost 参数非法返回 error
        out = call_tool(proc, 11, "ownership_cost", {
            "vehicle_type": "hybrid", "annual_km": 15000})
        assert "error" in out and "gas" in out["error"] and "ev" in out["error"], out
        print(f"✅ ownership_cost 非法 vehicle_type -> {out['error'][:40]}…"); passed += 1

        # 11) 数据集规模校验
        with open(os.path.join(BASE, "data", "obd_codes.json"), encoding="utf-8") as f:
            codes = json.load(f)["codes"]
        prefixes = {c["code"][0] for c in codes}
        assert len(codes) >= 60 and prefixes == {"P", "C", "B", "U"}, (len(codes), prefixes)
        print(f"✅ 故障码数据集 {len(codes)} 个，覆盖 P/C/B/U 四类"); passed += 1
    finally:
        proc.stdin.close()
        proc.terminate()

    print(f"\n全部 {passed} 项自测通过 🎉")


if __name__ == "__main__":
    main()
