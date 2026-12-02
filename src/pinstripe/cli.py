"""Command-line entry point: ``pinstripe <command> [options]``.

Commands
    extract     Download schedules + game feeds from the MLB Stats API into the landing zone
    retrosheet  Download Retrosheet game logs into the landing zone
    simulate    Write synthetic (MLB-schema) landing files for offline runs
    load        Load the landing zone into the DuckDB raw schema
    transform   Run dbt (--stage pre | post | all)
    train       Train and evaluate win-probability models, select a champion
    score       Score every plate appearance with the champion model (--new-only: just unscored ones)
    export-serving  Write a slim DuckDB with only what the dashboard reads
    run         Everything above, in order (use --synthetic for an offline demo)
"""

from __future__ import annotations

import argparse
import sys

from pinstripe.config import load_settings


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pinstripe", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", default=None, help="Path to pipeline YAML (default: config/pipeline.yaml or $PINSTRIPE_CONFIG)")
    sub = p.add_subparsers(dest="command", required=True)

    ex = sub.add_parser("extract", help="MLB Stats API -> landing zone")
    ex.add_argument("--seasons", type=int, nargs="*", default=None)
    ex.add_argument("--refresh", action="store_true", help="Re-download feeds that already exist")

    rs = sub.add_parser("retrosheet", help="Retrosheet game logs -> landing zone")
    rs.add_argument("--years", type=int, nargs="*", default=None)

    sim = sub.add_parser("simulate", help="Write synthetic landing files")
    sim.add_argument("--seasons", type=int, nargs="*", default=None)
    sim.add_argument("--games-per-team", type=int, default=None)
    sim.add_argument("--seed", type=int, default=None)

    sub.add_parser("load", help="Landing zone -> DuckDB raw schema")

    tr = sub.add_parser("transform", help="Run dbt")
    tr.add_argument("--stage", choices=["pre", "post", "all"], default="all")
    tr.add_argument("--full-refresh", action="store_true")

    sub.add_parser("train", help="Train/evaluate models and select a champion")
    sc = sub.add_parser("score", help="Score plate appearances")
    sc.add_argument("--mode", choices=["oof", "champion"], default=None)
    sc.add_argument("--new-only", action="store_true",
                    help="Score only plate appearances without a score yet (champion model, append)")

    srv = sub.add_parser("export-serving", help="Write a slim read-only DuckDB for the deployed dashboard")
    srv.add_argument("--out", default=None, help="Output path (default: <warehouse dir>/pinstripe_serving.duckdb)")

    run = sub.add_parser("run", help="Run the whole pipeline")
    run.add_argument("--synthetic", action="store_true", help="Use simulated data (no network)")
    run.add_argument("--skip-extract", action="store_true", help="Reuse what is already in the landing zone")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = load_settings(args.config)

    if args.command == "extract":
        from pinstripe.ingest.extract import build_client, extract_feeds, extract_schedules

        client = build_client(settings)
        games = extract_schedules(settings, client, seasons=args.seasons)
        summary = extract_feeds(settings, client, games, refresh=args.refresh)
        return 1 if summary.failed else 0

    if args.command == "retrosheet":
        from pinstripe.ingest.retrosheet import download_game_logs

        cfg = settings.section("retrosheet")
        for year in args.years or cfg.get("years", []):
            download_game_logs(year, settings.landing_dir, cfg["base_url"])
        return 0

    if args.command == "simulate":
        from pinstripe.synthetic.simulator import simulate

        syn = settings.section("synthetic")
        simulate(
            settings.landing_dir,
            seasons=args.seasons or list(syn.get("seasons", settings.ingest["seasons"])),
            games_per_team=args.games_per_team or int(syn.get("games_per_team", 40)),
            seed=args.seed if args.seed is not None else int(syn.get("seed", 7)),
            write_retrosheet=bool(syn.get("write_retrosheet", True)),
        )
        return 0

    from pinstripe import pipeline

    if args.command == "load":
        pipeline.load(settings)
    elif args.command == "transform":
        pipeline.transform(settings, args.stage, full_refresh=args.full_refresh)
    elif args.command == "train":
        from pinstripe.modeling.train import train

        train(settings)
    elif args.command == "score":
        from pinstripe.modeling.score import score

        score(settings, mode=args.mode, new_only=args.new_only)
    elif args.command == "export-serving":
        from pinstripe.serving import export_serving

        export_serving(settings, out=args.out)
    elif args.command == "run":
        pipeline.run_all(settings, synthetic=args.synthetic, skip_extract=args.skip_extract)
    return 0


if __name__ == "__main__":
    sys.exit(main())
