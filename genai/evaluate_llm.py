"""Step 5b: rubric evaluation of LLM reports, two models x two prompts.

For 100 vehicles (25 per true fault class) this writes reports with
  models : llama3.2:3b and qwen2.5:3b  (both local, through Ollama)
  prompts: v1 (all sensor facts) and v2 (fault-relevant facts only)
and scores every report on a fixed rubric:
  correct_cause : names the diagnosed fault AND cites no unrelated sensor as evidence
  correct_severity : the driver alert carries the right severity word (URGENT/HIGH/OK)
  actionable : the driver alert tells the driver what to do
  grounded : share of numbers that appear in the facts (as before)

The rubric is keyword-based, so it also writes results/llm_rating_sheet.csv:
a random sample of 40 reports with empty columns for a human to check the same
three items. Report agreement between the automatic and human scores in the paper.

Before running:  ollama pull qwen2.5:3b
Run from the project folder:
    python3 genai/evaluate_llm.py            # ~400 reports, a few minutes
    python3 genai/evaluate_llm.py --cars 40  # quicker test
Outputs: results/llm_rubric.csv, results/llm_rubric_summary.csv, results/llm_reports_all.md,
         results/llm_rating_sheet.csv
"""
import argparse
import importlib.util
import os
import re
import sys
import time

import joblib
import pandas as pd

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "ml"))
from train import LABELS, add_features, load  # noqa: E402


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


V2 = load_module("report_v2", os.path.join(HERE, "report.py"))
V1 = load_module("report_v1", os.path.join(HERE, "report_v1.py"))
MODELS = ["llama3.2:3b", "qwen2.5:3b"]
SEVERITY = {"none": "OK", "brake_fade": "URGENT", "worn_pads": "HIGH", "slow_leak": "HIGH"}

# words that name each fault, and evidence that does NOT belong to it
FAULT_WORDS = {"brake_fade": ["fade", "overheat", "hot brake", "brake temperature"],
               "worn_pads": ["pad"],
               "slow_leak": ["leak", "losing air", "pressure drop", "pressure loss", "deflat"],
               "none": ["normal", "no fault", "no issue", "good condition", "healthy",
                        "no action"]}
UNRELATED = {"brake_fade": [r"pad wear", r"tyre pressure", r"tire pressure", r"psi"],
             "worn_pads": [r"brake temperature", r"°c", r"\bc\b", r"psi", r"pressure"],
             "slow_leak": [r"pad wear", r"brake temperature", r"°c"],
             "none": [r"\bfade\b", r"\bleak", r"worn pad"]}
ACTION_WORDS = ["avoid", "check", "replace", "inspect", "reduce", "stop", "refill", "inflate",
                "pull over", "drive", "driving", "service", "visit", "continue", "slow", "repair", "have "]


def split_parts(text):
    """Split a report into its driver alert and maintenance report.
    The "DRIVER ALERT" label is removed first: it contains "drive", an action word."""
    t = text.replace("*", "")
    m = re.search(r"maintenance report", t, re.I)
    alert, body = (t[:m.start()], t[m.end():]) if m else (t, "")
    alert = re.sub(r"driver alert\s*:?", "", alert, flags=re.I)
    return alert, body


def rubric(text, fault):
    alert, body = split_parts(text)
    names = any(w in text.lower() for w in FAULT_WORDS[fault])
    # unrelated evidence is checked in the maintenance report, where reasoning is given
    wrong = any(re.search(p, body.lower()) for p in UNRELATED[fault])
    return {"correct_cause": bool(names and not wrong),
            "unrelated_evidence": bool(wrong),
            # severity = the exact capitalised word, so "high brake temperature" does not count
            "correct_severity": re.search(r"\b" + SEVERITY[fault] + r"\b", alert) is not None,
            "actionable": any(w in alert.lower() for w in ACTION_WORDS)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cars", type=int, default=100)
    ap.add_argument("--models", nargs="*", default=MODELS)
    args = ap.parse_args()

    clf = joblib.load("models/fault_classifier.joblib")
    iso = joblib.load("models/anomaly_detector.joblib")
    facts = V2.car_facts(add_features(load()), clf, iso)
    per = max(1, args.cars // len(LABELS))
    pick = pd.concat([g.sample(min(per, len(g)), random_state=1)
                      for _, g in facts.groupby("true_fault")])

    writers = []   # the template baseline is fixed text, already reported in Table 5
    for m in args.models:
        for pname, mod in (("v1", V1), ("v2", V2)):
            def make(mod=mod, m=m):
                def w(f):
                    mod.MODEL = m
                    return mod.llm_report(f)
                return w
            writers.append((m, pname, make()))

    rows, md = [], ["# All generated reports\n"]
    for i, (_, f) in enumerate(pick.iterrows()):
        f = f.to_dict()
        md.append(f"## {f['car']}: true {f['true_fault']}, ML says {f['predicted_fault']}\n")
        for model, prompt, fn in writers:
            t0 = time.time()
            try:
                text = fn(f)
            except Exception as e:
                sys.exit(f"{model} failed ({e}). Is Ollama running and the model pulled?")
            g, n = V2.grounding(text, f)
            r = {"car": f["car"], "true_fault": f["true_fault"],
                 "predicted_fault": f["predicted_fault"], "model": model, "prompt": prompt,
                 "seconds": round(time.time() - t0, 2), "words": len(text.split()),
                 "grounded": g, **rubric(text, f["predicted_fault"]), "text": text}
            rows.append(r)
            md.append(f"**{model} / {prompt}**\n\n{text}\n")
        print(f"{i + 1}/{len(pick)} {f['car']}")

    os.makedirs("results", exist_ok=True)
    ev = pd.DataFrame(rows)
    ev.drop(columns="text").to_csv("results/llm_rubric.csv", index=False)
    open("results/llm_reports_all.md", "w").write("\n".join(md))

    cols = ["correct_cause", "unrelated_evidence", "correct_severity", "actionable", "grounded"]
    summ = ev.groupby(["model", "prompt"])[cols + ["words", "seconds"]].mean()
    summ[cols[:-1]] = (100 * summ[cols[:-1]]).round(1)
    summ = summ.round(3)
    summ.to_csv("results/llm_rubric_summary.csv")
    print("\nRubric results (% of reports, grounded as share):")
    print(summ.to_string())

    if ev.empty:
        sys.exit("no LLM reports: pass at least one model")
    sheet = ev.sample(min(40, len(ev)), random_state=7)
    sheet = sheet[["car", "predicted_fault", "model", "prompt", "text"]].copy()
    for c in ["human_correct_cause", "human_correct_severity", "human_actionable"]:
        sheet[c] = ""
    sheet.to_csv("results/llm_rating_sheet.csv", index=False)
    print("\nsaved results/llm_rubric*.csv, llm_reports_all.md, llm_rating_sheet.csv")


if __name__ == "__main__":
    main()
