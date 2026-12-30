import { useMemo } from 'react';
import type { EChartsOption } from 'echarts';
import type { DashboardPayload } from '../types';
import { EChartsBox } from './EChartsBox';

interface ProductionVisualsProps {
  data: DashboardPayload['production'];
  orientation: 'portrait' | 'landscape';
}

const FIBER_STAGES = [
  'HARVESTED_STALK',
  'RETTING',
  'BALED_STORAGE',
  'DECORTICATED',
  'GRADED_SALEABLE',
];

export function ProductionVisuals({ data, orientation }: ProductionVisualsProps) {
  const isLandscape = orientation === 'landscape';

  const ganttOption: EChartsOption = useMemo(() => {
    const beds = data.crop_plans.map((p) => `${p.bed_name}: ${p.variety}`);
    const durations = data.crop_plans.map((p) => {
      const start = Date.parse(p.bed_start_date);
      const end = Date.parse(p.bed_end_date);
      return Math.max(7, Math.round((end - start) / 86400000));
    });
    return {
      tooltip: { trigger: 'axis' },
      grid: { left: isLandscape ? 180 : 120, right: 20, top: 24, bottom: 28 },
      xAxis: { type: 'value', name: isLandscape ? 'Days (12-wk view)' : 'Days (4-wk view)' },
      yAxis: { type: 'category', data: beds, axisLabel: { width: isLandscape ? 160 : 105, overflow: 'truncate' } },
      series: [
        {
          name: 'Bed Occupancy (days)',
          type: 'bar',
          data: durations.map((d, i) => ({
            value: d,
            itemStyle: { color: data.crop_plans[i]?.is_intercrop ? '#26a69a' : '#2e7d32' },
          })),
        },
      ],
    };
  }, [data.crop_plans, isLandscape]);

  const benchHeatmapOption: EChartsOption = useMemo(() => {
    const benches = Object.keys(data.bench_heatmap);
    const weeks = Array.from(
      new Set(benches.flatMap((b) => data.bench_heatmap[b].map((w) => w.week))),
    ).sort();
    const cells: Array<[number, number, number]> = [];
    benches.forEach((b, y) => {
      data.bench_heatmap[b].forEach((entry) => {
        const x = weeks.indexOf(entry.week);
        if (x >= 0) cells.push([x, y, entry.occupancy_pct]);
      });
    });
    return {
      tooltip: { position: 'top' },
      grid: { left: 76, right: 16, top: 18, bottom: 32 },
      xAxis: { type: 'category', data: weeks },
      yAxis: { type: 'category', data: benches },
      visualMap: { min: 0, max: 100, show: false, inRange: { color: ['#c8e6c9', '#ffb74d', '#d32f2f'] } },
      series: [
        {
          name: 'Bench Occupancy %',
          type: 'heatmap',
          data: cells,
          label: { show: true, formatter: '{@[2]}%' },
        },
      ],
    };
  }, [data.bench_heatmap]);

  const flowerReconOption: EChartsOption = useMemo(() => {
    const skus = Object.keys(data.flower_reconciliation.fulfilled);
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0 },
      grid: { left: 46, right: 16, top: 34, bottom: 26 },
      xAxis: { type: 'category', data: skus },
      yAxis: { type: 'value', name: 'Stems' },
      series: [
        { name: 'Fulfilled', type: 'bar', stack: 'stems', data: skus.map((s) => data.flower_reconciliation.fulfilled[s] ?? 0), itemStyle: { color: '#2e7d32' } },
        { name: 'Surplus', type: 'bar', stack: 'stems', data: skus.map((s) => data.flower_reconciliation.surplus_pool[s] ?? 0), itemStyle: { color: '#0288d1' } },
        { name: 'Shortfall Buy-in', type: 'bar', data: skus.map((s) => data.flower_reconciliation.shortfall_buy_in[s] ?? 0), itemStyle: { color: '#e65100' } },
      ],
    };
  }, [data.flower_reconciliation]);

  const fiberMassOption: EChartsOption = useMemo(() => {
    const labels = data.fiber_lots.map((f) => f.sku_or_taxon.split(':').pop() || f.tlc);
    return {
      tooltip: { trigger: 'axis' },
      grid: { left: 48, right: 16, top: 20, bottom: 28 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'kg' },
      series: [
        {
          name: 'Co-product Mass (kg)',
          type: 'bar',
          data: data.fiber_lots.map((f) => f.qty_remaining),
          itemStyle: { color: '#6d4c41' },
        },
      ],
    };
  }, [data.fiber_lots]);

  const moisturePct = data.fiber_lots[0]?.moisture_pct ?? 14.8;
  const moistureGaugeOption: EChartsOption = useMemo(
    () => ({
      series: [
        {
          type: 'gauge',
          min: 8,
          max: 22,
          detail: { formatter: '{value}%', fontSize: 16 },
          axisLine: {
            lineStyle: {
              width: 12,
              color: [
                [4 / 14, '#ffa726'],
                [6 / 14, '#2e7d32'],
                [8 / 14, '#0288d1'],
                [1, '#c62828'],
              ],
            },
          },
          data: [{ value: moisturePct, name: 'Fiber Moisture' }],
        },
      ],
    }),
    [moisturePct],
  );

  const adgAndBeOption: EChartsOption = useMemo(() => {
    const be = data.mushroom_be[0];
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0 },
      grid: { left: 48, right: 48, top: 34, bottom: 28 },
      xAxis: { type: 'category', data: data.livestock_adg.map((a) => a.label) },
      yAxis: [
        { type: 'value', name: 'ADG kg/d' },
        { type: 'value', name: 'BE %', max: 120 },
      ],
      series: [
        {
          name: 'Livestock ADG',
          type: 'line',
          smooth: true,
          data: data.livestock_adg.map((a) => a.adg_kg_day),
          itemStyle: { color: '#1565c0' },
        },
        {
          name: `Mushroom BE% (${be?.be_pct ?? 96}%)`,
          type: 'bar',
          yAxisIndex: 1,
          data: [62, 96, 96, be?.be_pct ?? 96],
          itemStyle: { color: '#7b1fa2' },
        },
      ],
    };
  }, [data.livestock_adg, data.mushroom_be]);

  return (
    <div className={isLandscape ? 'grid-2' : 'stack-1'} data-testid="production-visuals">
      <section className="card">
        <div className="card-header">
          <h3>Food Crops — Bed Succession Gantt</h3>
          <span className="pill">{data.lockouts.length} PHI/REI Lockout</span>
        </div>
        <EChartsBox option={ganttOption} height={220} ariaLabel="Food crop bed succession Gantt chart" />
        {data.lockouts.map((l) => (
          <div key={l.log_id} className="alert-strip alert-warn">
            <strong>LOCKOUT:</strong> {l.asset_name} · REI until <code>{l.rei_until?.slice(0, 10)}</code> · PHI until{' '}
            <code>{l.phi_until?.slice(0, 10)}</code>
          </div>
        ))}
      </section>

      <section className="card">
        <div className="card-header">
          <h3>Ornamentals — Bench Peak Heatmap & Cut-Flower Math</h3>
          <span className="pill">Overlap Aware</span>
        </div>
        <div className={isLandscape ? 'grid-2-tight' : 'stack-1'}>
          <EChartsBox option={benchHeatmapOption} height={190} ariaLabel="Nursery bench weekly occupancy heatmap" />
          <EChartsBox option={flowerReconOption} height={190} ariaLabel="Cut flower weekly reconciliation chart" />
        </div>
      </section>

      <section className="card">
        <div className="card-header">
          <h3>Bast Fiber — 5-Stage Pipeline, Moisture & 1-to-N Mass Balance</h3>
          <span className="pill">12-14% Bale / 14-16% Decort</span>
        </div>
        <div className="stage-pills" aria-label="Fiber 5-stage pipeline">
          {FIBER_STAGES.map((st, idx) => (
            <span key={st} className={`stage-chip ${idx <= 3 ? 'stage-done' : ''}`}>
              {idx + 1}. {st.replace('_', ' ')}
            </span>
          ))}
        </div>
        <div className={isLandscape ? 'grid-2-tight' : 'stack-1'}>
          <EChartsBox option={moistureGaugeOption} height={185} ariaLabel="Fiber moisture band gauge" />
          <EChartsBox option={fiberMassOption} height={185} ariaLabel="Fiber 1-to-N mass balance chart" />
        </div>
      </section>

      <section className="card">
        <div className="card-header">
          <h3>Livestock ADG, Vet Withdrawals & Mushroom BE%</h3>
          <span className="pill">{data.withdrawals.length} Active Vet Lock</span>
        </div>
        <EChartsBox option={adgAndBeOption} height={210} ariaLabel="Livestock ADG and Mushroom BE chart" />
        {data.withdrawals.map((w) => (
          <div key={w.id} className="alert-strip alert-danger">
            <strong>VET WITHDRAWAL HARD LOCK:</strong> {w.asset_name} ({w.medicine_product}) — Sale/slaughter blocked until{' '}
            <code>{w.withdrawal_end_date}</code>
          </div>
        ))}
      </section>
    </div>
  );
}
