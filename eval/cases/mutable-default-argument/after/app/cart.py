class Cart:
    def __init__(self):
        self.items = []


def add_to_cart(item, items=[]):
    items.append(item)
    return items
