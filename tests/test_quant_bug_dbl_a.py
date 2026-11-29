# -*- coding: utf-8 -*-
"""失败测甲（仿真层）：同号仍双计成交，这支先红。

骨签：quant-bug-09-成交双计

复现口径：
1. 同一回执号（成交号）两次写入，写入侧必须按回执号拒回刷，簿内只留 1 行；
2. 仿真簿统计只读“去重成交集”，双计必须在统计面被钉死；
3. 同号成交夹具重放：夹具里同号两笔，只允许落 1 笔。

只允许测仿真成交去重与仿真簿统计，不涉及仿真速度。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.config import Config
from app.db import get_db, init_db
from app.seed import seed_database
from services import 仿真 as sim_svc

pytestmark = pytest.mark.quant_bug_09

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def db(tmp_path, monkeypatch):
    db_file = tmp_path / "dbl_a.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    init_db(str(db_file))
    seed_database(str(db_file))
    return str(db_file)


def _symbol_id(conn, code: str = "IF主连") -> int:
    row = conn.execute("SELECT id FROM 品种 WHERE 代码=?", (code,)).fetchone()
    return row["id"]


def test_a1_same_receipt_second_write_rejected_not_double_counted(db):
    """同回执号第二次写入必须拒回刷，仿真成交表同号仅一行。"""
    with get_db(db) as conn:
        sid = _symbol_id(conn)
        first = sim_svc.simulate_order(conn, sid, "多", "开", 1, receipt="RCPT-A1-1")
        assert first.get("ok") is True

        second = sim_svc.simulate_order(conn, sid, "多", "开", 1, receipt="RCPT-A1-1")

        # 当前实现没有 receipt 入参（TypeError），或会再插一行——本断言先红
        assert second.get("ok") is False
        assert second.get("duplicate") is True
        assert second.get("receipt") == "RCPT-A1-1"

        raw_rows = conn.execute(
            "SELECT COUNT(*) c FROM 仿真成交 WHERE 回执号=?", ("RCPT-A1-1",)
        ).fetchone()["c"]
        assert raw_rows == 1, "同一成交号在仿真簿被加成两次"


def test_a2_simbook_stats_read_dedup_trade_set(db):
    """仿真簿统计：双计沉旁路后，统计只读唯一成交集。"""
    with get_db(db) as conn:
        sid = _symbol_id(conn)
        sim_svc.simulate_order(conn, sid, "多", "开", 1, receipt="RCPT-A2-1")
        sim_svc.simulate_order(conn, sid, "多", "开", 1, receipt="RCPT-A2-2")

        stats = sim_svc.simbook_stats(conn)

        # 当前实现无 simbook_stats —— AttributeError，本断言先红
        assert stats["成交笔数_去重"] == 2
        assert stats["成交笔数_原始"] == 2
        assert stats["重复回执号数"] == 0
        assert stats["成交手数_去重"] == 2
        assert stats["去重口径"] == "回执号"


def test_a3_fixture_replay_same_receipt_collapses_to_one(db):
    """夹具键同号成交：重放同号两笔只落一笔，统计面唯一集可辨。"""
    fixture_path = ROOT / "fixtures" / "trade_replay_sample.json"
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert payload["kind"] == "trade_replay"

    from services import 夹具 as fix_svc

    with get_db(db) as conn:
        sid = _symbol_id(conn)
        report = fix_svc.replay_trade_fixture(conn, payload, sid)

        # 当前实现无 replay_trade_fixture —— AttributeError，本断言先红
        assert report["accepted"] == 2          # RCPT-FIX-0001 与 RCPT-FIX-0002
        assert report["rejected_duplicate"] == 1  # 同号第二笔拒回刷
        rows = conn.execute("SELECT COUNT(*) c FROM 仿真成交").fetchone()["c"]
        assert rows == 2

        stats = sim_svc.simbook_stats(conn)
        assert stats["成交笔数_去重"] == 2
        assert stats["重复回执号数"] == 0


@pytest.mark.asyncio
async def test_a4_http_duplicate_receipt_returns_409(client):
    """甲乙路径各查各的：HTTP 路径同号第二次必须 409 拒回刷，不双计。"""
    login = await client.post("/api/login", json={"username": "admin", "password": "123456"})
    assert login.status_code == 200
    symbols = (await (await client.get("/api/symbols")).get_json())["items"]
    sid = symbols[0]["id"]

    first = await client.post(
        "/api/sim/order",
        json={"symbol_id": sid, "direction": "多", "offset": "开", "lots": 1,
              "receipt": "RCPT-A4-HTTP"},
    )
    assert first.status_code == 200
    second = await client.post(
        "/api/sim/order",
        json={"symbol_id": sid, "direction": "多", "offset": "开", "lots": 1,
              "receipt": "RCPT-A4-HTTP"},
    )
    # 当前实现忽略 receipt 并再插一行返回 200 —— 本断言先红
    assert second.status_code == 409
    body = await second.get_json()
    assert body.get("duplicate") is True

    trades = (await (await client.get("/api/sim/trades")).get_json())["items"]
    receipts = [t["回执号"] for t in trades]
    assert receipts.count("RCPT-A4-HTTP") == 1

    stats = (await (await client.get("/api/sim/stats")).get_json())
    assert stats["去重口径"] == "回执号"
    assert stats["成交笔数_去重"] == len(set(receipts))
