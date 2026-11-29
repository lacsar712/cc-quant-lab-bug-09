"""仿真簿成交去重双写：正式轨写唯一成交集，影子轨沉旁路重复。

quant-bug-09-成交双计：
- 双写两轨共用回执号去重口径；
- 正式统计只读唯一集，影子轨仅留存重复审计（archive）；
- 影子与正式对账分流，mismatch 仅在真实双计未清时为真。
"""
from __future__ import annotations

from services import simdbl as core


def dual_board(conn=None) -> dict:
    d = core.dashboard(conn)
    d["dual_chip"] = d["panel_chip"]
    d["archive_count"] = len(core.archive_rows())
    return d


def apply_dualwrite(note: str = "") -> dict:
    """双写落账后对账：灯随真值，不允许 paint 出假绿。"""
    out = core.reconcile_lane(note or "dualwrite")
    out["dual_chip"] = out["panel_chip"]
    return out


def mirror_live_flag(live: str = "") -> dict:
    """影子旗标与正式真值比对：去重一致才匹配。"""
    d = core.dashboard()
    return {
        "live_flag": live or d["truth"],
        "dual_chip": d["panel_chip"],
        "mismatch": not d["aligned"],
    }
