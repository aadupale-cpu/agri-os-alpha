// PocketBase Atomic Reservation & Expiry Sweep Hook (SPEC.md Section 7)
// Enforces atomic UPDATE ... WHERE id = {:item_id} AND qty_available >= {:qty}
// Returns HTTP 409 INSUFFICIENT_STOCK on oversell; expires abandoned carts after 15 minutes.

routerAdd('POST', '/api/agri/reserve', (c) => {
  const body = $apis.requestInfo(c).data;
  const itemId = String(body.item_id || '');
  const qty = parseInt(body.qty, 10) || 0;
  const memberId = String(body.member_id || '');
  const memberName = String(body.member_name || '');
  const depot = String(body.depot || 'farm_stand');
  const idempotencyKey = body.idempotency_key ? String(body.idempotency_key) : null;

  if (!itemId || qty <= 0 || !memberId) {
    return c.json(400, { error: 'INVALID_REQUEST', message: 'item_id, member_id, and positive qty required' });
  }

  let result = null;
  let statusCode = 200;

  $app.dao().runInTransaction((txDao) => {
    const db = txDao.db();
    const nowIso = new Date().toISOString();
    const stockRow = new DynamicModel({ cutoff_at: '', qty_available: 0 });
    db.newQuery('SELECT cutoff_at, qty_available FROM csa_stock WHERE id = {:id}')
      .bind({ id: itemId })
      .one(stockRow);

    if (stockRow.cutoff_at && nowIso > stockRow.cutoff_at) {
      statusCode = 409;
      result = { error: 'CUTOFF_PASSED', message: 'Fulfillment cutoff timestamp has passed' };
      return;
    }

    const res = db
      .newQuery(
        'UPDATE csa_stock SET qty_available = qty_available - {:qty}, updated = datetime(\'now\') ' +
          'WHERE id = {:item_id} AND qty_available >= {:qty}'
      )
      .bind({ item_id: itemId, qty: qty })
      .execute();

    if (res.rowsAffected() === 0) {
      statusCode = 409;
      result = { error: 'INSUFFICIENT_STOCK', message: 'Requested quantity unavailable' };
      return;
    }

    const holdId = 'hold-' + $security.randomString(12);
    const expiresAt = new Date(Date.now() + 15 * 60 * 1000).toISOString();
    db.newQuery(
      'INSERT INTO csa_holds (id, item_id, member_id, member_name, depot, qty, status, idempotency_key, expires_at) ' +
        'VALUES ({:id}, {:item_id}, {:member_id}, {:member_name}, {:depot}, {:qty}, \'held\', {:idem}, {:expires_at})'
    )
      .bind({
        id: holdId,
        item_id: itemId,
        member_id: memberId,
        member_name: memberName,
        depot: depot,
        qty: qty,
        idem: idempotencyKey,
        expires_at: expiresAt,
      })
      .execute();

    statusCode = 201;
    result = { id: holdId, item_id: itemId, qty: qty, status: 'held', expires_at: expiresAt };
  });

  return c.json(statusCode, result);
});

// 15-minute reservation expiry sweep releasing abandoned holds back to csa_stock
cronAdd('agri_sweep_expired_holds', '*/5 * * * *', () => {
  const nowIso = new Date().toISOString();
  $app.dao().runInTransaction((txDao) => {
    const db = txDao.db();
    const expired = arrayOf(new DynamicModel({ id: '', item_id: '', qty: 0 }));
    db.newQuery("SELECT id, item_id, qty FROM csa_holds WHERE status = 'held' AND expires_at <= {:now}")
      .bind({ now: nowIso })
      .all(expired);

    for (const h of expired) {
      db.newQuery("UPDATE csa_holds SET status = 'expired' WHERE id = {:id}").bind({ id: h.id }).execute();
      db.newQuery('UPDATE csa_stock SET qty_available = qty_available + {:qty} WHERE id = {:item_id}')
        .bind({ item_id: h.item_id, qty: h.qty })
        .execute();
    }
  });
});
