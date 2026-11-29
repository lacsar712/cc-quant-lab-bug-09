"""夹具 JSON 读取与导入辅助。"""
from __future__ import annotations

import json
from pathlib import Path

from app.config import Config
from services import 品种 as sym_svc
from services import 仿真 as sim_svc


def list_fixtures() -> list[dict]:
    folder = Config.fixtures_dir()
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.glob("*.json")):
        out.append({"name": p.name, "bytes": p.stat().st_size})
    return out


def read_fixture(name: str) -> dict:
    path = Config.fixtures_dir() / name
    if not path.is_file() or ".." in name:
        return {"ok": False, "error": "文件不存在"}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {"ok": True, "name": name, "data": data}


def symbol_catalog_fixture() -> dict:
    path = Config.fixtures_dir() / "symbols.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "catalog": "offline-demo",
        "items": [
            {"code": "IF主连", "name": "沪深300股指期货"},
            {"code": "AU主连", "name": "黄金期货"},
        ],
    }


def replay_trade_fixture(conn, payload: dict, fallback_symbol_id: int) -> dict:
    """重放同号成交夹具：同一回执号只落一笔，重复笔拒回刷（双计不进账册）。

    夹具条目可用 symbol_code 指定品种，缺省落到 fallback_symbol_id。
    返回接受/拒绝计数，读面可辨。
    """
    trades = payload.get("trades") if isinstance(payload, dict) else None
    if not isinstance(trades, list):
        return {"ok": False, "error": "夹具缺少 trades 数组"}

    accepted = 0
    rejected_duplicate = 0
    rejected_receipts: list[str] = []
    for item in trades:
        receipt = str(item.get("receipt", "")).strip()
        if not receipt:
            continue
        code = item.get("symbol_code")
        symbol_id = fallback_symbol_id
        if code:
            row = conn.execute(
                "SELECT id FROM 品种 WHERE 代码=?", (code,)
            ).fetchone()
            if row:
                symbol_id = row["id"]
        result = sim_svc.simulate_order(
            conn,
            symbol_id,
            item.get("direction", "多"),
            item.get("offset", "开"),
            int(item.get("lots", 1)),
            float(item["price"]) if item.get("price") is not None else None,
            receipt=receipt,
        )
        if result.get("ok"):
            accepted += 1
        elif result.get("duplicate"):
            rejected_duplicate += 1
            rejected_receipts.append(receipt)

    return {
        "ok": True,
        "去重口径": sim_svc.DEDUP_KEY,
        "accepted": accepted,
        "rejected_duplicate": rejected_duplicate,
        "rejected_receipts": rejected_receipts,
        "stats": sim_svc.simbook_stats(conn),
    }