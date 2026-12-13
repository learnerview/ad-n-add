"""Metric engine: the single source of truth for every reported number.

Only this module converts raw report snapshots into confirmed/pending values,
so temporal filtering and denominator rules are consistent everywhere (SRP).
"""
from __future__ import annotations

from typing import Optional

from .domain import MetricValue, Objective, Request, Status, Unit
from .ports import EvidenceCatalog
from .temporal import after, on_or_before, parse_date


class MetricEngine:
    def __init__(self, store: EvidenceCatalog):
        self.store = store

    # ------------------------------------------------------------- outcomes
    def outcomes(
        self, request: Request, delivery_ids: list[str]
    ) -> tuple[Optional[int], Status, list[str]]:
        """Aggregate the latest qualifying-outcome snapshot per delivery."""
        total = 0
        pending = False
        saw_report = False
        report_ids: list[str] = []
        for did in delivery_ids:
            rows = [
                r for r in self.store.outcomes_for(did)
                if r.event == request.success_event and on_or_before(r.reported_on, request.as_of)
            ]
            if not rows:
                continue
            # Prefer the true outcome stage, then the latest reporting date.
            rows.sort(key=lambda r: ((r.stage or "") == "outcome", parse_date(r.reported_on)), reverse=True)
            row = rows[0]
            saw_report = True
            report_ids.append(row.report_id)
            if row.count is None or (row.settles_on and after(row.settles_on, request.as_of)):
                pending = True
            else:
                total += int(row.count)
        if not saw_report:
            return None, Status.UNAVAILABLE, report_ids
        if pending and total == 0:
            return None, Status.PENDING, report_ids
        if pending:
            return None, Status.PARTIAL_WINDOW, report_ids
        return total, Status.CONFIRMED, report_ids

    # ------------------------------------------------------------ secondary
    def secondary(
        self, request: Request, delivery_ids: list[str]
    ) -> tuple[MetricValue, Optional[int], Optional[int], list[str]]:
        num = 0
        den = 0
        pending = False
        saw_report = False
        report_ids: list[str] = []
        windows: set[int] = set()
        for did in delivery_ids:
            rows = [
                r for r in self.store.secondary_for(did)
                if r.metric == request.secondary_metric and on_or_before(r.reported_on, request.as_of)
            ]
            if not rows:
                continue
            rows.sort(key=lambda r: parse_date(r.reported_on), reverse=True)
            row = rows[0]
            saw_report = True
            report_ids.append(row.report_id)
            if row.window_days:
                windows.add(int(row.window_days))
            if (
                row.numerator is None
                or row.denominator in (None, 0)
                or (row.settles_on and after(row.settles_on, request.as_of))
            ):
                pending = True
            else:
                num += int(row.numerator)
                den += int(row.denominator)

        if not saw_report:
            status = Status.UNAVAILABLE
        elif len(windows) > 1:
            status = Status.UNAVAILABLE
        elif pending and den == 0:
            status = Status.PENDING
        elif pending:
            status = Status.PARTIAL_WINDOW
        elif den == 0:
            status = Status.UNAVAILABLE
        else:
            status = Status.CONFIRMED

        value = (num / den * 100.0) if status == Status.CONFIRMED and den > 0 else None
        meets = None
        if status == Status.CONFIRMED and value is not None:
            meets = (value <= request.secondary_limit_pct) if request.secondary_operator == "<=" \
                else (value >= request.secondary_limit_pct)
        metric = MetricValue(
            name=request.secondary_metric,
            value=value,
            unit=Unit.PERCENT,
            status=status,
            operator=request.secondary_operator,
            limit=request.secondary_limit_pct,
            meets_limit=meets,
        )
        return metric, num, den, report_ids

    # -------------------------------------------------------------- primary
    def primary(
        self,
        request: Request,
        spend_usd: float,
        outcomes: Optional[int],
        status: Status,
        contribution_per_outcome: Optional[float] = None,
    ) -> MetricValue:
        name = request.objective.value
        value: Optional[float] = None
        unit = Unit.USD

        if status == Status.CONFIRMED and outcomes is not None:
            if request.objective == Objective.COST_PER_OUTCOME:
                value = (spend_usd / outcomes) if outcomes > 0 else None
                if value is None:
                    status = Status.UNAVAILABLE
            elif request.objective == Objective.MAX_CONFIRMED_OUTCOMES:
                value = float(outcomes)
                unit = Unit.COUNT
            elif request.objective == Objective.NET_VALUE:
                per_unit = contribution_per_outcome if contribution_per_outcome is not None \
                    else request.outcome_value_usd
                value = (outcomes * per_unit - spend_usd) if per_unit is not None else None
                if value is None:
                    status = Status.UNAVAILABLE

        return MetricValue(name=name, value=value, unit=unit, status=status)
