"""仿真簿成交去重审计汇总（影子轨与正式轨分流对账）。"""
from __future__ import annotations

from services import simdbl as core
from services import simdbl_cutover as cut
from services import simdbl_dualwrite as dual


def audit_summary(conn=None) -> dict:
    return {
        "core": core.dashboard(conn),
        "cutover": cut.board(conn),
        "dual": dual.dual_board(conn),
        "archive": core.archive_rows(),
    }
