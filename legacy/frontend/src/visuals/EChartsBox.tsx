import { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import type { EChartsOption } from 'echarts';

interface EChartsBoxProps {
  option: EChartsOption;
  height?: number;
  ariaLabel: string;
}

/**
 * 100% offline-bundled Apache ECharts wrapper with 50ms rAF-debounced ResizeObserver (SPEC.md Sec 8.2.3).
 * Resizes smoothly across portrait <-> landscape rotations without unmounting React state.
 */
export function EChartsBox({ option, height = 240, ariaLabel }: EChartsBoxProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    let chart: echarts.ECharts | null = null;
    try {
      chart = echarts.init(el, undefined, { renderer: 'svg' });
      chartRef.current = chart;
      chart.setOption(option);
    } catch {
      // jsdom without layout dimensions
      return;
    }

    let timer: number | undefined;
    let rafId: number | undefined;
    const scheduleResize = () => {
      if (timer !== undefined) window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        rafId = window.requestAnimationFrame(() => {
          chartRef.current?.resize();
        });
      }, 50);
    };

    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(scheduleResize) : null;
    observer?.observe(el);
    window.addEventListener('orientationchange', scheduleResize);

    return () => {
      if (timer !== undefined) window.clearTimeout(timer);
      if (rafId !== undefined) window.cancelAnimationFrame(rafId);
      observer?.disconnect();
      window.removeEventListener('orientationchange', scheduleResize);
      chart?.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    chartRef.current?.setOption(option, { notMerge: true });
  }, [option]);

  return (
    <div
      ref={containerRef}
      role="img"
      aria-label={ariaLabel}
      style={{ width: '100%', height: `${height}px`, minWidth: 0 }}
    />
  );
}
