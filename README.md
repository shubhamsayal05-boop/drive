# DriveScope

Automatic drivability diagnosis from INCA `.dat` / ASAM-MDF recordings.

Upload a recording → DriveScope auto-detects shift events (tip-in/kick-down
downshifts and power-on upshifts), computes the objective drivability metrics,
scores the issues, and proposes prioritised calibration actions — with an
interactive multi-channel scope you can scrub.

> Built for calibration / drivability / benchmark engineers. Diagnosis is
> read-only on measured data; no model is simulated.

---

## What it does

- **Auto channel mapping** — canonical signals (ax, engine/turbine speed, pedal,
  actual & target gear, torque, vehicle speed …) are resolved from the file by
  configurable regex patterns. Works across OEMs/programs by editing one JSON.
- **Event detection (operation modes)** — automatically finds and classifies:
  drive-away (launch), drive-away with **ESS** (engine stop-start restart),
  **acceleration constant load**, acceleration load increase, kick-down / tip-in
  downshift, power-on upshift, and tip-out / overrun. Uses recorded standstill /
  stop-start flags when present, derives from speed/pedal/gear otherwise.
- **Metrics (measured)** — response delay, **decision vs. execution latency
  split**, ax engagement gradient (filtered & raw), driveline shuffle frequency
  (FFT), engagement shock, engine flare.
- **Diagnosis + actions** — transparent, editable threshold rules turn metrics
  into severity-rated issues and prioritised calibration suggestions, with the
  measured numbers injected into each explanation.
- **Dashboard** — KPI cards, animated vehicle, stacked real-unit scope with
  phase bands + the gear-target-vs-actual gap that *is* the hesitation,
  scorecard, and actions. Drag the scope to scrub; the cursor reads all channels.

## Architecture

```
drivescope/
  channel_map.py   configurable canonical-signal resolver
  cdl_parser.py    vehicle .cdl file parser + auto signal assignment
  loader.py        MDF load + resample (handles text/enum channels)
  events.py        event detection & classification
  metrics.py       drivability metrics
  diagnostics.py   threshold rules -> issues + actions  (tune here)
  engine.py        orchestrator: file -> JSON result
  report.py        standalone offline HTML report (CLI)
  cli.py           command-line interface
  api.py           FastAPI: upload UI + /api/analyze
  config/channels.json   channel-name patterns (edit per program)
frontend/
  index.html  styles.css  app.js   (single renderer; used by web app + report)
```

## Install & run

```bash
pip install -r requirements.txt

# Web app  ->  open http://localhost:8000
./run.sh
#   or:  uvicorn drivescope.api:app --port 8000

# Two modes in the web UI:
#   Single file — quick analysis of one recording
#   Benchmark   — multiple vehicles, many recordings, background batch processing

# CLI (standalone offline report)
python -m drivescope.cli analyze path/to/recording.dat -o report.html
#   options: --json out.json   --channels my_channels.json   --cdl vehicle.cdl   --max-events N
```

## Adapting to a different program / OEM

Channel names differ between recordings. Two options:

### Option A — Upload a vehicle `.cdl` file (recommended)

Each vehicle program can ship a **CDL (Channel Definition List)** that maps
DriveScope's canonical signals to the INCA channel names for that vehicle.
Upload the `.cdl` alongside your `.dat` recording in the web UI, or pass it on
the CLI:

```bash
python -m drivescope.cli analyze recording.dat --cdl MY27.cdl -o report.html
```

Supported CDL formats (auto-detected):

| Format | Example |
|--------|---------|
| Key=value | `ax_filt = Accel_Filt_X` |
| Arrow | `pedal -> GasPedalPosition_W` |
| CSV | `signal,channel,unit` header row |
| JSON | `{"mappings": {"pedal": "GasPedalPosition_W"}}` |
| Channel list | one INCA name per line — fuzzy auto-assigned |

See `drivescope/config/examples/MY27_example.cdl` for a template.

### Option B — Custom channel-map JSON

If something shows as *unresolved*, copy `drivescope/config/channels.json`, add
the file's actual channel name (or a regex) to the relevant signal's `patterns`,
and pass `--channels my.json` (CLI). `ax_*` channels flagged `unit_g` are
auto-converted g → m/s².

## Multi-vehicle benchmarking

Use the **Benchmark** tab in the web UI to compare drivability across multiple
vehicles and many recordings (200 MB+ `.dat` / `.mf4` files are streamed to disk
and processed in the background).

After processing, open **Pedal Benchmark Charts** for Cadet-style comparison curves
(CAN Pedal % vs metric) across all vehicles in the session.

### PedalBenchmark metrics (53 built-in, extensible)

| Category | Metrics |
|----------|---------|
| Time to Distance | 5, 20, 40, 110, 220, 440 yards |
| Average Acceleration | 0–10, 10–25, 25–40, 40–55, 55–70 MPH speed bins |
| Acceleration in Gear | 1st through 10th gear |
| Feel Metrics | Peak accel, peak RPM, time to 90% peak, initial rate, time to 0.1g, 2.0s/0.8s ratio |
| Brake / Pedal | Tip-in to 1mph, brake-to-tip-in timing, instantaneous accel at tip-in, … |
| ESS Metrics | Stumble, peak accel, brake/pedal response times |
| Acceleration Response | Dip area, G-dip, stabilization point value/index |
| Turbo | NA gradient (Slope-1), boost gradient (Slope-2), boost delay, recovery delay, pos/neg accel % |

Metric definitions live in `drivescope/pedal_benchmark/catalog.json` — add new
entries to extend without code changes (compute types in `compute.py`).

**Workflow:**
1. Create a benchmark session (e.g. "Q4 2026 drivability study")
2. Add vehicles — link each to a saved vehicle profile (with CDL) or add ad-hoc
3. Upload multiple recordings per vehicle
4. Click **Run benchmark** — files are processed sequentially in the background
5. View aggregate results and drill into individual recordings

**Vehicle registry** (`~/.drivescope/vehicles/`): save reusable vehicle profiles
with config + CDL via `POST /api/vehicles` and `POST /api/vehicles/{id}/cdl`.

**Benchmark storage** (`~/.drivescope/benchmarks/`): sessions persist across
restarts. Per-file summaries are stored for fast comparison tables; full analysis
JSON is saved for drill-down.

Custom cross-vehicle benchmark metrics can be added to the aggregate block — the
`metrics` field in the aggregate result is reserved for future KPI definitions.

## Tuning the diagnosis

Severity thresholds and the suggestion text live in `diagnostics.py` (`TH`
dict + rules). They are intentionally explicit so a calibrator can align them to
program targets.

## Honest limitations (read before trusting a number)

- **Metrics are first-order** estimators, not a re-implementation of AVL-DRIVE's
  internal criteria. AVL's gradient/disturbance figures use proprietary
  band-limited channels and detection windows, so absolute values differ
  (DriveScope reports both filtered and raw ax gradients for this reason).
- **Shuffle frequency** depends on the analysis window; confirm against a longer
  ring-down where possible.
- **Engagement time** uses the actual-gear signal; on some programs that flag
  lags true torque handover — cross-check with clutch/slip channels.
- Upshift shock/`tdec` for steady upshifts are coarse and shown for orientation.

Treat the output as a fast triage + visualisation layer that points the
calibrator at the right channels and the right calibration levers — not as a
certified scoring tool.
