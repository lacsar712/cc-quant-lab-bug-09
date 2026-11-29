"""盈亏日结生成。

quant-bug-09-成交双计：日结成交统计只读按回执号去重的唯一成交集，
双计沉旁路，不抬高手续费/成交笔数；响应携带去重核对块，读面可辨。
"""
from __future__ import annotations

from datetime import date

from app.db import rows_to_list
from services import 仿真 as sim_svc


def list_daily_pnl(conn, limit: int = 60) -> list[dict]:
    cur = conn.execute(
        """SELECT id, 交易日, 实现盈亏, 浮动盈亏, 手续费合计, 净盈亏, 收盘权益, 生成时刻
           FROM 盈亏日结 ORDER BY 交易日 DESC LIMIT ?""",
        (limit,),
    )
    return rows_to_list(cur)


def _dedup_fees(conn, day: str) -> float:
    """手续费只按去重成交集结算：每个回执号取最早一笔，双计不重复计费。"""
    row = conn.execute(
        """SELECT COALESCE(SUM(手续费),0) s FROM 仿真成交
           WHERE id IN (
               SELECT MIN(id) FROM 仿真成交
               WHERE date(成交时间)=date(?) GROUP BY 回执号
           )""",
        (day,),
    ).fetchone()
    return round(float(row["s"]), 2)


def generate_daily_settlement(conn, trade_day: str | None = None) -> dict:
    day = trade_day or date.today().isoformat()
    realized = conn.execute(
        """SELECT COALESCE(SUM(浮盈),0) s FROM 仿真仓位 WHERE 状态='已平'
           AND date(开仓时间)=date(?)""",
        (day,),
    ).fetchone()["s"]
    floating = conn.execute(
        "SELECT COALESCE(SUM(浮盈),0) s FROM 仿真仓位 WHERE 状态='持仓'"
    ).fetchone()["s"]
    # 去重结算：双计手续费被旁路，日结不再偏高
    fees = _dedup_fees(conn, day)
    net = realized + floating - fees
    last_eq = conn.execute(
        "SELECT 收盘权益 FROM 盈亏日结 ORDER BY 交易日 DESC LIMIT 1"
    ).fetchone()
    base = float(last_eq["收盘权益"]) if last_eq else 1_000_000.0
    close_eq = round(base + net, 2)
    exists = conn.execute("SELECT id FROM 盈亏日结 WHERE 交易日=?", (day,)).fetchone()
    if exists:
        conn.execute(
            """UPDATE 盈亏日结 SET 实现盈亏=?, 浮动盈亏=?, 手续费合计=?, 净盈亏=?, 收盘权益=?,
               生成时刻=datetime('now') WHERE 交易日=?""",
            (realized, floating, fees, net, close_eq, day),
        )
    else:
        conn.execute(
            """INSERT INTO 盈亏日结 (交易日, 实现盈亏, 浮动盈亏, 手续费合计, 净盈亏, 收盘权益)
               VALUES (?,?,?,?,?,?)""",
            (day, realized, floating, fees, net, close_eq),
        )
    row = conn.execute("SELECT * FROM 盈亏日结 WHERE 交易日=?", (day,)).fetchone()
    out = {k: row[k] for k in row.keys()}
    # 跨表联查核对块：日结成交统计与仿真簿去重行数同口径（回执号）
    out["去重核对"] = sim_svc.dedup_status(conn, day)
    return out


def pnl_overview(conn) -> dict:
    latest = conn.execute(
        "SELECT * FROM 盈亏日结 ORDER BY 交易日 DESC LIMIT 1"
    ).fetchone()
    week = conn.execute(
        """SELECT COALESCE(SUM(净盈亏),0) s FROM 盈亏日结
           WHERE 交易日 >= date('now', '-7 day')"""
    ).fetchone()["s"]
    # 成交去重状态随总览暴露，假绿无处藏身
    dedup = sim_svc.dedup_status(conn)
    if not latest:
        return {
            "today_net": 0,
            "week_net": week,
            "equity": 1_000_000,
            "成交去重": dedup,
        }
    return {
        "today_net": latest["净盈亏"],
        "week_net": week,
        "equity": latest["收盘权益"],
        "trade_day": latest["交易日"],
        "成交去重": dedup,
    }