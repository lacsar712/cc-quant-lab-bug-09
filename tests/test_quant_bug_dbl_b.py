# -*- coding: utf-8 -*-
"""失败测乙（盈亏层）：盈亏把双计影误标去重绿，这支再红。

骨签：quant-bug-09-成交双计

复现口径：
1. 造一张“回执号无唯一约束、同号两行”的污染账册（模拟双写双计沉旁路）；
2. 日结手续费/成交统计必须按去重成交集结算，双计不得抬高日结；
3. 盈亏层去重状态必须诚实：有双计就标双计，禁止把双计影误标成“去重绿”；
4. 联调核对：日结成交统计与仿真簿行数按回执号去重一致（跨表联查）。

只允许测盈亏去重统计与对账，不涉及仿真速度。
"""
from __future__ import annotations

from datetime import date

import pytest

from app.db import SCHEMA_SQL, connect, get_db
from app.seed import seed_database
from services import 仿真 as sim_svc
from services import 盈亏 as pnl_svc
from services import 说明 as help_svc
from services import simdbl

pytestmark = pytest.mark.quant_bug_09


@pytest.fixture()
def polluted_db(tmp_path, monkeypatch):
    """污染账册：剥掉回执号 UNIQUE，写入同成交号两行（旁路双计）。"""
    db_file = tmp_path / "dbl_b_polluted.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    polluted_schema = SCHEMA_SQL.replace(
        "回执号 TEXT NOT NULL UNIQUE,", "回执号 TEXT NOT NULL,"
    )
    conn = connect(str(db_file))
    conn.executescript(polluted_schema)
    conn.commit()
    conn.close()
    seed_database(str(db_file))

    today = date.today().isoformat()
    with get_db(str(db_file)) as c:
        sid = c.execute("SELECT id FROM 品种 WHERE 代码='IF主连'").fetchone()["id"]
        # 同成交号 RCPT-DUP 两行，手续费各 10；另一个唯一号 RCPT-ONE 一行，手续费 10
        c.executemany(
            """INSERT INTO 仿真成交
               (品种_id, 方向, 开平, 手数, 成交价, 手续费, 成交时间, 回执号)
               VALUES (?,?,?,?,?,?,?,?)""",
            [
                (sid, "多", "开", 1, 3500.0, 10.0, f"{today} 09:00:00", "RCPT-DUP"),
                (sid, "多", "开", 1, 3500.0, 10.0, f"{today} 09:00:01", "RCPT-DUP"),
                (sid, "空", "开", 1, 3490.0, 10.0, f"{today} 09:01:00", "RCPT-ONE"),
            ],
        )
    return str(db_file)


def test_b1_settlement_fees_dedup_not_double(polluted_db):
    """日结手续费只按去重成交集结算：原始 3 行双计，去重后应为 20 而非 30。"""
    day = date.today().isoformat()
    with get_db(polluted_db) as conn:
        row = pnl_svc.generate_daily_settlement(conn, day)

        # 当前实现 SUM 全表 = 30（双计抬高日结）—— 本断言先红
        assert row["手续费合计"] == pytest.approx(20.0)
        assert row["手续费合计"] != pytest.approx(30.0)

        block = row.get("去重核对")
        # 当前实现不返回去重核对块 —— None，本断言先红
        assert block is not None
        assert block["口径"] == "回执号"
        assert block["成交笔数_原始"] == 3
        assert block["成交笔数_去重"] == 2
        assert block["重复成交数"] == 1
        assert block["双计存在"] is True


def test_b2_pnl_must_not_label_double_count_as_dedup_green(polluted_db):
    """盈亏层去重状态须诚实：污染账册不得被误标成去重绿；清账后才允许转绿。"""
    with get_db(polluted_db) as conn:
        # 当前无 dedup_status —— AttributeError，本断言先红
        status = sim_svc.dedup_status(conn)
        assert status["双计存在"] is True
        assert status["成交笔数_原始"] == 3
        assert status["成交笔数_去重"] == 2
        assert status["重复回执号"] == ["RCPT-DUP"]

        overview = pnl_svc.pnl_overview(conn)
        # 当前 pnl_overview 无成交去重状态 —— KeyError，本断言先红
        assert overview["成交去重"]["双计存在"] is True

        # simdbl 看板不得假绿：有双计时对齐必须为 False，真值为“计数双加”
        board = simdbl.dashboard(conn)
        assert board["aligned"] is False
        assert board["truth"] == "计数双加"
        assert board["panel_chip"] != "统计已亮"

        # 研究总览不得再硬编码“假绿”，状态必须来自真实去重集
        lab = help_svc.lab_overview(conn)
        assert lab["simdbl_chip"] != "假绿"
        assert lab["simdbl_chip"] == "计数双加"

    # 清账：删除旁路重复行，只剩唯一成交集后才允许转绿
    with get_db(polluted_db) as conn:
        conn.execute(
            "DELETE FROM 仿真成交 WHERE id NOT IN "
            "(SELECT MIN(id) FROM 仿真成交 GROUP BY 回执号)"
        )
        board_clean = simdbl.dashboard(conn)
        assert board_clean["aligned"] is True
        assert board_clean["truth"] == "去重一致"
        assert sim_svc.dedup_status(conn)["双计存在"] is False


def test_b3_settlement_trade_count_matches_simbook_dedup_rows(polluted_db):
    """联调核对：日结成交统计与仿真簿行数按回执号去重一致（跨表联查）。"""
    day = date.today().isoformat()
    with get_db(polluted_db) as conn:
        settle = pnl_svc.generate_daily_settlement(conn, day)
        book = sim_svc.simbook_stats(conn)

        # 日结去重笔数 == 仿真簿去重行数；两边都不得读原始双计集
        assert settle["去重核对"]["成交笔数_去重"] == book["成交笔数_去重"] == 2
        assert settle["去重核对"]["成交笔数_原始"] == book["成交笔数_原始"] == 3

        # 页面列表口径：成交明细唯一回执号数与去重笔数一致
        trades = sim_svc.list_trades(conn, limit=200)
        unique_receipts = {t["回执号"] for t in trades}
        assert len(unique_receipts) == book["成交笔数_去重"]


@pytest.mark.asyncio
async def test_b4_http_settlement_carries_dedup_block(client):
    """HTTP 路径（乙路径）：日结响应带得出去重核对块，读面可辨。"""
    login = await client.post("/api/login", json={"username": "admin", "password": "123456"})
    assert login.status_code == 200
    symbols = (await (await client.get("/api/symbols")).get_json())["items"]
    sid = symbols[0]["id"]
    await client.post(
        "/api/sim/order",
        json={"symbol_id": sid, "direction": "多", "offset": "开", "lots": 1,
              "receipt": "RCPT-B4-1"},
    )
    resp = await client.post("/api/pnl/settle", json={})
    assert resp.status_code == 200
    body = await resp.get_json()
    # 当前日结响应无去重核对块 —— None，本断言先红
    assert body.get("去重核对", {}).get("口径") == "回执号"
    assert body["去重核对"]["双计存在"] is False
