"""Offline regression checks against an isolated year-close rehearsal."""
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
from unittest import TestCase
import regional_refresh as r
from regional_refresh import Path, date, SimpleNamespace, tempfile
import run_year_close_2026 as runner
from observed_smard import observations, monthly_rows


def fixture(root, kind, n):
    path = root / kind
    path.mkdir(parents=True)
    geo = kind == "geo"
    files = (["bavaria_geo.duckdb", "bavaria_kreise.geojson", "kreis_capacity.csv",
              "kreis_additions_2022_2026.csv"] if geo else
             ["redispatch.duckdb", "monthly_coverage.csv", "smard_official_monthly.csv"])
    for name in files:
        (path/name).write_bytes(b"")
    if not geo:
        with (path/files[1]).open("w") as monthly:
            print("publication_month,source_status,calendar_window,requested_to",file=monthly)
            for i in range(36):
                print(f"{2024+i//12}-{1+i%12:02d},source_csv,whole_month,",file=monthly)
        with (path/files[-1]).open("w") as f:
            print("region,breakdown,direction,category,publication_month,published_gwh",file=f)
            for i in range(36):
                print(f"DE-BY,technology,decrease,solar_pv,{2024+i//12}-{1+i%12:02d},{n if i==0 else i}",file=f)
    r.write(path/("manifest.json" if geo else "release_manifest.json"), {
        "mastr_as_of" if geo else "release_as_of":"2026-12-31",
        "files":{name:{"sha256":r.rd.checksum(path/name)} for name in files}})
    return path


def check(root):
    t = TestCase()
    release = "2027-01-04"
    # check_year_close_schedule already checks open, initial and repeat runs.
    state = r.read(root/"automation_status.json")
    t.assertEqual(state["data_status"],"synthetic")
    t.assertTrue(state["complete"])
    t.assertFalse(state["changed"])
    t.assertEqual(state["observed_smard"]["months"],12)
    t.assertEqual(state["power_bi"]["release"],release)
    h,_ = observations(root/release/"bi"/release/"day_ahead_intervals.csv",12)
    t.assertEqual(sum(m["expected_hours"] for m in monthly_rows(h,12)),8760)
    h[2026,12].popitem()
    with t.assertRaisesRegex(ValueError,"2026-12"):
        monthly_rows(h,12)
    print("PASS completed rehearsal, 8760 h/year, incomplete December rejected")
    today = date(2027,1,4)
    links = " ".join(f"https://download.marktstammdatenregister.de/Gesamtdatenexport_{d}_26.2.zip"
                     for d in ("20261221","20270103","20270101"))
    t.assertEqual(r.archive(links,today)[0],date(2027,1,1))
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        f = base/"sample.csv"
        for variant in ("old","current","mixed"):
            rows = []
            for key in r.rd.CHARTS:
                if variant=="current" or (variant=="mixed" and key.endswith("1x")):
                    key = key.removesuffix("x")
                rows.append(key+";2026-01-01;1")
            f.write_text("\n".join(rows))
            if variant=="mixed":
                with t.assertRaisesRegex(ValueError,"pair"):
                    r.rd.smard_rows(f,today)
            else:
                t.assertTrue(r.rd.smard_rows(f,today))
        print("PASS archive vintage, both SMARD schemas, mixed pair rejected")
        old = {k:fixture(base/"old",k,1) for k in r.OLD}
        args = SimpleNamespace(geo_dir=None, redispatch_dir=None, as_of=today, release=release,
                               synthetic=False, output_root=base/"isolated")
        with patch.dict(r.OLD,old), patch.object(r,"geodata",lambda work,d:fixture(work,"geo",2)), \
             patch.object(r,"redispatch",lambda work,d:fixture(work,"redispatch",2)):
            report = runner.update_regions(args,base,today,{})
            t.assertEqual(report["status"],"ready",report)
            t.assertEqual(report["sources"]["redispatch"]["changes"],1)
            t.assertTrue(args.geo_dir.exists())
            fixture(base/"partial","redispatch",3)
            partial = base/"partial"/"redispatch"
            f = partial/"smard_official_monthly.csv"
            f.write_text(f.read_text().replace("2026-12,35","2026-12,"))
            m = r.read(partial/"release_manifest.json")
            m["files"][f.name]["sha256"] = r.rd.checksum(f)
            r.write(partial/"release_manifest.json",m)
            sub = r.refresh(base/"partial",today,explicit={"geo":args.geo_dir})
            t.assertEqual(sub["status"],"partial")
            t.assertEqual(sub["sources"]["redispatch"]["missing_months"],["2026-12"])
            (args.geo_dir/"kreis_capacity.csv").write_bytes(b"changed")
            t.assertEqual(r.refresh(args.geo_dir.parent,today)["status"],"retry_needed")
            args.geo_dir = args.redispatch_dir = None
            with patch.object(r,"redispatch",side_effect=OSError("offline")), \
                 patch.object(runner,"checked",return_value={"status":"ready"}) as mock, \
                 patch.object(runner,"observed_smard_snapshot",return_value={"status":"blocked"}),redirect_stdout(StringIO()):
                runner.reconcile(args)
                mock.assert_called_once()
            state = r.read(args.output_root/"automation_status.json")
            t.assertEqual(state["annual_release"]["status"],"retry_needed")
            t.assertFalse(state["reporting_ready"])
            args.output_root = base/"archive"
            args.auto_id = True
            args.release = "2027-01-02"
            (args.output_root/args.release).mkdir(parents=True)
            r.write(args.output_root/"automation_status.json",{
                "data_status":"historical","regional_data":{"pending":["SMARD-PV 2026-09"]}})
            with patch.object(runner,"verify_release",return_value={"redispatch_summaries_through":"2026-12"}), \
                 patch.object(runner,"checked",return_value={"status":"retry_needed"}), \
                 patch.object(runner,"observed_smard_snapshot",return_value={"status":"blocked"}),redirect_stdout(StringIO()):
                runner.reconcile(args)
            t.assertEqual(args.release,release)
            t.assertTrue((args.output_root/"2027-01-02").exists())
            print("PASS filled interim month selects new release and keeps original")
        print("PASS regional handoff, revision, blank December, damaged inventory, isolated baseline during outage")


if __name__ == "__main__":
    import sys
    check(Path(sys.argv[1]))
