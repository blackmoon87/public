#!/bin/bash
# Demo: build the code map for sample/ (as at planning), query it, check it,
# then introduce a mismatch and watch the checker catch it.
set -e; cd "$(dirname "$0")"
DB=$(mktemp -u /tmp/codemap-demo-XXXX.db); trap 'rm -f "$DB" "$DB-wal" "$DB-shm"' EXIT
M="python3 codemap.py"
$M init --db "$DB"
$M add-file --db "$DB" --path store.py --kind controller
# nodes: pages / controller / models / db — inputs, outputs, layer
$M add-function --db "$DB" --name checkout_page --kind page --file store.py --layer frontend --inputs "cart_id:int, address:str" --outputs "html:str"
$M add-function --db "$DB" --name render_confirmation --kind page --file store.py --layer frontend --inputs "order_id:int" --outputs "html:str"
$M add-function --db "$DB" --name place_order --file store.py --class OrderController --layer backend --inputs "cart_id:int, address:str" --outputs "order_id:int"
$M add-function --db "$DB" --name calc_total --file store.py --class OrderModel --layer backend --inputs "cart_id:int" --outputs "total:float"
$M add-function --db "$DB" --name load_cart --file store.py --class CartModel --layer backend --inputs "cart_id:int" --outputs "items:list"
$M add-function --db "$DB" --name save_order --file store.py --class OrderModel --layer backend --inputs "cart_id:int, address:str, total:float" --outputs "order_id:int"
$M add-function --db "$DB" --name db_query --file store.py --layer backend --inputs "table:str, key:int" --outputs "rows:list"
$M add-function --db "$DB" --name db_insert --file store.py --layer backend --inputs "table:str, row:tuple" --outputs "id:int"
# external library: reference only — inputs we pass, result we expect,
# internals never mapped (same for Rust crates, PHP packages, npm, ...)
$M add-external --db "$DB" --library paymentsdk --name charge_card --inputs "amount:float, card_token:str" --outputs "charge_id:str" --notes "expected: charge succeeds returning charge_id, or raises PaymentError"
# calls with rules + where the result goes
$M add-call --db "$DB" --caller checkout_page --callee place_order --context "frontend calls backend controller for the order result" --result-goes "render_confirmation on the same page"
$M add-call --db "$DB" --caller checkout_page --callee render_confirmation --context "after order succeeds" --result-goes "user's browser"
$M add-call --db "$DB" --caller place_order --callee calc_total --context "controller asks model for total" --result-goes "save_order"
$M add-call --db "$DB" --caller place_order --callee charge_card --context "backend charges via external paymentsdk; save only if charge succeeds" --result-goes "charge_id checked in place_order, then save_order"
$M add-call --db "$DB" --caller place_order --callee save_order --context "persist the order" --result-goes "back to checkout_page"
$M add-call --db "$DB" --caller calc_total --callee load_cart --context "needs cart items" --result-goes "sum in calc_total"
$M add-call --db "$DB" --caller load_cart --callee db_query --context "read cart rows" --result-goes "calc_total"
$M add-call --db "$DB" --caller save_order --callee db_insert --context "insert order row" --result-goes "place_order"
echo; echo "=== who calls place_order? ==="; $M who-calls --db "$DB" place_order
echo; echo "=== deep chain from checkout_page ==="; $M chain --db "$DB" checkout_page
echo; echo "=== impact of changing db_query ==="; $M impact --db "$DB" db_query
echo; echo "=== who calls charge_card (external reference)? ==="; $M who-calls --db "$DB" charge_card
echo; echo "=== check map vs code (dependency dirs excluded, external call mapped) ==="; $M check --db "$DB" --root sample
echo; echo "=== now break it: agent adds a function + a call, map not updated ==="
cp -r sample /tmp/codemap-sample-broken
cat >> /tmp/codemap-sample-broken/store.py <<'PY'

def apply_coupon(cart_id, code):
    return db_query("coupons", code)
PY
python3 - <<'PY'
import re
p="/tmp/codemap-sample-broken/store.py"; s=open(p).read()
s=s.replace("total = calc_total(cart_id)", "total = calc_total(cart_id) + apply_coupon(cart_id, 'X')")
open(p,"w").write(s)
PY
$M check --db "$DB" --root /tmp/codemap-sample-broken || echo "(checker exit=$? — mismatch caught, as designed)"
rm -rf /tmp/codemap-sample-broken
