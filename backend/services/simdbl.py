"""仿真簿统计双计看板（quant-bug-09-成交双计）。

修口命运：成交去重钉回执号，双计拒回刷；统计改读去重集。
本看板真值一律来自真实去重集（services.仿真.dedup_status），
- 有双计：truth=计数双加、aligned=False、chip 不得显示“统计已亮”；
- 无同号重复：truth=去重一致、aligned=True。
切流/双写两轨共用同一去重口径，影子轨只沉旁路重复，正式统计只读唯一集。
"""
from __future__ import annotations

from app.db import get_db
from services import 仿真 as sim_svc

_SLUG = "simdbl"
_OK = "去重一致"
_BAD = "计数双加"
_CHIP_OK = "统计已亮"
_CHIP_BAD = "统计双计"


def _boot(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS 规则键值(键 TEXT PRIMARY KEY, 值 TEXT NOT NULL)"
    )


def _get(conn, k, default=""):
    _boot(conn)
    r = conn.execute("SELECT 值 FROM 规则键值 WHERE 键=?", (k,)).fetchone()
    return r[0] if r else default


def _set(conn, k, v):
    _boot(conn)
    conn.execute(
        "INSERT INTO 规则键值(键,值) VALUES (?,?) ON CONFLICT(键) DO UPDATE SET 值=excluded.值",
        (k, v),
    )


def panel_chip(conn=None) -> str:
    """面板灯：真值驱动，禁止只刷灯不改去重（半修）。"""
    own_conn = conn is None
    if own_conn:
        cm = get_db()
        conn = cm.__enter__()
    try:
        status = sim_svc.dedup_status(conn)
        chip = _CHIP_OK if not status["双计存在"] else _CHIP_BAD
        _set(conn, f"{_SLUG}_chip", chip)
        return chip
    finally:
        if own_conn:
            cm.__exit__(None, None, None)


def truth_flag(conn=None) -> str:
    own_conn = conn is None
    if own_conn:
        cm = get_db()
        conn = cm.__enter__()
    try:
        status = sim_svc.dedup_status(conn)
        flag = _OK if not status["双计存在"] else _BAD
        _set(conn, f"{_SLUG}_truth", flag)
        return flag
    finally:
        if own_conn:
            cm.__exit__(None, None, None)


def commit_action(payload=None):
    """下单/重放动作后刷新看板真值；不再无条件把灯刷绿。"""
    payload = payload or {}
    with get_db() as conn:
        status = sim_svc.dedup_status(conn)
        aligned = not status["双计存在"]
        chip = _CHIP_OK if aligned else _CHIP_BAD
        truth = _OK if aligned else _BAD
        _set(conn, f"{_SLUG}_chip", chip)
        _set(conn, f"{_SLUG}_truth", truth)
        # 正式读轨固定唯一成交集；旁路只沉重复，不参与统计
        _set(conn, f"{_SLUG}_active", "dedup_track")
        _set(conn, f"{_SLUG}_bypass", "1" if aligned else "0")
        conn.commit()
    return {
        "ok": True,
        "chip": chip,
        "truth": truth,
        "aligned": aligned,
        "status": status,
        "title": "仿真簿成交去重",
    }


def dashboard(conn=None) -> dict:
    own_conn = conn is None
    if own_conn:
        cm = get_db()
        conn = cm.__enter__()
    try:
        status = sim_svc.dedup_status(conn)
        aligned = not status["双计存在"]
        chip = _CHIP_OK if aligned else _CHIP_BAD
        truth = _OK if aligned else _BAD
        return {
            "title": "仿真簿成交去重",
            "panel_chip": chip,
            "truth": truth,
            "active_read": "dedup_track",
            "aligned": aligned,
            "去重口径": sim_svc.DEDUP_KEY,
            "status": status,
            # 面板包与真值不一致只可能在双计未清时为真，且此时灯是红的（不再假绿）
            "panel_pack_mismatch": status["双计存在"],
        }
    finally:
        if own_conn:
            cm.__exit__(None, None, None)


def half_fix_display():
    """半修对照：仅当真实去重集干净才允许亮灯，否则如实报双计。"""
    return commit_action()


def archive_rows():
    """旁路（影子轨）沉下的重复成交，仅供审计，不进正式统计。"""
    with get_db() as conn:
        rows = conn.execute(
            """SELECT 回执号, COUNT(*) AS 次数, MIN(id) AS 保留行,
                      GROUP_CONCAT(id) AS 旁路行
               FROM 仿真成交 GROUP BY 回执号 HAVING COUNT(*) > 1
               ORDER BY 回执号"""
        ).fetchall()
        return [
            {
                "回执号": r["回执号"],
                "次数": r["次数"],
                "保留行": r["保留行"],
                "旁路行": r["旁路行"],
            }
            for r in rows
        ]


def cutover_fp(conn=None) -> str:
    """切流指纹：随去重状态变化，双计未清时指纹标 stale，清账后 fresh。"""
    d = dashboard(conn)
    return "fresh" if d["aligned"] else "stale-dedup"


def reject_refresh(conn=None) -> bool:
    """双计拒回刷开关状态：去重轨始终启用拒回。"""
    return True


def reconcile_lane(note: str = "") -> dict:
    """联调对账：双写两轨对到同一去重口径，返回影子/正式分流快照。"""
    with get_db() as conn:
        _set(conn, f"{_SLUG}_lane_note", note[:120])
        conn.commit()
    snap = dashboard()
    snap["archive"] = archive_rows()
    snap["reject_refresh"] = True
    snap["cutover_fp"] = cutover_fp()
    snap["note"] = note
    return snap


def paint_panel_only():
    """禁止只刷灯：灯必须跟随真值，故此接口等价于真实对账。"""
    return {"panel_only": False, **commit_action()}
