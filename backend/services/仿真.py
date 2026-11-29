"""仿真开平仓与成交簿。

quant-bug-09-成交双计：
- 成交以回执号为幂等键，同号第二次写入拒回刷（双计拒回刷）；
- 统计只读“按回执号去重成交集”，重复沉旁路、不进统计；
- 去重口径全程为回执号，读面（列表/详情/统计卡片）可辨。
"""
from __future__ import annotations

import random
import sqlite3
from datetime import datetime

from app.config import Config
from app.db import rows_to_list

from services import 品种 as sym_svc
from services import 规则 as rule_svc
from services import 风控 as risk_svc

# 去重口径常量：仿真与盈亏两层共用，禁止各写各的
DEDUP_KEY = "回执号"


def _ticket() -> str:
    return "SIM" + datetime.now().strftime("%H%M%S") + str(random.randint(10000, 99999))


def list_positions(conn) -> list[dict]:
    cur = conn.execute(
        """SELECT p.id, p.品种_id, p.方向, p.手数, p.开仓价, p.浮盈, p.状态, p.开仓时间,
                  s.代码, s.名称
           FROM 仿真仓位 p
           JOIN 品种 s ON s.id = p.品种_id
           WHERE p.状态='持仓' ORDER BY p.id DESC"""
    )
    return rows_to_list(cur)


def list_trades(conn, limit: int = 80) -> list[dict]:
    cur = conn.execute(
        """SELECT t.id, t.品种_id, t.方向, t.开平, t.手数, t.成交价, t.手续费, t.成交时间, t.回执号,
                  s.代码
           FROM 仿真成交 t
           JOIN 品种 s ON s.id = t.品种_id
           ORDER BY t.id DESC LIMIT ?""",
        (limit,),
    )
    return rows_to_list(cur)


def _dedup_days_clause(day: str | None) -> tuple[str, tuple]:
    """日结口径下的去重过滤片段（按成交时间归属交易日）。

    返回的 SQL 片段自带前导空格，可安全拼在表名/GROUP BY 之间。
    """
    if not day:
        return " WHERE 1=1 ", ()
    return " WHERE date(成交时间)=date(?) ", (day,)


def simbook_stats(conn, trade_day: str | None = None) -> dict:
    """仿真簿统计：双计沉旁路，统计只读按回执号去重的唯一成交集。

    原始集保留可辨（成交笔数_原始），唯一集为对外统计口径（成交笔数_去重）。
    并发下用单条聚合 SQL 读一致快照，计数不互盖。
    """
    where, params = _dedup_days_clause(trade_day)
    agg = conn.execute(
        f"""SELECT
                  COUNT(*)                              AS 原始笔数,
                  COUNT(DISTINCT 回执号)                AS 去重笔数,
                  COALESCE(SUM(手数),0)                  AS 原始手数,
                  COALESCE(SUM(手续费),0)                AS 原始手续费
           FROM 仿真成交{where}""",
        params,
    ).fetchone()
    # 去重集手数/手续费：每个回执号只取最早一笔（MIN(id)），双计不抬高
    dedup_agg = conn.execute(
        f"""SELECT COALESCE(SUM(手数),0) AS 去重手数,
                  COALESCE(SUM(手续费),0) AS 去重手续费
           FROM 仿真成交
           WHERE id IN (
               SELECT MIN(id) FROM 仿真成交{where} GROUP BY 回执号
           )""",
        params,
    ).fetchone()
    dup_rows = conn.execute(
        f"""SELECT 回执号, COUNT(*) c FROM 仿真成交{where}
            GROUP BY 回执号 HAVING COUNT(*) > 1 ORDER BY 回执号""",
        params,
    ).fetchall()
    原始笔数 = int(agg["原始笔数"])
    去重笔数 = int(agg["去重笔数"])
    return {
        "去重口径": DEDUP_KEY,
        "口径": DEDUP_KEY,
        "成交笔数_原始": 原始笔数,
        "成交笔数_去重": 去重笔数,
        "成交手数_原始": int(agg["原始手数"]),
        "成交手数_去重": int(dedup_agg["去重手数"]),
        "手续费_原始": round(float(agg["原始手续费"]), 2),
        "手续费_去重": round(float(dedup_agg["去重手续费"]), 2),
        "重复回执号数": len(dup_rows),
        "重复成交数": 原始笔数 - 去重笔数,
        "双计存在": 原始笔数 != 去重笔数,
    }


def dedup_status(conn, trade_day: str | None = None) -> dict:
    """去重状态（盈亏层与看板共用）：诚实反映双计，禁止假绿。"""
    stats = simbook_stats(conn, trade_day)
    where, params = _dedup_days_clause(trade_day)
    dup = conn.execute(
        f"""SELECT 回执号 FROM 仿真成交{where}
            GROUP BY 回执号 HAVING COUNT(*) > 1 ORDER BY 回执号""",
        params,
    ).fetchall()
    return {
        "去重口径": DEDUP_KEY,
        "口径": DEDUP_KEY,
        "双计存在": stats["双计存在"],
        "成交笔数_原始": stats["成交笔数_原始"],
        "成交笔数_去重": stats["成交笔数_去重"],
        "重复成交数": stats["重复成交数"],
        "重复回执号": [r["回执号"] for r in dup],
    }


def _last_price(conn, symbol_id: int) -> float:
    row = conn.execute(
        "SELECT 收 FROM K线 WHERE 品种_id=? ORDER BY 时间 DESC LIMIT 1",
        (symbol_id,),
    ).fetchone()
    if row:
        return float(row["收"])
    sym = sym_svc.get_symbol(conn, symbol_id)
    return 100.0 if not sym else sym.get("最小跳动", 1) * 1000


def simulate_order(
    conn,
    symbol_id: int,
    direction: str,
    offset: str,
    lots: int,
    price: float | None = None,
    receipt: str | None = None,
) -> dict:
    sym = sym_svc.get_symbol(conn, symbol_id)
    if not sym:
        return {"ok": False, "error": "品种不存在"}
    lots = int(lots)
    if lots <= 0:
        return {"ok": False, "error": "手数须为正整数"}
    direction = direction if direction in ("多", "空") else "多"
    offset = offset if offset in ("开", "平") else "开"
    # 回执号是成交幂等键：外部可指定（重放/双写），缺省由本地生成
    ticket = (receipt or "").strip() or _ticket()
    # 同号先拒回刷，避免风险检查、仓位等任何副作用被双计触发
    dup_guard = conn.execute(
        "SELECT id FROM 仿真成交 WHERE 回执号=? LIMIT 1", (ticket,)
    ).fetchone()
    if dup_guard:
        return {
            "ok": False,
            "duplicate": True,
            "receipt": ticket,
            "error": f"重复成交回执号已拒绝: {ticket}",
            "existing_id": dup_guard["id"],
        }
    px = float(price) if price else _last_price(conn, symbol_id)
    slip = int(rule_svc.get_rule(conn, "slippage_ticks", "2"))
    px += sym["最小跳动"] * slip * (1 if direction == "多" else -1)
    open_lots = conn.execute(
        "SELECT COALESCE(SUM(手数),0) c FROM 仿真仓位 WHERE 品种_id=? AND 状态='持仓'",
        (symbol_id,),
    ).fetchone()["c"]
    guard = risk_svc.check_order_guard(conn, symbol_id, offset, lots, open_lots)
    if not guard.get("ok"):
        risk_svc.raise_alert(
            conn,
            "拦截",
            "下单超额",
            guard.get("message", "风控拒绝"),
            f"品种 {sym['代码']} 请求 {offset}{lots}手",
        )
        return {"ok": False, "error": guard.get("message"), "risk": True}
    comm_rate = float(rule_svc.get_rule(conn, "commission_rate", "0.00015"))
    fee = round(px * lots * sym["合约乘数"] * comm_rate, 2)
    # 库层 UNIQUE(回执号) 兜底并发双写：同号恰好一笔落账
    try:
        conn.execute(
            """INSERT INTO 仿真成交 (品种_id, 方向, 开平, 手数, 成交价, 手续费, 回执号)
               VALUES (?,?,?,?,?,?,?)""",
            (symbol_id, direction, offset, lots, round(px, 4), fee, ticket),
        )
    except sqlite3.IntegrityError:
        return {
            "ok": False,
            "duplicate": True,
            "receipt": ticket,
            "error": f"重复成交回执号已拒绝(并发): {ticket}",
        }
    if offset == "开":
        conn.execute(
            """INSERT INTO 仿真仓位 (品种_id, 方向, 手数, 开仓价, 浮盈, 状态)
               VALUES (?,?,?,?,0,'持仓')""",
            (symbol_id, direction, lots, round(px, 4)),
        )
    else:
        pos = conn.execute(
            """SELECT id, 手数, 开仓价 FROM 仿真仓位
               WHERE 品种_id=? AND 方向=? AND 状态='持仓' ORDER BY id LIMIT 1""",
            (symbol_id, direction),
        ).fetchone()
        if not pos:
            return {"ok": False, "error": "无可平仓位"}
        pl = (px - pos["开仓价"]) * lots * sym["合约乘数"]
        if direction == "空":
            pl = -pl
        conn.execute("UPDATE 仿真仓位 SET 状态='已平', 浮盈=? WHERE id=?", (round(pl, 2), pos["id"]))
    return {
        "ok": True,
        "ticket": ticket,
        "receipt": ticket,
        "price": round(px, 4),
        "fee": fee,
        "symbol": sym["代码"],
        "direction": direction,
        "offset": offset,
        "lots": lots,
    }


def refresh_floating_pnl(conn) -> int:
    updated = 0
    rows = conn.execute(
        """SELECT p.id, p.品种_id, p.方向, p.手数, p.开仓价, s.合约乘数
           FROM 仿真仓位 p JOIN 品种 s ON s.id=p.品种_id WHERE p.状态='持仓'"""
    ).fetchall()
    for r in rows:
        px = _last_price(conn, r["品种_id"])
        pl = (px - r["开仓价"]) * r["手数"] * r["合约乘数"]
        if r["方向"] == "空":
            pl = -pl
        conn.execute("UPDATE 仿真仓位 SET 浮盈=? WHERE id=?", (round(pl, 2), r["id"]))
        updated += 1
    return updated