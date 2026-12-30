# AgriOS OT Telemetry Store-and-Forward Edge Gateway

Zero-dependency Python 3 bridge (`gateway.py`) that collects environmental sensor streams (Mycodo, InfluxDB HTTP JSON, or Mosquitto MQTT JSON lines), buffers them in a durable local SQLite WAL queue during LAN/hub outages, aggregates raw samples into `ClimateRollup` windows, and flushes idempotently to the AgriOS Hub (`POST /api/telemetry/rollup`).

## Architecture

```
Mycodo / InfluxDB / MQTT JSONL
        │
        ▼
  gateway.py (local SQLite WAL queue: raw_samples -> pending_rollups)
        │  [survives hub outages + exponential backoff]
        ▼  POST /api/telemetry/rollup (X-Idempotency-Key: rollup-<room>-<window>)
  AgriOS Blood Hub (blood-server)
```

## Quick Start

```bash
# 1. Verify store-and-forward queue + outage recovery locally
python3 edge/ot-gateway/gateway.py --self-test

# 2. Pipe Mosquitto MQTT JSON-lines into buffer, aggregate, and flush
mosquitto_sub -h 127.0.0.1 -t 'farm/fruiting/#' -C 60 | \
  python3 edge/ot-gateway/gateway.py \
    --db /var/lib/agrios/ot_queue.sqlite \
    --ingest-jsonl - --aggregate --flush \
    --hub-url http://192.168.1.50:8080

# 3. Continuous daemon polling a Mycodo/InfluxDB JSON endpoint every 30s
AGRI_HUB_TOKEN="paired-bearer-token" python3 edge/ot-gateway/gateway.py \
  --db /var/lib/agrios/ot_queue.sqlite \
  --poll-url http://127.0.0.1:8086/sensors/fruiting-room-1 \
  --room-id fruiting-room-1 --lot-id blk-1 \
  --hub-url http://192.168.1.50:8080 \
  --window-sec 900 --interval-sec 30 --daemon
```

## Wire Payload (`ClimateRollup`)

Matches `agri_core.ClimateRollup` in `blood-core/telemetry.blood`:

```json
{
  "id": "rollup-fruiting-room-1-blk-1-2026-06-01T12:00:00Z",
  "room_id": "fruiting-room-1",
  "lot_id": "blk-1",
  "window_start": "2026-06-01T12:00:00Z",
  "window_end": "2026-06-01T12:15:00Z",
  "sample_count": 1000,
  "temp_min": 14.0,
  "temp_avg": 18.998,
  "temp_max": 25.0,
  "rh_min": 70.0,
  "rh_avg": 87.946,
  "rh_max": 88.0,
  "co2_max": 1600.0,
  "breach_count": 10,
  "breach_summary": "temp_low:4; temp_high:3; rh_low:3; co2_high:3"
}
```
