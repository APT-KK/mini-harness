from . import pricing


def daily_report(orders):
    return {"revenue": sum(pricing.calc_total(o) for o in orders), "orders": len(orders)}
