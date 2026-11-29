"""仿真簿成交去重切流：读轨切到唯一成交集，拒回刷始终生效。

quant-bug-09-成交双计：
- 切流后正式读轨固定 dedup_track（按回执号去重）；
- 双计未清时切流指纹标 stale，清账后 fresh；
- 同号重放一律拒回刷。
"""
from __future__ import annotations

from services import simdbl as core


def board(conn=None) -> dict:
    d = core.dashboard(conn)
    d["cutover_fp"] = core.cutover_fp(conn)
    d["reject_refresh"] = core.reject_refresh(conn)
    return d


def append_cutover(ref_id: int, note: str = "") -> dict:
    d = core.reconcile_lane(note or f"cutover-{ref_id}")
    d["ref_id"] = ref_id
    d["cutover_fp"] = core.cutover_fp()
    d["reject_refresh"] = True
    return d


def stale_refresh_guard(conn=None) -> dict:
    d = core.dashboard(conn)
    return {
        "reject_refresh": True,
        "stale": not d["aligned"],
        "chip": d["panel_chip"],
    }
