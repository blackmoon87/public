"""Mini store sample: page -> controller -> model -> db (depth 4+).

charge_card comes from the external paymentsdk library: recorded in the
map as a reference (inputs we pass, result we expect), never mapped
inside — same rule for any language's libraries.
"""
from paymentsdk import charge_card  # external library, not our code

def checkout_page(cart_id, address):          # page (frontend)
    order_id = place_order(cart_id, address)  # frontend calls backend for a result
    return render_confirmation(order_id)

def render_confirmation(order_id):            # page (frontend)
    return f"Order {order_id} confirmed"

def place_order(cart_id, address):            # controller (backend)
    total = calc_total(cart_id)
    charge_card(total, address)               # external: expect charge_id or error
    return save_order(cart_id, address, total)

def calc_total(cart_id):                      # model (backend)
    items = load_cart(cart_id)
    return sum(i["price"] for i in items)

def load_cart(cart_id):                       # model (backend)
    return db_query("cart", cart_id)

def save_order(cart_id, address, total):      # model (backend)
    return db_insert("orders", (cart_id, address, total))

def db_query(table, key):                     # db layer
    return [{"price": 10}]

def db_insert(table, row):                    # db layer
    return 42
