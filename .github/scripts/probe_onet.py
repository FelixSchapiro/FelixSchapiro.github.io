# Temporary probe: checks that O*NET database files can be downloaded from GitHub Actions and records their layout.
import csv, io, os, re, urllib.request
out = []
def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "felixschapiro-site-data-refresh"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read().decode("utf-8-sig", "replace")
page = get("https://www.onetcenter.org/database.html")
vers = sorted(set(re.findall(r"db_(\d+)_(\d+)_csv", page)), key=lambda v: (int(v[0]), int(v[1])))
out.append(f"versions on page: {vers}")
v = "_".join(vers[-1])
names = ["occupation_data", "interests", "career_interest_types", "specific_interest_areas", "work_activities", "work_context", "work_context_categories", "job_zones", "job_zone_reference", "education", "education_categories", "task_statements", "task_ratings", "work_styles", "scales_reference"]
for n in names:
    url = f"https://www.onetcenter.org/dl_files/database/db_{v}_csv/{n}.csv"
    try:
        text = get(url)
    except Exception as e:
        out.append(f"== {n}: FAILED {e}"); continue
    lines = text.splitlines()
    out.append(f"== {n}: {len(lines)} lines")
    out.append(lines[0])
    hits = [l for l in lines[1:] if l.startswith("29-1141.00") or l.startswith('"29-1141.00')]
    sample = hits[:60] if hits else lines[1:25]
    out += sample
for u in ["https://raw.githubusercontent.com/FelixSchapiro/va-health-workforce-dashboards/main/src/data/oews.csv"]:
    try: out.append(f"== raw ok {len(get(u))} bytes")
    except Exception as e: out.append(f"== raw FAILED {e}")
os.makedirs(".github/probe", exist_ok=True)
open(".github/probe/onet.txt", "w").write("\n".join(out))
