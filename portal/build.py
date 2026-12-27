"""Render an offline-capable page from public demo files only."""
from pathlib import Path
import csv, json, sys, math
from collections import defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
here = Path(__file__).resolve().parent
repo = Path(sys.argv[1]) if len(sys.argv)>1 else here.parent
data = repo/'data/demo'
bi = data/'bi/2026-12-02'
def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))
def rows(name):
    with (bi/name).open(encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)
obs = read(data/'observed/2026-vs-2025/monthly_summary.json')
assert obs['data_status']=='historical' and obs['through']=='2026-11-30'
assert read(bi/'bi_manifest.json')['data_status']=='synthetic'
months = obs['rows']
assert [m['month_order'] for m in months]==list(range(1,12))
assert all(m['expected_hours']==m['direct_2025']==m['verified_2026']==m['direct_2026']+m['recovered_2026'] for m in months)
assert [sum(m[k] for m in months) for k in ('negative_2025','negative_2026','expected_hours','recovered_2026')]==[573,464,8016,24]
caps = {r['kreis_ags']:r for r in rows('installed_capacity.csv')}
districts=[]
for f in read(bi/'bavaria_kreise.geojson')['features']:
    p=f['properties']
    k=p['kreis_ags']
    c=caps[k]
    g=f['geometry']
    paths=[]
    for poly in (g['coordinates'] if g['type']=='MultiPolygon' else [g['coordinates']]):
        for ring in poly:
            pts=[]
            for x,y in ring:
                pt=round((x-8.9)*80),round((50.65-y)*122)
                if not pts or pts[-1]!=pt: pts.append(pt)
            if len(pts)>2: paths.append('M'+' '.join(f'{x},{y}' for x,y in pts)+'Z')
    districts.append([k,p['kreis_name'],p['regierungsbezirk_name'],float(c['pv_gross_mwp']),float(c['battery_usable_mwh']),''.join(paths)])
assert len(districts)==len(set(d[0] for d in districts))==96 and all(d[-1] for d in districts)
hours=defaultdict(list)
tz=ZoneInfo('Europe/Berlin')
for row in rows('day_ahead_intervals.csv'):
    if row['resolution_minutes']=='60':
        t=datetime.fromisoformat(row['start_utc']).replace(tzinfo=timezone.utc).astimezone(tz)
        hours[t.date().isoformat()].append([t.strftime('%H:%M %Z'),round(float(row['price_eur_mwh']),2)])
assert len(hours)==730 and sum(map(len,hours.values()))==17520
bundle=dict(districts=districts,months=months,hours=hours)
out=here/'site'
out.mkdir(exist_ok=True)
html=(here/'template.html').read_text(encoding='utf-8-sig')
(out/'index.html').write_text(html.replace('__PUBLIC__',json.dumps(bundle,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')),encoding='utf8')
print(len(hours),len(districts),len(months))
