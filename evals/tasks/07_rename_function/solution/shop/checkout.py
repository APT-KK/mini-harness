from .pricing import compute_total


def checkout(cart, tax_rate=0.18):
    total = compute_total(cart, tax_rate)
    return {"total": total, "items": len(cart)}
