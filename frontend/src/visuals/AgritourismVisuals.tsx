import { useMemo } from 'react';
import type { EChartsOption } from 'echarts';
import type { DashboardPayload } from '../types';
import { EChartsBox } from './EChartsBox';

interface AgritourismVisualsProps {
  data: DashboardPayload['agritourism'];
  orientation: 'portrait' | 'landscape';
}

export function AgritourismVisuals({ data, orientation }: AgritourismVisualsProps) {
  const isLandscape = orientation === 'landscape';

  const bookingCapacityOption: EChartsOption = useMemo(() => {
    const titles = data.tour_slots.map((s) => s.title);
    const booked = data.tour_slots.map((s) => Math.max(0, s.qty_total - s.qty_available));
    const available = data.tour_slots.map((s) => s.qty_available);
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0 },
      grid: { left: 48, right: 16, top: 34, bottom: 28 },
      xAxis: { type: 'category', data: titles, axisLabel: { width: 120, overflow: 'truncate' } },
      yAxis: { type: 'value', name: 'Guests' },
      series: [
        { name: 'Booked', type: 'bar', stack: 'cap', data: booked, itemStyle: { color: '#ef6c00' } },
        { name: 'Open Slots', type: 'bar', stack: 'cap', data: available, itemStyle: { color: '#2e7d32' } },
      ],
    };
  }, [data.tour_slots]);

  const trailGradeOption: EChartsOption = useMemo(
    () => ({
      tooltip: { trigger: 'axis' },
      legend: { top: 0 },
      grid: { left: 46, right: 46, top: 34, bottom: 28 },
      xAxis: { type: 'category', data: data.trail_profile.map((p) => `${p.dist_m}m`) },
      yAxis: [
        { type: 'value', name: 'Elev (m)', min: 95 },
        { type: 'value', name: 'Grade %', max: 10 },
      ],
      series: [
        {
          name: 'Elevation (m)',
          type: 'line',
          areaStyle: { opacity: 0.2 },
          data: data.trail_profile.map((p) => p.elev_m),
          itemStyle: { color: '#00796b' },
        },
        {
          name: 'Slope Grade % (ADA <= 8%)',
          type: 'bar',
          yAxisIndex: 1,
          data: data.trail_profile.map((p) => p.grade_pct),
          itemStyle: { color: '#1976d2' },
        },
      ],
    }),
    [data.trail_profile],
  );

  return (
    <div className={isLandscape ? 'grid-2' : 'stack-1'} data-testid="agritourism-visuals">
      <section className="card">
        <div className="card-header">
          <h3>Guest Tour & U-Pick Slot Capacity</h3>
          <span className="pill">Atomic PocketBase Holds</span>
        </div>
        <EChartsBox option={bookingCapacityOption} height={220} ariaLabel="Agritourism tour and u-pick capacity chart" />
        <div className="mini-list">
          {data.tour_slots.map((slot) => (
            <div key={slot.id} className="mini-row">
              <span>{slot.title}</span>
              <strong>
                {slot.qty_available}/{slot.qty_total} open
              </strong>
            </div>
          ))}
        </div>
      </section>

      <section className="card">
        <div className="card-header">
          <h3>ADA Trail Elevation & Grade Profile</h3>
          <span className="pill">Max Grade &lt;= 8% Verified</span>
        </div>
        <EChartsBox option={trailGradeOption} height={220} ariaLabel="Trail elevation and ADA grade profile" />
      </section>

      <section className="card span-full">
        <div className="card-header">
          <h3>Live Biosecurity & REI Guest-Exclusion Safety Buffers</h3>
          <span className="pill">Auto-Enforced</span>
        </div>
        {data.exclusion_alerts.map((alert) => (
          <div key={alert.log_id} className="alert-strip alert-danger">
            <strong>GUEST EXCLUSION ACTIVE (REI):</strong> {alert.asset_name} closed to visitors until{' '}
            <code>{alert.rei_until}</code> — {alert.notes}
          </div>
        ))}
        {data.biosecurity_zones.map((z) => (
          <div key={z.id} className="alert-strip alert-warn">
            <strong>BIOSECURITY RESTRICTED ZONE:</strong> {z.name} ({z.asset_type}) — 30m minimum buffer from guest
            pavilions &amp; trails
          </div>
        ))}
      </section>
    </div>
  );
}
