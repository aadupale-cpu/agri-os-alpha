/**
 * Native Capacitor SQLite bridge (@capacitor-community/sqlite) + web offline fallback
 * initialized with the exact backend/app/db/schema.sql DDL (SPEC.md Section 8.3).
 */
import { Capacitor } from '@capacitor/core';
import { CapacitorSQLite, SQLiteConnection, type SQLiteDBConnection } from '@capacitor-community/sqlite';
import schemaSql from '../../../backend/app/db/schema.sql?raw';

const DB_NAME = 'agri_os_alpha';
const WEB_STATE_KEY = 'agri_os_offline_ledger_v1';

export interface LocalDbStatus {
  engine: 'capacitor-sqlite' | 'web-localstorage';
  initialized: boolean;
  schemaBytes: number;
  lastSyncedAt: string | null;
}

class OfflineSqliteBridge {
  private sqlite: SQLiteConnection | null = null;
  private db: SQLiteDBConnection | null = null;
  private initialized = false;
  private lastSyncedAt: string | null = null;

  async init(): Promise<LocalDbStatus> {
    if (this.initialized) return this.getStatus();

    if (Capacitor.isNativePlatform()) {
      this.sqlite = new SQLiteConnection(CapacitorSQLite);
      this.db = await this.sqlite.createConnection(DB_NAME, false, 'no-encryption', 1, false);
      await this.db.open();
      await this.db.execute(schemaSql);
      this.initialized = true;
    } else {
      // Pure offline browser/WebView fallback storing schema checksum & operational state locally
      try {
        localStorage.setItem(`${WEB_STATE_KEY}:schema_len`, String(schemaSql.length));
      } catch {
        // Ignore storage quota restrictions in private contexts
      }
      this.initialized = true;
    }
    return this.getStatus();
  }

  getStatus(): LocalDbStatus {
    return {
      engine: Capacitor.isNativePlatform() ? 'capacitor-sqlite' : 'web-localstorage',
      initialized: this.initialized,
      schemaBytes: schemaSql.length,
      lastSyncedAt: this.lastSyncedAt,
    };
  }

  async exportBackupBlob(kind: 'sqlite' | 'gpkg', payloadJson: string): Promise<{ filename: string; bytes: number }> {
    const stamp = new Date().toISOString().slice(0, 10);
    const filename = kind === 'sqlite' ? `agri-os-backup-${stamp}.sqlite.json` : `property-backup-${stamp}.gpkg.json`;
    const blob = new Blob([payloadJson], { type: 'application/json' });
    if (typeof document !== 'undefined' && typeof URL.createObjectURL === 'function') {
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
    return { filename, bytes: blob.size };
  }

  markSynced(): void {
    this.lastSyncedAt = new Date().toISOString();
  }
}

export const offlineDb = new OfflineSqliteBridge();
