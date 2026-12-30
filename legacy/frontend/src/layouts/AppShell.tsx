import { useEffect, useState } from 'react';
import { OFFLINE_DASHBOARD_DATA } from '../data/offlineFallbackData';
import { offlineDb, type LocalDbStatus } from '../db/sqliteAdapter';
import { useOrientation } from '../hooks/useOrientation';
import type { ActiveView, DashboardPayload, FocusMode, HitlProposal, ThemeMode } from '../types';
import { AgritourismVisuals } from '../visuals/AgritourismVisuals';
import { LotDagGraph } from '../visuals/LotDagGraph';
import { ProductionVisuals } from '../visuals/ProductionVisuals';
import { PropertyContainer3D } from '../visuals/PropertyContainer3D';

const NAV_ITEMS: Array<{ id: ActiveView; label: string; short: string }> = [
  { id: 'dashboard', label: 'Ops Dashboard', short: 'Ops' },
  { id: 'dag', label: 'M:N Lineage', short: 'DAG' },
  { id: 'property3d', label: '3D Property', short: '3D' },
  { id: 'csa', label: 'CSA & Tours', short: 'CSA' },
  { id: 'agent', label: 'Agent HITL', short: 'Agent' },
];

export function AppShell() {
  const { orientation, width, height } = useOrientation();
  const isLandscape = orientation === 'landscape';

  const [mode, setMode] = useState<FocusMode>('production');
  const [theme, setTheme] = useState<ThemeMode>('daylight');
  const [activeView, setActiveView] = useState<ActiveView>('dashboard');
  const [data, setData] = useState<DashboardPayload>(OFFLINE_DASHBOARD_DATA);
  const [dbStatus, setDbStatus] = useState<LocalDbStatus>(offlineDb.getStatus());
  const [fieldNote, setFieldNote] = useState('');
  const [backupBanner, setBackupBanner] = useState<string | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [sseConnected, setSseConnected] = useState(false);

  const resolveHubBase = (): string | null => {
    const injected = (window as unknown as { __AGRI_HUB_BASE__?: string }).__AGRI_HUB_BASE__;
    if (injected) return injected;
    if (import.meta.env.DEV && typeof window !== 'undefined' && window.location.hostname === '127.0.0.1') {
      return '';
    }
    return null;
  };

  // Initialize local Capacitor SQLite / offline store once without unmounting on rotation
  useEffect(() => {
    void offlineDb.init().then(setDbStatus);
  }, []);

  // Optional local-LAN hub sync + SSE stream (fails silently offline; zero external URLs)
  useEffect(() => {
    const hubBase = resolveHubBase();
    if (hubBase === null) return;
    let active = true;
    fetch(`${hubBase}/api/dashboard?mode=${mode}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((payload: DashboardPayload | null) => {
        if (active && payload) {
          setData(payload);
          offlineDb.markSynced();
          setDbStatus(offlineDb.getStatus());
        }
      })
      .catch(() => {
        /* Stay offline seamlessly */
      });

    if (typeof EventSource !== 'undefined') {
      const es = new EventSource(`${hubBase}/api/events/stream`);
      es.addEventListener('connected', () => setSseConnected(true));
      es.onerror = () => setSseConnected(false);
      return () => {
        active = false;
        es.close();
      };
    }
    return () => {
      active = false;
    };
  }, [mode]);

  const handleSubmitStructurePrompt = async (promptText: string, targetMode: FocusMode) => {
    setErrorBanner(null);
    const hubBase = resolveHubBase();
    if (hubBase !== null) {
      try {
        const resp = await fetch(`${hubBase}/api/structures/plan`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            prompt_text: promptText,
            focus_mode: targetMode,
            anchor_lat: targetMode === 'agritourism' ? 38.5462 : 38.5447,
            anchor_lon: targetMode === 'agritourism' ? -121.7379 : -121.7404,
          }),
        });
        if (!resp.ok) {
          const err = await resp.json().catch(() => ({ detail: 'Structure placement rejected by safety gate' }));
          setErrorBanner(String(err.detail || 'Structure placement blocked'));
          return;
        }
        const proposal = (await resp.json()) as HitlProposal;
        setData((prev) => ({
          ...prev,
          pending_hitl: [proposal, ...prev.pending_hitl],
        }));
        return;
      } catch {
        // Fall through to pure-offline local synthesis
      }
    }

    const newId = `struct-local-${Date.now().toString(36)}`;
    const isAgri = targetMode === 'agritourism';
    const proposal: HitlProposal = {
      design_id: newId,
      status: 'pending_hitl_approval',
      focus_mode: targetMode,
      prompt_text: promptText,
      anchor_lat: isAgri ? 38.5462 : 38.5447,
      anchor_lon: isAgri ? -121.7379 : -121.7404,
      watertight_ok: true,
      hitl_interrupt: {
        type: 'hitl_approval_required',
        tool_name: 'commit_structure_to_property',
        design_id: newId,
        focus_mode: targetMode,
        message: `Approve placing ${isAgri ? 'tasting pavilion' : 'greenhouse'} (${targetMode} mode) into SQLite & property.gpkg?`,
      },
      stats: isAgri ? data.structures[1].stats : data.structures[0].stats,
    };
    setData((prev) => ({
      ...prev,
      pending_hitl: [proposal, ...prev.pending_hitl],
    }));
  };

  const handleApproveProposal = async (designId: string, approved: boolean) => {
    const hubBase = resolveHubBase();
    if (hubBase !== null) {
      try {
        await fetch(`${hubBase}/api/hitl/decision`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ proposal_id: designId, approved }),
        });
        const refreshed = await fetch(`${hubBase}/api/dashboard?mode=${mode}`);
        if (refreshed.ok) {
          setData((await refreshed.json()) as DashboardPayload);
          return;
        }
      } catch {
        // Fall through to offline state commit
      }
    }

    setData((prev) => {
      const target = prev.pending_hitl.find((p) => p.design_id === designId);
      const remaining = prev.pending_hitl.filter((p) => p.design_id !== designId);
      if (!target || !approved) {
        return { ...prev, pending_hitl: remaining };
      }
      return {
        ...prev,
        pending_hitl: remaining,
        structures: [
          {
            id: target.design_id,
            focus_mode: target.focus_mode,
            prompt_text: target.prompt_text,
            cad_engine: 'sculta',
            glb_path: `gis/models/${target.design_id}.glb`,
            anchor_lat: target.anchor_lat,
            anchor_lon: target.anchor_lon,
            azimuth_deg: target.stats.shared.azimuth_deg,
            footprint_m2: target.stats.shared.footprint_m2,
            usable_area_m2: target.stats.shared.usable_area_m2,
            volume_m3: target.stats.shared.volume_m3,
            roof_catchment_m2: target.stats.shared.roof_catchment_m2,
            guest_capacity: target.stats.agritourism?.guest_capacity ?? 0,
            watertight_ok: 1,
            stats: target.stats,
          },
          ...prev.structures,
        ],
      };
    });
  };

  const handleExportBackup = async (kind: 'sqlite' | 'gpkg') => {
    const res = await offlineDb.exportBackupBlob(kind, JSON.stringify({ exported_at: new Date().toISOString(), mode, data }));
    setBackupBanner(`Exported ${res.filename} (${res.bytes} bytes)`);
  };

  const packTotal = data.csa_inventory.reduce((acc, i) => acc + i.qty_total, 0);
  const packBooked = data.csa_inventory.reduce((acc, i) => acc + (i.qty_total - i.qty_available), 0);
  const packPct = packTotal > 0 ? Math.round((packBooked / packTotal) * 100) : 0;

  return (
    <div
      className={`app-root theme-${theme} orient-${orientation}`}
      data-testid="agri-os-shell"
      data-mode={mode}
      data-orientation={orientation}
      data-theme={theme}
    >
      {/* Left Navigation Rail (Landscape / Tablet) */}
      {isLandscape && (
        <nav className="left-rail" aria-label="Primary navigation" data-testid="left-rail">
          <div className="rail-brand">AGRI</div>
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`rail-btn ${activeView === item.id ? 'nav-active' : ''}`}
              onClick={() => setActiveView(item.id)}
              data-testid={`nav-${item.id}`}
            >
              <span>{item.short}</span>
            </button>
          ))}
        </nav>
      )}

      <div className="workspace-column">
        {/* Sticky Top Bar: Dual-Mode Switch + Theme Switch + Unsaved Field Note State */}
        <header className="top-bar">
          <div className="title-cluster">
            <h1>Offline-First Agricultural OS</h1>
            <span className="meta-caption">
              {dbStatus.engine} · {orientation} ({width}×{height}) · {sseConnected ? 'LAN SSE Live' : '100% Offline'}
            </span>
          </div>

          <div className="controls-cluster">
            <div className="mode-toggle" role="group" aria-label="Operating Mode Switch">
              <button
                type="button"
                className={`btn-touch mode-btn ${mode === 'production' ? 'mode-active-prod' : ''}`}
                onClick={() => setMode('production')}
                data-testid="mode-production"
              >
                Production
              </button>
              <button
                type="button"
                className={`btn-touch mode-btn ${mode === 'agritourism' ? 'mode-active-agri' : ''}`}
                onClick={() => setMode('agritourism')}
                data-testid="mode-agritourism"
              >
                Agritourism
              </button>
            </div>

            <button
              type="button"
              className="btn-touch btn-secondary"
              onClick={() => setTheme((t) => (t === 'daylight' ? 'amoled' : 'daylight'))}
              data-testid="theme-toggle"
            >
              {theme === 'daylight' ? 'AMOLED Dark' : 'Daylight'}
            </button>
          </div>
        </header>

        {/* Persistent Field Log Strip (proves zero unsaved form state loss on mode/orientation flips) */}
        <div className="field-strip">
          <label htmlFor="quick-field-note" className="sr-only">
            Quick offline field note
          </label>
          <input
            id="quick-field-note"
            data-testid="field-note-input"
            type="text"
            value={fieldNote}
            onChange={(e) => setFieldNote(e.target.value)}
            placeholder={`Quick ${mode} field note (preserved across mode & portrait/landscape flips)...`}
          />
          <button type="button" className="btn-touch btn-secondary" onClick={() => handleExportBackup('sqlite')}>
            Backup .sqlite
          </button>
          <button type="button" className="btn-touch btn-secondary" onClick={() => handleExportBackup('gpkg')}>
            Export .gpkg
          </button>
        </div>
        {backupBanner && <div className="alert-strip alert-info">{backupBanner}</div>}
        {errorBanner && <div className="alert-strip alert-danger">{errorBanner}</div>}

        {/* Main Content Pane */}
        <main className="main-scroll" data-testid="main-content">
          {activeView === 'dashboard' &&
            (mode === 'production' ? (
              <ProductionVisuals data={data.production} orientation={orientation} />
            ) : (
              <AgritourismVisuals data={data.agritourism} orientation={orientation} />
            ))}

          {activeView === 'dag' && (
            <LotDagGraph nodes={data.production.dag.nodes} edges={data.production.dag.edges} orientation={orientation} />
          )}

          {activeView === 'property3d' && (
            <PropertyContainer3D
              mode={mode}
              orientation={orientation}
              structures={data.structures}
              pendingProposals={data.pending_hitl}
              onSubmitPrompt={handleSubmitStructurePrompt}
              onApproveProposal={handleApproveProposal}
            />
          )}

          {activeView === 'csa' && (
            <div className={isLandscape ? 'grid-2' : 'stack-1'} data-testid="csa-panel">
              <section className="card">
                <div className="card-header">
                  <h3>CSA &amp; Visitor Fulfillment Pack-Rate</h3>
                  <span className="pill">{packPct}% Reserved</span>
                </div>
                <div className="progress-track" aria-label="Fulfillment pack rate progress">
                  <div className="progress-fill" style={{ width: `${Math.max(8, packPct)}%` }} />
                </div>
                <div className="mini-list">
                  {data.csa_inventory
                    .filter((i) => i.focus_mode === mode)
                    .map((item) => (
                      <div key={item.id} className="mini-row">
                        <span>
                          <strong>{item.title}</strong> ({item.item_type})
                        </span>
                        <span>
                          {item.qty_available}/{item.qty_total} left · ${(item.unit_price_cents / 100).toFixed(2)}
                        </span>
                      </div>
                    ))}
                </div>
              </section>

              <section className="card">
                <div className="card-header">
                  <h3>Unified Single-Sheet Pack List ({data.pack_list.fulfillment_cycle})</h3>
                  <span className="pill">{data.pack_list.row_count} Consolidated Row(s)</span>
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Depot</th>
                        <th>Member</th>
                        <th>Base Share</th>
                        <th>Add-ons</th>
                        <th>Swaps</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.pack_list.rows.map((r) => (
                        <tr key={r.member_id}>
                          <td>{r.depot}</td>
                          <td>{r.member_name}</td>
                          <td>{r.base_shares.join(', ') || '-'}</td>
                          <td>{r.addons.join(', ') || '-'}</td>
                          <td>{r.swaps.join(', ') || '-'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}

          {activeView === 'agent' && (
            <div className={isLandscape ? 'grid-2' : 'stack-1'} data-testid="agent-console">
              <section className="card">
                <div className="card-header">
                  <h3>Founder OS Local LLM Brain &amp; Skills</h3>
                  <span className="pill">offline_private Default</span>
                </div>
                <p className="muted">
                  Multi-provider router: Local llama-server (primary) · NVIDIA NIM · Groq · Google Gemini · OpenRouter.
                  Progressive disclosure index loaded ({data.skills.length} skills, ~45 tokens/skill):
                </p>
                <div className="mini-list">
                  {data.skills.map((sk) => (
                    <div key={sk.name} className="mini-row">
                      <span>
                        <code>{sk.name}</code> — {sk.description}
                      </span>
                      <span className="pill">~{sk.approx_tokens} tok</span>
                    </div>
                  ))}
                </div>
              </section>

              <section className="card">
                <div className="card-header">
                  <h3>HITL Approval Queue (LangGraph interrupt)</h3>
                  <span className="pill">{data.pending_hitl.length} Pending</span>
                </div>
                {data.pending_hitl.length === 0 ? (
                  <p className="muted">
                    No pending mutating writes. Synthesize a structure in the 3D Property tab to inspect a live HITL
                    approval card.
                  </p>
                ) : (
                  data.pending_hitl.map((p) => (
                    <div key={p.design_id} className="hitl-card">
                      <strong>{p.hitl_interrupt.tool_name}</strong>
                      <p>{p.hitl_interrupt.message}</p>
                      <div className="hitl-actions">
                        <button
                          type="button"
                          className="btn-primary btn-touch"
                          onClick={() => handleApproveProposal(p.design_id, true)}
                        >
                          Approve
                        </button>
                        <button
                          type="button"
                          className="btn-danger btn-touch"
                          onClick={() => handleApproveProposal(p.design_id, false)}
                        >
                          Reject
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </section>
            </div>
          )}
        </main>

        {/* Bottom Navigation Bar (Portrait / Narrow) */}
        {!isLandscape && (
          <nav className="bottom-nav" aria-label="Primary navigation" data-testid="bottom-nav">
            {NAV_ITEMS.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`bottom-btn ${activeView === item.id ? 'nav-active' : ''}`}
                onClick={() => setActiveView(item.id)}
                data-testid={`nav-${item.id}`}
              >
                {item.short}
              </button>
            ))}
          </nav>
        )}
      </div>
    </div>
  );
}
