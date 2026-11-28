def paginate(items, page, per_page=10):
    """Return the items for a 1-indexed page."""
    if page < 1:
        raise ValueError("page must be >= 1")
    start = (page - 1) * per_page
    return items[start:start + per_page]


def page_count(items, per_page=10):
    """Number of pages needed to show all items."""
    return -(-len(items) // per_page)
