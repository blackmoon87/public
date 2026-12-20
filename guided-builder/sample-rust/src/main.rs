// Mini store in Rust — same map, different language. The paymentsdk crate
// is an external reference: we record what we pass and expect back, its
// internals (in target/ and the cargo registry) are never mapped.
fn checkout_page(cart_id: i64, address: String) -> String {
    let order_id = place_order(cart_id, address);
    render_confirmation(order_id)
}
fn render_confirmation(order_id: i64) -> String {
    format!("order {}", order_id)
}
fn place_order(cart_id: i64, address: String) -> i64 {
    let total = calc_total(cart_id);
    let _charge_id = paymentsdk::charge_card(total, "tok".to_string());
    save_order(cart_id, address, total)
}
fn calc_total(cart_id: i64) -> f64 {
    let items = load_cart(cart_id);
    items.len() as f64
}
fn load_cart(cart_id: i64) -> Vec<String> {
    db_query("carts", cart_id)
}
fn save_order(cart_id: i64, address: String, total: f64) -> i64 {
    db_insert("orders", cart_id)
}
fn db_query(table: &str, key: i64) -> Vec<String> {
    vec![table.to_string(), key.to_string()]
}
fn db_insert(table: &str, key: i64) -> i64 {
    key + table.len() as i64
}
