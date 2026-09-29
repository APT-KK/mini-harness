from . import pricing


def daily_report(orders):
    return {"revenue": sum(pricing.compute_total(o) for o in orders), "orders": len(orders)}
