from .pricing import calc_total


def checkout(cart, tax_rate=0.18):
    total = calc_total(cart, tax_rate)
    return {"total": total, "items": len(cart)}
