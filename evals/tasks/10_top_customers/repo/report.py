def top_customers(orders, n=3):
    """Return the n customers with the highest total spend as (name, total) tuples."""
    totals = {}
    for order in orders:
        totals[order["customer"]] = order["amount"]
    ranked = sorted(totals.items(), key=lambda kv: kv[1])
    return ranked[:n]
