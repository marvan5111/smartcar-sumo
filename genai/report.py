"""Step 3: Gen AI vehicle health reports (template baseline vs local Llama via Ollama).
Run from the project folder:  python3 genai/report.py --cars 8
"""
import argparse, json, os, re, sys, time, urllib.request
import joblib
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ml"))
from train import LABELS, add_features, load  # noqa: E402

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL = "llama3.2:3b"
ADVICE = {
    "none": ("OK", "No action needed. Continue normal servicing."),
    "brake_fade": ("URGENT", "Brakes lose power when hot. Avoid long downhill or "
                   "repeated hard braking; inspect brake fluid and discs."),
    "worn_pads": ("HIGH", "Brake pads are worn. Replace the pads soon."),
    "slow_leak": ("HIGH", "A tyre is losing air. Check for a puncture and refill "
                  "or repair the tyre."),
}


def car_facts(d, clf, iso):
    d = d.copy()
    d["pred"] = clf["model"].predict(d[clf["features"]])
    d["anomaly"] = iso["model"].predict(d[iso["features"]]) == -1
    out = []
    for car, g in d.groupby("car"):
        last = g.iloc[-1]
        votes = g["pred"].value_counts()
        out.append({
            "car": car, "scenario": last["scenario"], "true_fault": last["fault"],
            "predicted_fault": votes.index[0],
            "confidence_pct": round(100 * votes.iloc[0] / len(g)),
            "anomaly_flag_pct": round(100 * g["anomaly"].mean()),
            "readings": len(g),
            "brake_temp_c": round(last["brake_temp"], 1),
            "peak_brake_temp_c": round(last["brake_temp_max"], 1),
            "pad_wear_pct": round(100 * last["pad_wear"], 1),
            "tyre_pressure_psi": round(last["tyre_pressure"], 2),
            "pressure_drop_psi": round(last["pressure_drop"], 2),
            "tyre_wear_pct": round(100 * last["tyre_wear"], 2),
            "wet_road": bool(last["wet_road"]),
        })
    return pd.DataFrame(out)


def template_report(f):
    level, advice = ADVICE[f["predicted_fault"]]
    name = f["predicted_fault"].replace("_", " ")
    head = "All systems normal." if level == "OK" else name.capitalize() + " detected."
    return (f"DRIVER ALERT [{level}]: {head}\n"
            f"MAINTENANCE REPORT: Diagnosis {name} ({f['confidence_pct']}% of readings agree). "
            f"Brake temperature {f['brake_temp_c']} C (peak {f['peak_brake_temp_c']} C), "
            f"pad wear {f['pad_wear_pct']}%, tyre pressure {f['tyre_pressure_psi']} psi "
            f"(drop {f['pressure_drop_psi']} psi). {advice}")


PROMPT = """You are the on-board health assistant of a car.
Write for the driver, using ONLY the facts below. Do not invent numbers.

Facts (JSON):
{facts}

Recommended action: {advice}
Severity: {level}

Write exactly two parts:
DRIVER ALERT: start with the severity word ({level}), then one short sentence.
MAINTENANCE REPORT: 3-4 sentences for a mechanic: the diagnosis, the sensor values
that support it, and the recommended action.
Only explain the diagnosis with the sensor values given. Do not link other sensors to it."""


def llm_report(f):
    level, advice = ADVICE[f["predicted_fault"]]
    relevant = {
        "none": ["brake_temp_c", "pad_wear_pct", "tyre_pressure_psi"],
        "brake_fade": ["brake_temp_c", "peak_brake_temp_c"],
        "worn_pads": ["pad_wear_pct"],
        "slow_leak": ["tyre_pressure_psi", "pressure_drop_psi"],
    }[f["predicted_fault"]]
    facts = {"diagnosis": f["predicted_fault"], "confidence_pct": f["confidence_pct"],
             "wet_road": f["wet_road"]}
    for k in relevant:
        facts[k] = max(f[k], 0.0) if k == "pressure_drop_psi" else f[k]
    body = json.dumps({"model": MODEL, "stream": False,
                       "prompt": PROMPT.format(facts=json.dumps(facts, indent=1),
                                               advice=advice, level=level),
                       "options": {"temperature": 0.2}}).encode()
    req = urllib.request.Request(OLLAMA_URL, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())["response"].strip()


def grounding(text, f):
    """Share of numbers in the report that really appear in the facts."""
    allowed = set()
    for v in f.values():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            for x in (v, abs(v)):
                allowed.update({str(x), str(round(x)), f"{x:g}"})
    nums = re.findall(r"\d+(?:\.\d+)?", text)
    if not nums:
        return 1.0, 0
    ok = sum(n in allowed or n.rstrip("0").rstrip(".") in allowed for n in nums)
    return round(ok / len(nums), 3), len(nums)


def mentions_fault(text, fault):
    words = {"none": ["normal", "no issue", "no fault", "good"],
             "brake_fade": ["fade", "brake"], "worn_pads": ["pad"],
             "slow_leak": ["leak", "pressure", "tyre", "tire"]}[fault]
    return any(w in text.lower() for w in words)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cars", type=int, default=8)
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()

    clf = joblib.load("models/fault_classifier.joblib")
    iso = joblib.load("models/anomaly_detector.joblib")
    facts = car_facts(add_features(load()), clf, iso)
    per = max(1, args.cars // len(LABELS))
    pick = pd.concat([g.sample(min(per, len(g)), random_state=1)
                      for _, g in facts.groupby("true_fault")])

    use_llm = not args.no_llm
    rows, md = [], ["# Vehicle health reports\n"]
    for _, f in pick.iterrows():
        f = f.to_dict()
        writers = [("template", template_report)] + ([("llm", llm_report)] if use_llm else [])
        md.append(f"## Car {f['car']} ({f['scenario']}): true fault {f['true_fault']}, "
                  f"ML says {f['predicted_fault']}\n")
        for name, fn in writers:
            t0 = time.time()
            try:
                text = fn(f)
            except Exception as e:
                print(f"LLM unavailable ({e}); using template only")
                use_llm = False
                break
            secs = round(time.time() - t0, 2)
            g, n = grounding(text, f)
            rows.append({"car": f["car"], "writer": name, "true_fault": f["true_fault"],
                         "predicted_fault": f["predicted_fault"], "seconds": secs,
                         "words": len(text.split()), "numbers": n, "grounded": g,
                         "mentions_fault": mentions_fault(text, f["predicted_fault"])})
            md.append(f"**{name}** ({secs}s, grounded {g})\n\n{text}\n")
        print(f"done {f['car']}")

    os.makedirs("results", exist_ok=True)
    open("results/reports.md", "w").write("\n".join(md))
    ev = pd.DataFrame(rows)
    ev.to_csv("results/report_eval.csv", index=False)
    print("\nAverage per writer:")
    print(ev.groupby("writer")[["seconds", "words", "grounded", "mentions_fault"]].mean().round(3))
    print("\nsaved results/reports.md and results/report_eval.csv")


if __name__ == "__main__":
    main()
