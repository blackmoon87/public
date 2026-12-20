#!/bin/bash
# Same SQLite map, Rust code: proves the map is language-agnostic and the
# checker now has a Rust adapter (target/ excluded, crate = reference).
set -e; cd "$(dirname "$0")"
DB=$(mktemp -u /tmp/codemap-rust-XXXX.db); trap 'rm -f "$DB" "$DB-wal" "$DB-shm"' EXIT
M="python3 codemap.py"
$M init --db "$DB"
$M add-function --db "$DB" --name checkout_page --kind page --file src/main.rs --layer frontend --inputs "cart_id:i64, address:String" --outputs "html:String"
$M add-function --db "$DB" --name render_confirmation --kind page --file src/main.rs --layer frontend --inputs "order_id:i64" --outputs "html:String"
$M add-function --db "$DB" --name place_order --file src/main.rs --layer backend --inputs "cart_id:i64, address:String" --outputs "order_id:i64"
$M add-function --db "$DB" --name calc_total --file src/main.rs --layer backend --inputs "cart_id:i64" --outputs "total:f64"
$M add-function --db "$DB" --name load_cart --file src/main.rs --layer backend --inputs "cart_id:i64" --outputs "items:Vec"
$M add-function --db "$DB" --name save_order --file src/main.rs --layer backend --inputs "cart_id:i64, address:String, total:f64" --outputs "order_id:i64"
$M add-function --db "$DB" --name db_query --file src/main.rs --layer backend --inputs "table:str, key:i64" --outputs "rows:Vec"
$M add-function --db "$DB" --name db_insert --file src/main.rs --layer backend --inputs "table:str, key:i64" --outputs "id:i64"
$M add-external --db "$DB" --library paymentsdk --name charge_card --inputs "amount:f64, card_token:String" --outputs "charge_id:String" --notes "expected: charge succeeds returning charge_id, or Err"
$M add-call --db "$DB" --caller checkout_page --callee place_order --context "frontend calls backend" --result-goes "render_confirmation"
$M add-call --db "$DB" --caller checkout_page --callee render_confirmation --context "after order" --result-goes "user"
$M add-call --db "$DB" --caller place_order --callee calc_total --context "needs total" --result-goes "save_order"
$M add-call --db "$DB" --caller place_order --callee charge_card --context "external crate, reference only" --result-goes "checked in place_order"
$M add-call --db "$DB" --caller place_order --callee save_order --context "persist" --result-goes "checkout_page"
$M add-call --db "$DB" --caller calc_total --callee load_cart --context "needs items" --result-goes "sum"
$M add-call --db "$DB" --caller load_cart --callee db_query --context "read rows" --result-goes "calc_total"
$M add-call --db "$DB" --caller save_order --callee db_insert --context "insert row" --result-goes "place_order"
echo; echo "=== deep chain (Rust) ==="; $M chain --db "$DB" checkout_page
echo; echo "=== check map vs Rust code (target/ excluded) ==="; $M check --db "$DB" --root sample-rust
echo; echo "=== break it: unmapped Rust function ==="
rm -rf /tmp/codemap-rust-broken; cp -r sample-rust /tmp/codemap-rust-broken
printf '\nfn apply_coupon(cart_id: i64) -> f64 { db_query("coupons", cart_id).len() as f64 }\n' >> /tmp/codemap-rust-broken/src/main.rs
$M check --db "$DB" --root /tmp/codemap-rust-broken || echo "(checker exit=$? — mismatch caught, as designed)"
rm -rf /tmp/codemap-rust-broken
