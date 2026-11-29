# -*- coding: utf-8 -*-
"""争用失败测（并发层）：双成交写入互盖计数，这支也红。

骨签：quant-bug-09-成交双计

复现口径：
1. 多线程/双请求同时拿同一回执号并发写，只允许 1 笔落账，另一笔拒回刷；
2. 计数不得互盖：写后统计必须等于唯一成交集行数；
3. 每个线程独立连接（应用 get_db 口径），校验数据库层 UNIQUE + 应用层去重双保险。

只允许测成交去重与并发写入，不涉及仿真速度。
"""
from __future__ import annotations

import threading

import pytest

from app.db import get_db, init_db
from app.seed import seed_database
from services import 仿真 as sim_svc

pytestmark = pytest.mark.quant_bug_09


@pytest.fixture()
def db(tmp_path, monkeypatch):
    db_file = tmp_path / "dbl_c.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    init_db(str(db_file))
    seed_database(str(db_file))
    return str(db_file)


def test_c1_concurrent_same_receipt_only_one_wins(db):
    """两线程同回执号并发写：恰好 1 笔成功，1 笔重复拒回，计数不互盖。"""
    results: list[dict] = []
    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def worker():
        try:
            with get_db(db) as conn:
                sid = conn.execute(
                    "SELECT id FROM 品种 WHERE 代码='IF主连'"
                ).fetchone()["id"]
                barrier.wait(timeout=10)
                res = sim_svc.simulate_order(conn, sid, "多", "开", 1,
                                             receipt="RCPT-C1-RACE")
                results.append(res)
        except Exception as exc:  # noqa: BLE001 - 争用下任何异常都要在断言里现形
            errors.append(exc)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start(); t2.start()
    t1.join(timeout=20); t2.join(timeout=20)

    # 当前实现无 receipt 入参，两线程各自 TypeError —— 本断言先红
    assert errors == [], f"并发写入抛出未处理异常: {errors!r}"
    assert len(results) == 2
    oks = [r for r in results if r.get("ok")]
    dups = [r for r in results if r.get("duplicate")]
    assert len(oks) == 1, f"同号并发只允许 1 笔成功，实际成功 {len(oks)} 笔"
    assert len(dups) == 1, f"同号并发必须有 1 笔重复拒回，实际 {len(dups)} 笔"

    with get_db(db) as conn:
        rows = conn.execute(
            "SELECT COUNT(*) c FROM 仿真成交 WHERE 回执号=?", ("RCPT-C1-RACE",)
        ).fetchone()["c"]
        assert rows == 1, "并发双写同号在账册落成两行"
        stats = sim_svc.simbook_stats(conn)
        assert stats["成交笔数_去重"] == 1
        assert stats["成交笔数_原始"] == 1
        # 计数不互盖：仓位也只能因成功那笔增加 1 行
        pos = conn.execute(
            "SELECT COUNT(*) c FROM 仿真仓位 WHERE 状态='持仓'"
        ).fetchone()["c"]
        assert pos == 1


def test_c2_many_threads_same_receipt_one_row(db):
    """多线程压同号：N 个请求只落 1 行，其余全部重复拒回，无一异常。"""
    n = 8
    results, errors = [], []
    start = threading.Event()

    def worker():
        try:
            with get_db(db) as conn:
                sid = conn.execute(
                    "SELECT id FROM 品种 WHERE 代码='IF主连'"
                ).fetchone()["id"]
                start.wait(timeout=10)
                results.append(
                    sim_svc.simulate_order(conn, sid, "多", "开", 1,
                                           receipt="RCPT-C2-STORM")
                )
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    start.set()
    for t in threads:
        t.join(timeout=20)

    assert errors == [], f"并发压测出现未处理异常: {errors!r}"
    assert len(results) == n
    assert sum(1 for r in results if r.get("ok")) == 1
    assert sum(1 for r in results if r.get("duplicate")) == n - 1

    with get_db(db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM 仿真成交 WHERE 回执号=?", ("RCPT-C2-STORM",)
        ).fetchone()["c"] == 1
        assert sim_svc.simbook_stats(conn)["成交笔数_去重"] == 1


@pytest.mark.asyncio
async def test_c3_http_dual_requests_same_receipt_dedup(client):
    """HTTP 双请求并发顶去重：甲路径走接口，同号只成 1 笔，统计唯一集可辨。"""
    login = await client.post("/api/login", json={"username": "admin", "password": "123456"})
    assert login.status_code == 200
    symbols = (await (await client.get("/api/symbols")).get_json())["items"]
    sid = symbols[0]["id"]
    payload = {"symbol_id": sid, "direction": "多", "offset": "开", "lots": 1,
               "receipt": "RCPT-C3-HTTP"}

    async def fire():
        resp = await client.post("/api/sim/order", json=payload)
        return resp.status_code, await resp.get_json()

    r1, r2 = await fire(), await fire()
    statuses = sorted(code for code, _ in (r1, r2))
    # 当前实现两笔都 200 且各插一行 —— 本断言先红
    assert statuses == [200, 409]
    bodies = [body for _, body in (r1, r2)]
    assert sum(1 for b in bodies if b.get("duplicate")) == 1

    stats = await (await client.get("/api/sim/stats")).get_json()
    assert stats["成交笔数_去重"] == stats["成交笔数_原始"] == 1
    assert stats["重复回执号数"] == 0

    trades = (await (await client.get("/api/sim/trades")).get_json())["items"]
    assert [t["回执号"] for t in trades].count("RCPT-C3-HTTP") == 1
