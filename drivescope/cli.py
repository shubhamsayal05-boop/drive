"""DriveScope CLI:  python -m drivescope.cli analyze FILE [-o report.html] [--json out.json] [--channels map.json] [--cdl vehicle.cdl]"""
import argparse, json, sys
from .engine import analyze
from .report import write_report
from . import cdl_loader


def main(argv=None):
    p = argparse.ArgumentParser(prog="drivescope", description="Diagnose drivability events from an MDF/.dat recording.")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="analyze a recording")
    a.add_argument("file", help="path to .dat / .mf4 recording")
    a.add_argument("-o", "--out", default=None, help="output HTML report path (default <file>.report.html)")
    a.add_argument("--json", default=None, help="also write the raw result JSON here")
    a.add_argument("--channels", default=None, help="custom channel-map JSON")
    a.add_argument("--cdl", default=None, help="vehicle Channel Definition List (.cdl/.json/.csv) — auto-assigns signals")
    a.add_argument("--max-events", type=int, default=12)
    args = p.parse_args(argv)

    if args.cmd == "analyze":
        channel_config = args.channels
        if args.cdl:
            data = open(args.cdl, "rb").read()
            channels_json, meta = cdl_loader.load_from_bytes(data, filename=args.cdl)
            dest = cdl_loader.save_active(channels_json, raw=data, meta=meta)
            print(f"[drivescope] CDL loaded: {meta['n_assigned']} signal(s) → {dest}", file=sys.stderr)
            if not channel_config:
                channel_config = str(dest)
        print(f"[drivescope] parsing {args.file} …", file=sys.stderr)
        res = analyze(args.file, channel_config=channel_config, max_events=args.max_events)
        print(f"[drivescope] {res['n_events']} event(s); "
              f"{len(res['channels_resolved'])} channels resolved, "
              f"{len(res['channels_unresolved'])} unresolved.", file=sys.stderr)
        out = args.out or (args.file + ".report.html")
        write_report(res, out)
        print(f"[drivescope] report -> {out}", file=sys.stderr)
        if args.json:
            json.dump(res, open(args.json, "w"))
            print(f"[drivescope] json   -> {args.json}", file=sys.stderr)
        # concise stdout summary
        for e in res["events"]:
            m = e["metrics"]
            print(f"  {e['label']:34} [{e['verdict'].upper():4}] "
                  f"resp={m.get('tot_ms')}ms exec={m.get('exec_ms')}ms "
                  f"+g={m.get('posg')} fs={m.get('fs')}Hz")


if __name__ == "__main__":
    main()
