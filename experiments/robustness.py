"""Step 4a: how well does fault detection hold up when conditions get harder?

For each test condition this script
  1. runs SUMO (city + wet scenarios) with those sensor settings,
  2. trains the random-forest classifier on 75% of cars,
  3. tests on the other 25% (split by car).

Run from the project folder:
    python3 experiments/robustness.py              # collect + evaluate (~10-15 min)
    python3 experiments/robustness.py --skip-collect   # re-evaluate existing data
Outputs: results/robustness.csv, results/robustness.png
"""
import argparse
import os
import subprocess
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import f1_score
from sklearn.model_selection import GroupShuffleSplit

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ml"))
from train import FEATURES, LABELS, add_features  # noqa: E402

SCENARIOS = ["city", "wet"]

# name: collect_data.py options
CONDITIONS = {
    "baseline":        [],
    "noise_0.5":       ["--noise", "0.5"],
    "noise_1.0":       ["--noise", "1.0"],
    "noise_2.0":       ["--noise", "2.0"],
    "mild_0.5":        ["--severity", "0.5"],
    "mild_0.25":       ["--severity", "0.25"],
    "late_onset_60s":  ["--onset", "60"],
    "fleet_variation": ["--fleet-var"],
    "realistic_mix":   ["--noise", "1.0", "--severity", "0.5", "--onset", "30",
                        "--fleet-var"],
}


def collect(name, opts):
    out = f"data_exp/{name}"
    for s in SCENARIOS:
        print(f"  SUMO {name} / {s}")
        subprocess.run([sys.executable, "collect_data.py", "--scenario", s,
                        "--out", out] + opts, check=True)


def evaluate(name):
    frames = [pd.read_csv(f"data_exp/{name}/{s}.csv") for s in SCENARIOS]
    d = pd.concat(frames, ignore_index=True)
    d["car"] = d["scenario"] + "_" + d["veh_id"].astype(str)
    d = add_features(d)
    # label each reading by the fault that has physically started (late-onset fix)
    d["label"] = d["fault_active"] if "fault_active" in d else d["fault"]
    tr, te = next(GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42)
                  .split(d, groups=d["car"]))
    train, test = d.iloc[tr], d.iloc[te]
    clf = RandomForestClassifier(n_estimators=200, max_depth=14, class_weight="balanced",
                                 n_jobs=-1, random_state=42)
    clf.fit(train[FEATURES], train["label"])
    pred = clf.predict(test[FEATURES])

    # car verdict: majority vote over the readings where the car's real state is known
    votes = pd.DataFrame({"car": test["car"].values, "true": test["label"].values,
                          "pred": pred})
    final = votes.groupby("car")["true"].transform("last")
    votes = votes[votes["true"] == final]
    car = votes.groupby("car").agg(true=("true", "last"),
                                   pred=("pred", lambda p: p.value_counts().index[0]))
    row = {"condition": name,
           "reading_accuracy": round(float((pred == test["label"].values).mean()), 3),
           "car_accuracy": round(float((car["true"] == car["pred"]).mean()), 3),
           "macro_f1": round(float(f1_score(test["label"], pred, average="macro")), 3)}
    per = f1_score(test["label"], pred, labels=LABELS, average=None)
    for lab, v in zip(LABELS, per):
        row[f"f1_{lab}"] = round(float(v), 3)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-collect", action="store_true")
    ap.add_argument("--only", nargs="*", default=None,
                    help="re-collect only these conditions, re-use the rest")
    args = ap.parse_args()

    rows = []
    for name, opts in CONDITIONS.items():
        print(f"\n== {name}")
        redo = not args.skip_collect and (args.only is None or name in args.only)
        if redo:
            collect(name, opts)
        rows.append(evaluate(name))
        print(rows[-1])

    os.makedirs("results", exist_ok=True)
    r = pd.DataFrame(rows)
    r.to_csv("results/robustness.csv", index=False)
    print("\n", r.to_string(index=False))

    ax = r.set_index("condition")[[f"f1_{l}" for l in LABELS]].plot.bar(
        figsize=(10, 4.5), width=0.8)
    ax.set_ylabel("F1 score (test cars)")
    ax.set_ylim(0, 1.05)
    ax.set_title("Fault detection under harder conditions")
    ax.legend([l.replace("_", " ") for l in LABELS], loc="lower left", ncol=4)
    plt.xticks(rotation=30, ha="right")
    plt.tight_layout()
    plt.savefig("results/robustness.png", dpi=150)
    print("saved results/robustness.csv and results/robustness.png")


if __name__ == "__main__":
    main()
