// PocketBase Migration: Atomic CSA Shares, Add-ons, and Agritourism Tour/U-Pick Slots (SPEC.md Sec 7)
/// <reference path="../pb_data/types.d.ts" />

migrate((db) => {
  db.newQuery(`
    CREATE TABLE IF NOT EXISTS csa_stock (
      id TEXT PRIMARY KEY,
      item_type TEXT NOT NULL CHECK (item_type IN ('csa_share','addon','tour_slot','upick_slot')),
      focus_mode TEXT NOT NULL DEFAULT 'production' CHECK (focus_mode IN ('production','agritourism')),
      sku TEXT NOT NULL,
      title TEXT NOT NULL,
      fulfillment_cycle TEXT NOT NULL,
      qty_total INTEGER NOT NULL CHECK (qty_total >= 0),
      qty_available INTEGER NOT NULL CHECK (qty_available >= 0),
      unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
      cutoff_at TEXT NOT NULL,
      slot_start_at TEXT,
      slot_end_at TEXT,
      updated TEXT NOT NULL DEFAULT (datetime('now'))
    );
  `).execute();

  db.newQuery(`
    CREATE TABLE IF NOT EXISTS csa_holds (
      id TEXT PRIMARY KEY,
      item_id TEXT NOT NULL REFERENCES csa_stock(id),
      member_id TEXT NOT NULL,
      member_name TEXT NOT NULL,
      depot TEXT NOT NULL,
      qty INTEGER NOT NULL CHECK (qty > 0),
      status TEXT NOT NULL DEFAULT 'held' CHECK (status IN ('held','confirmed','expired','cancelled')),
      idempotency_key TEXT UNIQUE,
      expires_at TEXT NOT NULL,
      swap_from TEXT,
      swap_to TEXT,
      created TEXT NOT NULL DEFAULT (datetime('now'))
    );
  `).execute();
}, (db) => {
  db.newQuery('DROP TABLE IF EXISTS csa_holds;').execute();
  db.newQuery('DROP TABLE IF EXISTS csa_stock;').execute();
});
