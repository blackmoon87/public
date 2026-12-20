"""Adversarial verification 2026-12-20: hard scenarios beyond test_pos.py."""
import pos, tempfile, os
def fresh():
    db = pos.db_connect(os.path.join(tempfile.mkdtemp(), "t.db"))
    wh = pos.add_branch(db, "wh"); b1 = pos.add_branch(db, "b1"); b2 = pos.add_branch(db, "b2")
    pos.add_product(db, "111", "milk", 6.0); pos.add_product(db, "222", "cheese", 40.0, weighed=1)
    return db, wh, b1, b2
def refused(fn):
    try: fn(); return False
    except (ValueError, PermissionError): return True

# branch isolation + FEFO across batches spanning sale
db,wh,b1,b2 = fresh()
pos.receive_stock(db,"111",b1,5,"2027-01-05"); pos.receive_stock(db,"111",b1,5,"2027-01-20"); pos.receive_stock(db,"111",b2,3,"2027-01-05")
assert refused(lambda: pos.checkout(db,b2,"s","cashier",[("111",5)],0,[("cash",30)]))  # b1 stock not sellable at b2
pos.checkout(db,b1,"s","cashier",[("111",7)],0,[("cash",42)])
qs=[r[0] for r in db.execute("SELECT qty FROM batches WHERE branch_id=? ORDER BY expiry",(b1,))]
assert qs==[0,3], qs  # earliest batch drained first, remainder from next
# duplicate lines cannot oversell
assert refused(lambda: pos.checkout(db,b1,"s","cashier",[("111",2),("111",2)],0,[("cash",24)]))
# expired never sold; weighed rounding; packaged fractional refused
db,wh,b1,b2 = fresh(); pos.receive_stock(db,"111",b1,10,"2020-01-01"); pos.receive_stock(db,"222",b1,5,"2027-01-01")
assert refused(lambda: pos.checkout(db,b1,"s","cashier",[("111",1)],0,[("cash",6)]))
_,t = pos.checkout(db,b1,"s","cashier",[("222",0.333)],0,[("cash",13.32)]); assert t==13.32
pos.receive_stock(db,"111",b1,10,"2027-01-01")
assert refused(lambda: pos.checkout(db,b1,"s","cashier",[("111",0.5)],0,[("cash",3)]))
# discount roles, split mismatch, negative games
assert refused(lambda: pos.checkout(db,b1,"s","cashier",[("111",1)],6,[("cash",5.64)]))
_,t = pos.checkout(db,b1,"m","manager",[("111",1)],20,[("cash",4.8)]); assert t==4.8
assert refused(lambda: pos.checkout(db,b1,"s","cashier",[("111",1)],0,[("cash",5)]))
assert refused(lambda: pos.checkout(db,b1,"s","cashier",[("111",-1)],0,[("cash",-6)]))
assert refused(lambda: pos.checkout(db,b1,"s","manager",[("111",1)],-50,[("cash",9)]))
assert refused(lambda: pos.checkout(db,b1,"s","cashier",[("111",1)],0,[("cash",100),("card",-94)]))
# return restocks expiry, expired return refused; transfer preserves expiry, self/negative refused
pos.return_item(db,b1,"111",2,"2027-02-01")
assert db.execute("SELECT qty FROM batches WHERE expiry='2027-02-01'").fetchone()[0]==2
assert refused(lambda: pos.return_item(db,b1,"111",1,"2020-01-01"))
db,wh,b1,b2 = fresh(); pos.receive_stock(db,"111",wh,10,"2027-03-01")
pos.transfer_stock(db,"111",wh,b1,4)
assert db.execute("SELECT expiry FROM batches WHERE branch_id=?",(b1,)).fetchone()[0]=="2027-03-01"
assert refused(lambda: pos.transfer_stock(db,"111",b1,b1,1))
assert refused(lambda: pos.transfer_stock(db,"111",wh,b1,-1))
# PO receiving + offline queue replay + daily report today-only
pos.warehouse_page(db,"Sup","111",50,"2027-04-01",wh); assert pos.stock_at(db,"111",wh)==56
assert refused(lambda: pos.receive_purchase_order(db,"Sup","111",-5,"2027-04-01",wh))
pos.checkout(db,b1,"s","cashier",[("111",1)],0,[("cash",6)],offline=1)
assert pos.replay_offline_queue(db)==1 and pos.replay_offline_queue(db)==0  # idempotent replay
db.execute("INSERT INTO sales(branch_id,cashier,total,created,offline) VALUES(?,?,?,'2020-01-01',0)",(b1,"x",999)); db.commit()
rep=pos.daily_report(db); assert rep["sales_count"]==1 and rep["sales_total"]==6.0, rep
print("ALL ADVERSARIAL TESTS PASS")
