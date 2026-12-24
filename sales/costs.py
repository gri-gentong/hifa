from decimal import Decimal

ZERO = Decimal("0")
MONEY = Decimal("0.01")


def invoice_snapshot_totals(invoice):
    lines = list(invoice.lines.all())
    revenue = sum((line.line_total for line in lines), ZERO)
    cost = sum((line.cost_total for line in lines), ZERO)
    return {"revenue": revenue, "cost": cost, "margin": revenue - cost}


def invoice_totals(invoice):
    snapshot = invoice_snapshot_totals(invoice)
    late_cost = sum(
        (cost.amount for line in invoice.lines.all() for cost in line.late_costs.all()),
        ZERO,
    )
    cost = snapshot["cost"] + late_cost
    statuses = {line.cost_status for line in invoice.lines.all()}
    cost_status = "provisional" if "provisional" in statuses else "final"
    return {
        "revenue": invoice.total,
        "snapshot_cost": snapshot["cost"],
        "late_cost": late_cost,
        "cogs": cost,
        "margin": invoice.total - cost,
        "cost_status": cost_status,
    }
