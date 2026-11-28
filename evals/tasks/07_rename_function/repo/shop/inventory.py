STOCK = {"apple": 10, "pear": 4}


def in_stock(name, qty=1):
    return STOCK.get(name, 0) >= qty
