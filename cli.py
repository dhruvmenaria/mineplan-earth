"""Optional terminal interface for repeatable local conversions."""
import argparse
import json
import sys
from pathlib import Path
import converter


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["accuracy"]:            # its own sub-commands and options (reference_accuracy.py)
        import reference_accuracy
        return reference_accuracy.main(argv[1:])
    parser = argparse.ArgumentParser(description="MinePlan Earth: local DXF/DWG to KML/KMZ")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("accuracy", add_help=False,
                        help="Accuracy against independent references: class-sample, class-score, coord-template, "
                             "coord-score (see 'accuracy -h')")
    demo = commands.add_parser("demo", help="Generate a synthetic drawing, not a real survey")
    demo.add_argument("--directory", default="demo")
    scan = commands.add_parser("scan", help="List drawing layers")
    scan.add_argument("input")
    scan.add_argument("--dwg-converter", default="")
    plans = commands.add_parser("plans", help="Detect side-by-side plan sheets and survey controls")
    plans.add_argument("input")
    plans.add_argument("--plan-margin", type=float, default=25)
    benchmark=commands.add_parser('benchmark-sample',help='Create local random samples with blank independent reference labels')
    benchmark.add_argument('input'); benchmark.add_argument('output')
    benchmark.add_argument('--count',type=int,default=100); benchmark.add_argument('--seed',type=int,default=17)
    score=commands.add_parser('benchmark-score',help='Evaluate independently verified sample labels; never calls AI')
    score.add_argument('sample'); score.add_argument('output')
    score.add_argument('--training-source',action='append',default=[],help='Repeat for every drawing used to tune/train the classifier')
    # ---- deterministic IBM mining-plan engine (no AI): DXF/DWG -> plate KMZs + combined KMZ + shapefiles + QA report
    ibm = commands.add_parser("ibm-export", help="IBM mining plan: every plate to KMZ + combined KMZ + shapefiles + QA report (deterministic, no AI)")
    ibm.add_argument("input")
    ibm.add_argument("output", help="New output folder")
    ibm.add_argument("--mapping", help="Optional overrides (start from mapping_draft.json of an earlier run)")
    ibm.add_argument("--rules", help="Rule library of the drafting template (default: ibm_engine/rules/default_template.json)")
    ibm.add_argument("--decisions", metavar="STORE", help="Also apply saved review decisions: 'user' = the per-user decision store the app uses for this rule library's template, or the path of a decision-store JSON file. A missing, damaged or conflicting store is refused. Without this option only the rule library is used, as before.")
    ibm.add_argument("--dwg-converter", default="")
    ibm.add_argument("--no-overlays", action="store_true", help="Skip the PNG overlays (faster)")
    ibm.add_argument("--overwrite", action="store_true", help="Accepted for compatibility; every run gets its own jobs/<id> folder")
    ibm.add_argument("--mode", choices=("auto", "batched", "single"), default="auto",
                     help="auto = batched (bounded memory) above 150 MB, single pass below; batched / single force one")
    ibm.add_argument("--batch-mb", type=float, default=None, help="Source MB per batch in batched mode (default 60)")
    ibm.add_argument("--strict-batches", action="store_true",
                     help="Batched mode: never group plates beyond --batch-mb (no combined KMZ, no year shapefiles)")
    ibm.add_argument("--no-tiles", action="store_true",
                     help="Batched mode: load each batch whole instead of reading its geometry in tiles (more memory)")
    ibm.add_argument("--tile-mb", type=float, default=None, help="Batched mode: source MB per extraction tile (default 16)")
    prb = commands.add_parser("ibm-large-probe", help="Batched mode stage by stage on a large DXF: time, memory, plates, batch plan")
    prb.add_argument("input")
    prb.add_argument("output", help="Folder for PROBE_REPORT.md and probe.json")
    prb.add_argument("--until", choices=("index", "global", "plan", "passA"), default="plan")
    prb.add_argument("--batch-mb", type=float, default=None)
    prb.add_argument("--strict-batches", action="store_true")
    prb.add_argument("--no-tiles", action="store_true")
    prb.add_argument("--tile-mb", type=float, default=None)
    prb.add_argument("--mapping", default=None)
    pre = commands.add_parser("ibm-preflight", help="Check the drawing against the drafting standard; lists DWG fixes by handle (no KMZ written)")
    pre.add_argument("input")
    pre.add_argument("--out", help="Output root: each check gets a new folder <out>/preflight/<id>/ (default: <input>_IBM_KMZ "
                                   "next to the input, as the app suggests); earlier checks are kept")
    pre.add_argument("--mapping")
    pre.add_argument("--rules")
    pre.add_argument("--decisions", metavar="STORE", help="Also apply saved review decisions: 'user' = the per-user decision store the app uses for this rule library's template, or the path of a decision-store JSON file. A missing, damaged or conflicting store is refused. Without this option only the rule library is used, as before.")
    pre.add_argument("--dwg-converter", default="")
    pre.add_argument("--mode", choices=("auto", "batched", "single"), default="auto",
                     help="auto = batched (bounded memory) above 150 MB, single pass below; the same rule as ibm-export")
    pre.add_argument("--batch-mb", type=float, default=None, help="Source MB per batch in batched mode (default 60)")
    pre.add_argument("--strict-batches", action="store_true", help="Batched mode: never group plates beyond --batch-mb")
    pre.add_argument("--no-tiles", action="store_true", help="Batched mode: load each batch whole (more memory)")
    pre.add_argument("--tile-mb", type=float, default=None, help="Batched mode: source MB per extraction tile (default 16)")
    draft = commands.add_parser("ibm-draft-mapping", help="Write what the engine detects (plates, pillars, year colours) as an editable mapping file")
    draft.add_argument("input")
    draft.add_argument("output", help="New .json file")
    draft.add_argument("--rules")
    draft.add_argument("--dwg-converter", default="")
    radd = commands.add_parser("ibm-rule-add", help="Save decided signatures (new_signatures.json with 'feature' filled) into the rule library")
    radd.add_argument("signatures")
    radd.add_argument("--by", required=True, help="Who decided (saved with the date)")
    radd.add_argument("--rules", help="Rule library to extend (default: the package default template)")
    radd.add_argument("--scope", choices=["drawing", "template"], default="drawing",
                      help="drawing (default): only this drawing (by SHA-256); template: every drawing of this drafting style")
    gold = commands.add_parser("ibm-golden", help="Compare an output KMZ with an IBM-approved KMZ (found / missing / extra / geometry error)")
    gold.add_argument("output_kmz")
    gold.add_argument("approved_kmz")
    gold.add_argument("--tolerance-m", type=float, default=0.5)
    det = commands.add_parser("ibm-determinism", help="Run twice and prove the outputs are byte-identical")
    det.add_argument("input")
    det.add_argument("--rules")
    det.add_argument("--mapping")
    scope = argparse.ArgumentParser(add_help=False)
    scope.add_argument("input")
    scope.add_argument("--source-crs", required=True)
    scope.add_argument("--confirm-crs", action="store_true", help="Confirm survey CRS and units")
    scope.add_argument('--allow-unverified-alignment', action='store_true',
                       help='Continue with a scale/rotation warning; record the alignment as unverified')
    scope.add_argument("--layer", action="append", help="Repeat for each selected layer")
    scope.add_argument("--altitude", choices=["clampToGround", "absolute", "relativeToGround"], default="clampToGround")
    scope.add_argument("--confirm-heights", action="store_true")
    scope.add_argument("--fill", action="store_true")
    scope.add_argument("--no-labels", action="store_true")
    scope.add_argument("--scale", type=float, default=1)
    scope.add_argument("--rotation", type=float, default=0)
    scope.add_argument("--offset-x", type=float, default=0)
    scope.add_argument("--offset-y", type=float, default=0)
    scope.add_argument("--curve-tolerance", type=float, default=0.1)
    scope.add_argument("--plan", action="append", help="Detected plan id, e.g. plan-03; repeat as needed")
    scope.add_argument("--plan-margin", type=float, default=25)
    export = commands.add_parser("convert", parents=[scope], help="Export selected drawing layers")
    export.add_argument("output")
    export.add_argument("--dwg-converter", default="")
    export.add_argument("--overwrite", action="store_true")
    verify = commands.add_parser("verify", parents=[scope], help="Check an existing KML/KMZ against a DXF")
    verify.add_argument("overlay", help="Existing .kml or .kmz to verify")
    verify.add_argument("--tolerance-m", type=float, default=0.5, help="Horizontal comparison tolerance in metres")
    verify.add_argument("--submission-group", choices=converter.GOVERNMENT_FILENAMES,
                        help="Compare one government package member using its export rules")
    verify.add_argument("--report", help="Save all findings to a new .json file")
    args = parser.parse_args(argv)
    try:
        if args.command.startswith("ibm-"):
            return ibm_command(args, parser)
        if args.command == "demo":
            print(converter.create_demo(args.directory).resolve())
        elif args.command == "scan":
            result = converter.scan(converter.Options(args.input, dwg_converter=args.dwg_converter))
            print(json.dumps(result, indent=2, default=str))
        elif args.command == "plans":
            result = converter.analyze_plan_sheets(
                converter.Options(args.input, plan_margin=args.plan_margin))
            print(json.dumps(result, indent=2, default=str))
        elif args.command in {'benchmark-sample','benchmark-score'}:
            from dataclasses import replace
            import classification_benchmark as benchmark
            reference = json.loads(Path(args.sample).read_text(encoding='utf-8')) if args.command=='benchmark-score' else None
            source = reference['source_path'] if reference else args.input
            options=converter.Options(source)
            detection=converter.analyze_plan_sheets(options)
            if detection.get('available'):
                options=replace(options,plan_ids=tuple(p['id'] for p in detection['plans']),frozen_plan_detection_json=json.dumps(detection))
            review=converter.prepare_semantic_review(options)
            if args.command=='benchmark-sample':
                result=benchmark.create_sample(source,review,args.output,count=args.count,seed=args.seed)
                print(f"Prepared {len(result['samples'])} local reference cases. Labels are blank; no accuracy is claimed.")
            else:
                if Path(args.output).exists():
                    raise ValueError('Choose a new report filename.')
                result=benchmark.evaluate(source,reference,review,training_sources=args.training_source)
                converter._atomic_bytes(args.output,json.dumps(result,indent=2).encode())
                print(json.dumps(result,indent=2))
        else:
            if args.command == "convert" and Path(args.output).exists() and not args.overwrite:
                parser.error("Output exists. Choose another path or pass --overwrite.")
            options = converter.Options(args.input, source_crs=args.source_crs,
                layers=None if args.layer is None else tuple(args.layer),
                altitude_mode=args.altitude, location_confirmed=args.confirm_crs,
                heights_confirmed=args.confirm_heights, filled_polygons=args.fill,
                include_labels=not args.no_labels, coordinate_scale=args.scale,
                rotation_degrees=args.rotation, offset_x=args.offset_x, offset_y=args.offset_y,
                curve_tolerance=args.curve_tolerance, dwg_converter=getattr(args, "dwg_converter", ""),
                plan_ids=None if args.plan is None else tuple(args.plan),
                plan_margin=args.plan_margin, allow_unverified_alignment=args.allow_unverified_alignment)
            if args.command == "verify":
                from verifier import format_report, save_report, verify_export
                if args.report and (Path(args.report).suffix.lower() != ".json" or Path(args.report).exists()):
                    parser.error("Choose a new .json filename for the verification report.")
                result = verify_export(options, args.overlay, tolerance_m=args.tolerance_m,
                                       submission_group=args.submission_group)
                print(format_report(result))
                if args.report:
                    save_report(result, args.report)
                return 0 if result["status"] == "match" else 2
            result = converter.convert(options, args.output, log=print)
            print(json.dumps({"output": result["output"], "report": result["report_path"],
                              "summary": result["report"]["mineplan_earth"]}, indent=2))
    except Exception as exc:
        parser.exit(1, f"{args.command.capitalize()} failed: {exc}\n")


def ibm_params(args, **extra):
    """Engine parameters from the ibm-export / ibm-large-probe options (unset options keep the defaults)."""
    import dataclasses
    from ibm_engine.params import DEFAULT
    kw = dict(batched_combined=not args.strict_batches, tile_extraction=not getattr(args, "no_tiles", False), **extra)
    if getattr(args, "batch_mb", None):
        kw["batch_mb"] = args.batch_mb
    if getattr(args, "tile_mb", None):
        kw["tile_mb"] = args.tile_mb
    return dataclasses.replace(DEFAULT, **kw)


def ibm_rules(args, out, prm, overlays=True):
    """(rules for the engine, rules report, request record or None). Without --decisions the rule library is passed
    on exactly as before. With it, the rules are built by the same code as the app (ibm_review.effective_rules: the
    library, then the store's decisions in the order saved) and the request is recorded in job.json / PREFLIGHT.json."""
    from ibm_engine.pipeline import RULES_DIR
    library = str(Path(args.rules) if args.rules else RULES_DIR / "default_template.json")
    if not getattr(args, "decisions", None):
        return args.rules, {"library": library, "decision_store": None,
                            "note": "saved review decisions are not used (no --decisions)"}, None
    import ibm_review
    store = None if args.decisions == "user" else str(Path(args.decisions).resolve())
    rules, src = ibm_review.effective_rules(library, store=store, require_store=True)
    req = ibm_review.RunRequest(source=str(args.input), out_root=str(out), rules_base=library,
                                mapping=getattr(args, "mapping", None), params=prm.as_dict(), overlays=overlays,
                                dwg_converter=args.dwg_converter, decisions_store=store)
    msha = ibm_review.file_sha256(args.mapping) if getattr(args, "mapping", None) else None
    report = {"library": library, "library_sha256": src.base_sha256, "library_decisions": src.base_decisions,
              "decision_store": src.store_path, "store_revision": src.store_revision,
              "store_decisions_applied": src.user_decisions_applied, "decisions_total": src.decisions,
              "not_applicable": len(src.not_applicable), "rules_sha256": src.effective_sha256}
    return rules, report, req.record(src, msha)


def ibm_command(args, parser):
    import sys
    import tempfile
    for stream in (sys.stdout, sys.stderr):        # Windows pipes default to cp1252: never crash on ✓ 🔴 –
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    from ibm_engine import golden, pipeline, rulebook
    from ibm_engine.dwg_input import as_dxf
    if args.command == "ibm-export":
        out = Path(args.output)                    # results go to <out>/jobs/<job id>/; nothing existing is replaced
        try:
            prm = ibm_params(args, batched_mode=args.mode)
            rules, rules_report, request = ibm_rules(args, out, prm, overlays=not args.no_overlays)
            with as_dxf(args.input, args.dwg_converter) as dxf:
                R = pipeline.run(dxf, out, mapping=pipeline.load_mapping(args.mapping), rules=rules, overlays=not args.no_overlays,
                                 params=prm, request=request)
        except Exception as exc:
            job = Path(getattr(exc, "job_dir", "") or out)
            notes = [p for p in ("RUN_FAILED.md", "GEOREFERENCE_HELP.md", "mapping_to_fill.json") if (job / p).exists()]
            raise RuntimeError(f"{exc}\nNothing was published (CURRENT.json unchanged). Read: "
                               + ", ".join(str((job / p).resolve()) for p in notes)) from exc
        res = Path(R["out"])
        published = R.get("published", True)
        print(json.dumps({"verdict": R["verdict"], "published": published, "job_status": R.get("job_status", "succeeded"),
                          "statuses": R.get("statuses"), "job": R["job_id"], "output": str(res.resolve()),
                          "report": str((res / "QA_REPORT.md").resolve()),
                          "current": str((out / pipeline.CURRENT).resolve()) if published else None,
                          "not_published_because": R.get("tool_failures") or None,
                          "plates": len(R["kmz"]), "combined": bool(R.get("combined")), "mode": R.get("mode", "single-pass"),
                          "seconds": R["seconds"], "rules": rules_report}, indent=2))
        if not published:
            return 4                                # incomplete: an output could not be generated; CURRENT.json unchanged
        return {"GREEN": 0, "YELLOW": 0, "RED": 3}[R["verdict"]]
    if args.command == "ibm-large-probe":
        import dataclasses
        from ibm_engine import large
        from ibm_engine.params import DEFAULT
        prm = ibm_params(args)
        t0 = [__import__("time").monotonic()]

        def lg(m):
            print(f'{__import__("time").monotonic() - t0[0]:8.1f}s  {m}', flush=True)
        rep = large.probe(args.input, args.output, until=args.until, params=prm, mapping=args.mapping, log=lg)
        print(json.dumps({k: rep.get(k) for k in ("status", "error", "seconds", "process_peak_mb")} | {"report": str(Path(args.output) / "PROBE_REPORT.md")}, indent=2))
        return 0 if rep["status"] == "completed" else 4
    if args.command == "ibm-preflight":
        src = Path(args.input)
        out = Path(args.out) if args.out else src.with_name(src.stem + "_IBM_KMZ")
        try:
            prm = ibm_params(args, batched_mode=args.mode)
            rules, rules_report, request = ibm_rules(args, out, prm)
            with as_dxf(args.input, args.dwg_converter) as dxf:
                res = pipeline.preflight(dxf, out, mapping=pipeline.load_mapping(args.mapping), rules=rules,
                                         params=prm, source=args.input, request=request)
        except Exception as exc:
            where = getattr(exc, "preflight_dir", None)
            raise RuntimeError(f"{exc}" + (f"\nRecord: {Path(where, 'PREFLIGHT.json').resolve()}" if where else "")) from exc
        issues = res["issues"]
        red = sum(1 for i in issues if i["flag"] == "🔴")
        print(f'Mode: {res["mode"]}' + (f' ({len(res["batches"])} batches)' if res.get("batches") else "")
              + f'; {res["seconds"]} s; process peak memory '
              + (f'{res["peak_rss_mb"]:.0f} MB' if res.get("peak_rss_mb") is not None else "not measured"))
        if rules_report.get("decision_store"):
            print(f'Rules: {rules_report["library"]} ({rules_report["library_decisions"]} decision(s) in the library) + '
                  f'{rules_report["store_decisions_applied"]} from the decision store {rules_report["decision_store"]} '
                  f'(revision {rules_report["store_revision"]})')
        else:
            print(f'Rules: {rules_report["library"]}; saved review decisions are not used (no --decisions)')
        print("Plates (kind, map margin around the lease, map region):")
        for r in res["plates"]:
            print("  " + pipeline.plate_scope_line(r))
        for line in pipeline.preflight_scope_lines(red):
            print(line)
        print(f"{len(issues)} item(s) to fix ({red} 🔴). List: {Path(res['path']).resolve()}")
        return 3 if red else 0
    if args.command == "ibm-draft-mapping":
        if Path(args.output).exists():
            parser.error("Choose a new .json filename.")
        with as_dxf(args.input, args.dwg_converter) as dxf:
            D, _ = pipeline.analyse(dxf, None, args.rules)
        pipeline.write_mapping_draft(D, args.output)
        print(Path(args.output).resolve())
        return 0
    if args.command == "ibm-rule-add":
        rules = args.rules or str(pipeline.RULES_DIR / "default_template.json")
        added, skipped = rulebook.add_from_file(rules, args.signatures, args.by, scope=args.scope)
        print(f"{added} rule(s) added to {rules}; {skipped} signature(s) still undecided.")
        return 0
    if args.command == "ibm-golden":
        res = golden.compare(args.output_kmz, args.approved_kmz, args.tolerance_m)
        print(golden.format_report(res))
        return 0 if res["missing"] == 0 and res["geometry_error"] == 0 else 2
    if args.command == "ibm-determinism":
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            res = pipeline.determinism_check(args.input, a, b, mapping=pipeline.load_mapping(args.mapping), rules=args.rules, log=lambda s: None)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 2
    parser.error("unknown command")


if __name__ == "__main__":
    raise SystemExit(main())
