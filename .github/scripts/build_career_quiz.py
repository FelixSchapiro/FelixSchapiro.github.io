"""Builds career-quiz/careers.json for the "Which health care career is right for me?" quiz.

Sources, all public and free:
- O*NET database (USDOL/ETA, CC BY 4.0): interests, work activities, work context, education, job zones, tasks.
- Virginia health workforce dashboards data (github.com/FelixSchapiro/va-health-workforce-dashboards),
  which itself refreshes nightly from BLS OEWS (pay and jobs) and HRSA workforce projections.

Runs on GitHub Actions. If a download fails, the last good careers.json is kept.
"""
import csv, io, json, math, re, sys, urllib.request, datetime, os

OUT = "career-quiz/careers.json"
REPORT = ".github/quiz-build-report.txt"
UA = {"User-Agent": "felixschapiro-site-data-refresh (personal project)"}
DASH_RAW = "https://raw.githubusercontent.com/FelixSchapiro/va-health-workforce-dashboards/main/src/data/"

# The 20 occupations tracked on the dashboards. onet: O*NET-SOC codes to average. hrsa: HRSA projection professions to sum.
CAREERS = [
    ("29-1141", "Registered nurses", "Nursing", ["29-1141.00"], ["Registered Nurses"]),
    ("29-2061", "Licensed practical nurses", "Nursing", ["29-2061.00"], ["Licensed Practical Nurses"]),
    ("31-1131", "Nursing assistants", "Nursing", ["31-1131.00"], ["Nursing Assistants (LTC)"]),
    ("29-1171", "Nurse practitioners", "Physicians and advanced practice", ["29-1171.00"], ["Nurse Practitioners"]),
    ("29-1071", "Physician assistants", "Physicians and advanced practice", ["29-1071.00"], ["Physician Associates"]),
    ("29-1215", "Family medicine physicians", "Physicians and advanced practice", ["29-1215.00"], ["Family Medicine Physicians"]),
    ("29-1223", "Psychiatrists", "Behavioral health", ["29-1223.00"], ["Adult Psychiatrists", "Child & Adolescent Psychiatrists"]),
    ("19-3033", "Clinical and counseling psychologists", "Behavioral health", ["19-3033.00"], ["Psychologists"]),
    ("21-1018", "Substance abuse and mental health counselors", "Behavioral health", ["21-1018.00"], ["Mental Health Counselors", "Addiction Counselors (MA)"]),
    ("21-1022", "Healthcare social workers", "Behavioral health", ["21-1022.00"], ["Healthcare Social Workers"]),
    ("29-1021", "General dentists", "Dental", ["29-1021.00"], ["General Dentists"]),
    ("29-1292", "Dental hygienists", "Dental", ["29-1292.00"], ["Dental Hygienists"]),
    ("31-9091", "Dental assistants", "Dental", ["31-9091.00"], ["Dental Assistants"]),
    ("29-1051", "Pharmacists", "Pharmacy", ["29-1051.00"], ["Pharmacists"]),
    ("29-2052", "Pharmacy technicians", "Pharmacy", ["29-2052.00"], ["Pharmacy Technicians"]),
    ("29-1123", "Physical therapists", "Therapy and emergency care", ["29-1123.00"], ["Physical Therapists"]),
    ("29-1126", "Respiratory therapists", "Therapy and emergency care", ["29-1126.00"], ["Respiratory Therapists"]),
    ("29-2042", "Emergency medical technicians", "Therapy and emergency care", ["29-2042.00"], ["Emergency Medical Technicians"]),
    ("31-1120", "Home health and personal care aides", "Direct care and support", ["31-1121.00", "31-1122.00"], ["Home Health Aides (LTC)", "Personal Care Aides (LTC)"]),
    ("31-9092", "Medical assistants", "Direct care and support", ["31-9092.00"], ["Medical Assistants"]),
]

# Where O*NET has no ratings for an occupation, borrow them from the closest related occupation.
FALLBACK = {"29-2042": (["29-2043.00"], "paramedics"),
            "21-1018": (["21-1014.00", "21-1011.00", "21-1013.00", "21-1019.00"], "a closely related counseling occupation")}

# Quiz traits. (file, element name or list of candidate names, scale, how to read it)
INTERESTS = {"R": "Realistic", "I": "Investigative", "A": "Artistic", "S": "Social", "E": "Enterprising", "C": "Conventional"}
SPECIFIC = {"lifesci": "Life Science", "medsci": "Medical Science", "physsci": "Physical Science", "socsvc": "Social Service",
            "advise": "Professional Advising", "teach": "Teaching/Education", "personal": "Personal Service",
            "protective": "Protective Service", "tech": "Information Technology"}
ACTIVITIES = {"care": ["Assisting and Caring for Others"], "physical": ["Performing General Physical Activities"],
              "decide": ["Making Decisions and Solving Problems"], "analyze": ["Analyzing Data or Information"],
              "documenting": ["Documenting/Recording Information"], "computers": ["Working with Computers"],
              "machines": ["Controlling Machines and Processes"], "relate": ["Establishing and Maintaining Interpersonal Relationships"],
              "lead": ["Guiding, Directing, and Motivating Subordinates"]}
CONTEXT = {"talk": ["Contact With Others"], "germs": ["Exposed to Disease or Infections"], "standing": ["Spend Time Standing"],
           "hands": ["Spend Time Using Your Hands to Handle, Control, or Feel Objects, Tools, or Controls"],
           "pace": ["Time Pressure"], "stakes": ["Consequence of Error"], "freedom": ["Freedom to Make Decisions"],
           "conflict": ["Dealing With Unpleasant, Angry, or Discourteous People", "Deal With Unpleasant, Angry, or Discourteous People", "Conflict Situations"],
           "vehicle": ["In an Enclosed Vehicle or Operate Enclosed Equipment", "In an Enclosed Vehicle or Equipment"],
           "outdoors": ["Outdoors, Exposed to All Weather Conditions", "Outdoors, Exposed to Weather"],
           "repeat": ["Importance of Repeating Same Tasks"],
           "coordinate": ["Coordinate or Lead Others in Accomplishing Work Activities"]}
# Share of workers on an irregular schedule (Work Schedules, category 2)
SCHEDULE = ["Work Schedules"]
# Rough years of school after high school for each O*NET education category
# Used only when O*NET has no education ratings: its Job Zone, which describes typical preparation
ZONE_EDU = {1: ("Little or no formal training", 0), 2: ("A high school diploma, sometimes with short training", 0),
            3: ("Vocational training or an associate's degree", 1.5), 4: ("Usually a bachelor's degree", 4), 5: ("A graduate degree", 6)}
EDU_YEARS = {1: 0, 2: 0, 3: 1, 4: 1, 5: 2, 6: 4, 7: 5, 8: 6, 9: 7, 10: 8, 11: 8, 12: 11}

report = []


def get(url, timeout=180):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8-sig", "replace")


def rows(text):
    return csv.DictReader(io.StringIO(text))


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def main():
    page = get("https://www.onetcenter.org/database.html")
    vers = sorted(set(re.findall(r"db_(\d+)_(\d+)_csv", page)), key=lambda v: (int(v[0]), int(v[1])))
    if not vers:
        sys.exit("No O*NET CSV release found on the database page")
    major, minor = vers[-1]
    version = f"{major}.{minor}"
    base = f"https://www.onetcenter.org/dl_files/database/db_{major}_{minor}_csv/"
    report.append(f"O*NET version {version}")

    codes = {c for row in CAREERS for c in row[3]} | {c for fb, _ in FALLBACK.values() for c in fb}
    wanted = lambda r: r["O*NET-SOC Code"] in codes

    def load(name):
        text = get(base + name + ".csv")
        return [r for r in rows(text) if wanted(r)]

    occ = {r["O*NET-SOC Code"]: r for r in load("occupation_data")}
    interests, specific, activities, context, schedule = {}, {}, {}, {}, {}
    for r in load("career_interest_types"):
        if r["Scale ID"] == "OI":
            interests.setdefault(r["O*NET-SOC Code"], {})[r["Element Name"]] = num(r["Data Value"])
    for r in load("specific_interest_areas"):
        if r["Scale ID"] == "OI":
            specific.setdefault(r["O*NET-SOC Code"], {})[r["Element Name"]] = num(r["Data Value"])
    for r in load("work_activities"):
        if r["Scale ID"] == "IM":
            activities.setdefault(r["O*NET-SOC Code"], {})[r["Element Name"]] = num(r["Data Value"])
    ctx_names = set()
    for r in load("work_context"):
        ctx_names.add(r["Element Name"])
        if r["Scale ID"] in ("CX", "CT") and not r["Category"]:
            context.setdefault(r["O*NET-SOC Code"], {})[r["Element Name"]] = num(r["Data Value"])
        if r["Element Name"] in SCHEDULE and r["Scale ID"] == "CTP" and r["Category"] == "2":
            schedule[r["O*NET-SOC Code"]] = num(r["Data Value"])
    report.append("Work context elements available: " + "; ".join(sorted(ctx_names)))
    edu = {}
    for r in load("education"):
        if r["Scale ID"] == "RL" and r["Category"]:
            edu.setdefault(r["O*NET-SOC Code"], {})[int(r["Category"])] = num(r["Data Value"]) or 0
    edu_labels = {int(r["Category"]): r["Category Description"] for r in rows(get(base + "education_categories.csv"))
                  if r["Scale ID"] == "RL" and r["Category"]}
    zones = {r["O*NET-SOC Code"]: int(r["Job Zone"]) for r in load("job_zones")}
    zone_names = {int(r["Job Zone"]): r["Name"] for r in rows(get(base + "job_zone_reference.csv"))}
    core = {}
    for r in load("task_statements"):
        core[r["Task ID"]] = r["Task Type"]
    tasks = {}
    for r in load("task_ratings"):
        if r["Scale ID"] == "IM" and core.get(r["Task ID"]) == "Core":
            tasks.setdefault(r["O*NET-SOC Code"], {})[r["Task"]] = num(r["Data Value"])

    # Dashboards data
    oews = list(rows(get(DASH_RAW + "oews.csv")))
    hrsa = [r for r in rows(get(DASH_RAW + "hrsa_projections.csv")) if r.get("State") == "Virginia" and (r.get("Rurality") or "Total") == "Total"]
    hrsa_years = sorted({int(float(r["Year"])) for r in hrsa if num(r.get("Supply")) is not None and num(r.get("Demand"))})
    end_year = hrsa_years[-1] if hrsa_years else None

    def pick(src, code, names):
        for n in names:
            v = src.get(code, {}).get(n)
            if v is not None:
                return v
        return None

    def avg(vals):
        vals = [v for v in vals if v is not None]
        return sum(vals) / len(vals) if vals else None

    out = []
    for soc, name, area, onet, hrsa_names in CAREERS:
        raw, borrowed = {}, set()
        fb_codes, fb_name = FALLBACK.get(soc, ([], None))

        def measure(fn):
            v = avg([fn(c) for c in onet])
            if v is None:
                for c in fb_codes:
                    v = fn(c)
                    if v is not None:
                        borrowed.add(c)
                        break
            return v

        for k, n in INTERESTS.items():
            raw[k] = measure(lambda c: pick(interests, c, [n]))
        for k, n in SPECIFIC.items():
            raw[k] = measure(lambda c: pick(specific, c, [n]))
        for k, ns in ACTIVITIES.items():
            raw[k] = measure(lambda c: pick(activities, c, ns))
        for k, ns in CONTEXT.items():
            raw[k] = measure(lambda c: pick(context, c, ns))
        raw["irregular"] = measure(lambda c: schedule.get(c))
        edu_codes = [c for c in onet if edu.get(c)] or [next((c for c in fb_codes if edu.get(c)), None)]
        edu_codes = [c for c in edu_codes if c]
        if not any(edu.get(c) for c in onet) and edu_codes:
            borrowed.update(edu_codes)

        # Education: share of workers at each level, averaged across codes
        dist = {}
        for c in edu_codes:
            for cat, share in edu.get(c, {}).items():
                dist[cat] = dist.get(cat, 0) + share / len(edu_codes)
        total = sum(dist.values()) or 1
        cum, median_cat = 0, None
        for cat in sorted(dist):
            cum += dist[cat]
            if median_cat is None and cum >= total / 2:
                median_cat = cat
        common = sorted(((cat, s / total) for cat, s in dist.items() if s / total >= 0.1), key=lambda x: -x[1])[:3]
        years = EDU_YEARS.get(median_cat)
        typical, edu_source = edu_labels.get(median_cat), "education"
        zone = measure(lambda c: zones.get(c))
        if median_cat is None and zone:
            typical, years = ZONE_EDU[round(zone)]
            edu_source = "job_zone"
            report.append(f"{soc} {name}: no education ratings, used Job Zone {zone}")

        task_list = {}
        task_codes = [c for c in onet if tasks.get(c)] or [next((c for c in fb_codes if tasks.get(c)), None)]
        for c in [c for c in task_codes if c]:
            for t, im in tasks.get(c, {}).items():
                task_list[t] = max(im or 0, task_list.get(t, 0))
        top_tasks = [t for t, _ in sorted(task_list.items(), key=lambda x: -x[1])[:6]]

        va = next((r for r in oews if r["soc"] == soc and r["area"] == "Virginia"), None)
        us = next((r for r in oews if r["soc"] == soc and r["area"] == "United States"), None)
        pay = None
        if va:
            pay = {"year": int(float(va["year"])), "median": num(va["annual_median_wage"]), "mean": num(va["annual_mean_wage"]),
                   "p10": num(va["p10"]), "p90": num(va["p90"]), "jobs": num(va["employment"]),
                   "us_median": num(us["annual_median_wage"]) if us else None}
        raw["pay"] = math.log(pay["median"] or pay["mean"]) if pay and (pay["median"] or pay["mean"]) else None

        outlook = None
        if end_year:
            pr = [r for r in hrsa if int(float(r["Year"])) == end_year and r["Profession"] in hrsa_names]
            sup = [num(r["Supply"]) for r in pr]
            dem = [num(r["Demand"]) for r in pr]
            if pr and all(v is not None for v in sup) and all(dem):
                outlook = {"year": end_year, "adequacy": sum(sup) / sum(dem), "supply": sum(sup), "demand": sum(dem)}

        descs = [occ[c]["Description"] for c in onet if c in occ]
        out.append({
            "soc": soc, "name": name, "area": area, "onet": onet,
            "onet_titles": [occ[c]["Title"] for c in onet if c in occ],
            "description": descs[0] if descs else "",
            "tasks": top_tasks,
            "education": {"typical": typical, "years": years, "source": edu_source,
                          "common": [{"level": edu_labels.get(cat), "share": round(s, 3)} for cat, s in common]},
            "job_zone": measure(lambda c: zones.get(c)),
            "job_zone_name": zone_names.get(round(measure(lambda c: zones.get(c)) or 0)),
            "borrowed": ({"from": fb_name, "codes": sorted(borrowed),
                          "titles": [occ[c]["Title"] for c in sorted(borrowed) if c in occ]} if borrowed else None),
            "riasec": {k: raw[k] for k in INTERESTS},
            "pay": pay, "outlook": outlook, "raw": raw,
        })
        if borrowed:
            report.append(f"{soc} {name}: borrowed ratings from {', '.join(sorted(borrowed))}")
        missing = [k for k, v in raw.items() if v is None]
        if missing:
            report.append(f"{soc} {name}: missing {', '.join(missing)}")

    # Scale every trait 0 to 1 across the 20 careers so the quiz can weigh them evenly
    keys = list(out[0]["raw"].keys())
    for k in keys:
        vals = [c["raw"][k] for c in out if c["raw"][k] is not None]
        lo, hi = (min(vals), max(vals)) if vals else (0, 0)
        for c in out:
            v = c["raw"][k]
            c.setdefault("traits", {})[k] = round((v - lo) / (hi - lo), 3) if v is not None and hi > lo else 0.5
    for c in out:
        c["raw"] = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in c["raw"].items()}

    payload = {
        "updated": datetime.date.today().isoformat(),
        "onet_version": version,
        "oews_year": next((c["pay"]["year"] for c in out if c["pay"]), None),
        "outlook_year": end_year,
        "careers": out,
    }
    if len([c for c in out if c["description"] and c["tasks"]]) < 18:
        sys.exit("Too many careers missing O*NET data; keeping the last good file")
    try:
        old = json.load(open(OUT))
        if {k: v for k, v in old.items() if k != "updated"} == json.loads(json.dumps({k: v for k, v in payload.items() if k != "updated"})):
            payload["updated"] = old["updated"]  # nothing changed, so keep the file as it is
    except (OSError, ValueError, KeyError):
        pass
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(payload, f, indent=1)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        import traceback
        report.append(traceback.format_exc())
        raise
    finally:
        os.makedirs(os.path.dirname(REPORT), exist_ok=True)
        with open(REPORT, "w") as f:
            f.write("\n".join(report) + "\n")
