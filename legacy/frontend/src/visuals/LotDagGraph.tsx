import { useEffect, useRef, useState } from 'react';
import cytoscape, { type Core } from 'cytoscape';
import type { DagEdge, DagNode } from '../types';

interface LotDagGraphProps {
  nodes: DagNode[];
  edges: DagEdge[];
  orientation: 'portrait' | 'landscape';
}

/**
 * Interactive offline-bundled Cytoscape.js M:N lot_edges DAG viewer (SPEC.md Sec 8.2.3).
 * Switches layout direction automatically between TB (portrait) and LR (landscape)
 * and invokes cy.resize(); cy.fit(undefined, 24) without losing selection state.
 */
export function LotDagGraph({ nodes, edges, orientation }: LotDagGraphProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const cyRef = useRef<Core | null>(null);
  const [selectedNode, setSelectedNode] = useState<DagNode | null>(nodes[0] ?? null);

  const direction = orientation === 'portrait' ? 'TB' : 'LR';

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const elements = [
      ...nodes.map((n) => ({
        data: {
          id: n.id,
          label: `${n.label}\n${n.stage}`,
          health: n.health_status,
        },
      })),
      ...edges.map((e) => ({
        data: {
          id: e.id,
          source: e.source,
          target: e.target,
          label: `${e.edge_type} (${e.qty_used}${e.unit})`,
        },
      })),
    ];

    let cy: Core;
    try {
      cy = cytoscape({
        container: el,
        elements,
        style: [
          {
            selector: 'node',
            style: {
              label: 'data(label)',
              'text-wrap': 'wrap',
              'text-valign': 'center',
              'text-halign': 'center',
              'background-color': '#1b5e20',
              color: '#ffffff',
              'font-size': '10px',
              width: 78,
              height: 44,
              shape: 'round-rectangle',
              'border-width': 2,
              'border-color': '#81c784',
            },
          },
          {
            selector: 'node[health = "suspect"]',
            style: { 'background-color': '#e65100', 'border-color': '#ffcc80' },
          },
          {
            selector: 'node[health = "contaminated"]',
            style: { 'background-color': '#b71c1c', 'border-color': '#ef9a9a' },
          },
          {
            selector: 'edge',
            style: {
              width: 2,
              'line-color': '#78909c',
              'target-arrow-color': '#78909c',
              'target-arrow-shape': 'triangle',
              'curve-style': 'bezier',
              label: 'data(label)',
              'font-size': '9px',
              color: '#90a4ae',
              'text-rotation': 'autorotate',
            },
          },
        ],
        layout: {
          name: 'breadthfirst',
          directed: true,
          padding: 20,
          spacingFactor: 1.25,
          transform: (_node, pos) => (direction === 'LR' ? { x: pos.y, y: pos.x } : pos),
        },
      });
    } catch {
      return;
    }

    cy.on('tap', 'node', (evt) => {
      const id = evt.target.id();
      const found = nodes.find((n) => n.id === id);
      if (found) setSelectedNode(found);
    });

    cyRef.current = cy;
    return () => {
      cy.destroy();
      cyRef.current = null;
    };
  }, [nodes, edges]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.layout({
      name: 'breadthfirst',
      directed: true,
      padding: 20,
      spacingFactor: 1.25,
      transform: (_node, pos) => (direction === 'LR' ? { x: pos.y, y: pos.x } : pos),
    }).run();
    cy.resize();
    cy.fit(undefined, 24);
  }, [direction]);

  return (
    <div className="card" data-testid="lot-dag-container" data-dag-direction={direction}>
      <div className="card-header">
        <h3>M:N Transformation Lineage DAG (lot_edges)</h3>
        <span className="pill">Flow: {direction}</span>
      </div>
      <div ref={containerRef} className="dag-canvas" />
      {selectedNode && (
        <div className="dag-inspector">
          <strong>{selectedNode.tlc || selectedNode.id}</strong> — {selectedNode.sku_or_taxon} · Stage:{' '}
          <code>{selectedNode.stage}</code> · Qty: {selectedNode.qty_remaining} {selectedNode.unit} · Health:{' '}
          <span className={`badge badge-${selectedNode.health_status}`}>{selectedNode.health_status}</span>
        </div>
      )}
    </div>
  );
}
