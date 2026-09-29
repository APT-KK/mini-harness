def compute_total(items, tax_rate=0.0):
    """items: list of (price, qty). Returns total including tax, rounded to 2dp."""
    subtotal = sum(price * qty for price, qty in items)
    return round(subtotal * (1 + tax_rate), 2)
