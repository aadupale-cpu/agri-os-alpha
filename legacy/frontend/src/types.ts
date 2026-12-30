export type FocusMode = 'production' | 'agritourism';
export type ThemeMode = 'daylight' | 'amoled';
export type ActiveView = 'dashboard' | 'dag' | 'property3d' | 'csa' | 'agent';

export interface CropPlan {
  id: string;
  bed_asset_id: string;
  bed_name: string;
  crop_family: string;
  variety: string;
  bed_start_date: string;
  bed_end_date: string;
  planned_yield_kg: number | null;
  is_intercrop: number;
}

export interface LockoutAlert {
  log_id: string;
  asset_id: string;
  asset_name: string;
  guest_access: string;
  rei_until: string | null;
  phi_until: string | null;
  notes: string;
}

export interface BenchWeekOccupancy {
  week: string;
  used_cm2: number;
  capacity_cm2: number;
  occupancy_pct: number;
  exceeded: boolean;
}

export interface DagNode {
  id: string;
  tlc: string | null;
  domain: string;
  label: string;
  sku_or_taxon: string;
  stage: string;
  qty_remaining: number;
  unit: string;
  health_status: string;
}

export interface DagEdge {
  id: string;
  source: string;
  target: string;
  edge_type: string;
  qty_used: number;
  unit: string;
}

export interface StructureDesign {
  id: string;
  focus_mode: 'production' | 'agritourism' | 'hybrid';
  prompt_text: string;
  cad_engine: string;
  glb_path: string;
  anchor_lat: number;
  anchor_lon: number;
  azimuth_deg: number;
  footprint_m2: number;
  usable_area_m2: number;
  volume_m3: number;
  roof_catchment_m2: number;
  guest_capacity: number;
  watertight_ok: number;
  stats: {
    focus_mode: string;
    structure_kind: string;
    shared: {
      footprint_m2: number;
      usable_area_m2: number;
      volume_m3: number;
      roof_catchment_m2: number;
      rainwater_L_yr: number;
      slope_pct: number;
      setback_clearance_m: number;
      azimuth_deg: number;
    };
    production?: {
      nursery_bench_count: number;
      crop_bed_linear_m: number;
      mushroom_rack_count: number;
      livestock_head_capacity: number;
      projected_seasonal_output_kg: number;
    };
    agritourism?: {
      guest_capacity: number;
      ada_path_grade_pct: number;
      ada_compliant: boolean;
      shaded_area_m2: number;
      shaded_deck_ratio: number;
      parking_spaces_required: number;
      biosecurity_buffer_clearance_m: number;
      daily_hospitality_throughput: number;
    };
    bom: Array<{ item: string; qty: number; unit: string }>;
  };
}

export interface HitlProposal {
  design_id: string;
  status: string;
  focus_mode: 'production' | 'agritourism' | 'hybrid';
  prompt_text: string;
  anchor_lat: number;
  anchor_lon: number;
  watertight_ok: boolean;
  hitl_interrupt: {
    type: string;
    tool_name: string;
    design_id: string;
    focus_mode: string;
    message: string;
  };
  stats: StructureDesign['stats'];
}

export interface DashboardPayload {
  mode: FocusMode;
  as_of: string;
  production: {
    crop_plans: CropPlan[];
    lockouts: LockoutAlert[];
    bench_heatmap: Record<string, BenchWeekOccupancy[]>;
    flower_reconciliation: {
      fulfilled: Record<string, number>;
      shortfall_buy_in: Record<string, number>;
      surplus_pool: Record<string, number>;
    };
    fiber_lots: Array<{
      id: string;
      tlc: string;
      sku_or_taxon: string;
      stage: string;
      qty_remaining: number;
      unit: string;
      moisture_pct: number | null;
      end_use: string | null;
    }>;
    livestock_adg: Array<{ label: string; adg_kg_day: number }>;
    withdrawals: Array<{
      id: string;
      asset_id: string;
      asset_name: string;
      medicine_product: string;
      treated_at: string;
      withdrawal_days: number;
      withdrawal_end_date: string;
    }>;
    mushroom_be: Array<{
      lot_id: string;
      dry_substrate_kg: number;
      total_fresh_harvest_kg: number;
      be_pct: number;
      flushes: Array<{ label: string; fresh_kg: number; occurred_at: string }>;
    }>;
    dag: { nodes: DagNode[]; edges: DagEdge[] };
  };
  agritourism: {
    tour_slots: Array<{
      id: string;
      title: string;
      item_type: string;
      qty_total: number;
      qty_available: number;
      slot_start_at: string | null;
    }>;
    trail_profile: Array<{
      dist_m: number;
      elev_m: number;
      grade_pct: number;
      ada_ok: boolean;
    }>;
    exclusion_alerts: LockoutAlert[];
    biosecurity_zones: Array<{
      id: string;
      name: string;
      asset_type: string;
      guest_access: string;
    }>;
  };
  csa_inventory: Array<{
    id: string;
    title: string;
    item_type: string;
    focus_mode: FocusMode;
    qty_total: number;
    qty_available: number;
    unit_price_cents: number;
  }>;
  pack_list: {
    fulfillment_cycle: string;
    focus_mode: string;
    row_count: number;
    rows: Array<{
      member_id: string;
      member_name: string;
      depot: string;
      base_shares: string[];
      addons: string[];
      swaps: string[];
      tour_slots: string[];
    }>;
  };
  structures: StructureDesign[];
  pending_hitl: HitlProposal[];
  skills: Array<{ name: string; description: string; approx_tokens: number }>;
}
