"""Step 5a: stronger ML baselines on every robustness condition.

Compares three models on the same vehicle-level split:
  rf_single   random forest, single-reading features (the paper's current model)
  rf_window   random forest + rolling-window trend features (last 30 s)
  hgb_window  gradient-boosted trees (sklearn HistGradientBoosting, LightGBM-style)
              + the same window features

Needs the data_exp/ folders from experiments/robustness.py (no new SUMO runs).
Run from the project folder:
    python3 experiments/baselines.py
Outputs: results/baselines.csv, results/baselines.png
"""
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.metrics import f1_score
from sklearn.model_selection import GroupShuffleSplit

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ml"))
from train import FEATURES, LABELS, add_features  # noqa: E402

SCENARIOS = ["city", "wet"]
CONDITIONS = ["baseline", "noise_0.5", "noise_1.0", "noise_2.0", "mild_0.5", "mild_0.25",
              "late_onset_60s", "fleet_variation", "realistic_mix"]
WINDOW = 6          # readings = 30 s at one reading every 5 s

WINDOW_FEATURES = ["temp_mean_w", "temp_std_w", "temp_rise_w",
                   "press_mean_w", "press_std_w", "press_slope_w",
                   "pad_mean_w", "pad_std_w"]


def add_window_features(d):
    """Trend features over each car's last WINDOW readings (past only, causal)."""
    d = d.sort_values(["car", "time"]).copy()
    g = d.groupby("car")
    roll = lambda col, fn: g[col].transform(lambda s: getattr(s.rolling(WINDOW, min_periods=1), fn)())
    d["temp_mean_w"] = roll("brake_temp", "mean")
    d["temp_std_w"] = roll("brake_temp", "std").fillna(0)
    d["temp_rise_w"] = d["brake_temp"] - g["brake_temp"].shift(WINDOW - 1).fillna(
        g["brake_temp"].transform("first"))
    d["press_mean_w"] = roll("tyre_pressure", "mean")
    d["press_std_w"] = roll("tyre_pressure", "std").fillna(0)
    old_p = g["tyre_pressure"].shift(WINDOW - 1)
    old_t = g["time"].shift(WINDOW - 1)
    first_p, first_t = g["tyre_pressure"].transform("first"), g["time"].transform("first")
    dt = (d["time"] - old_t.fillna(first_t)).clip(lower=1)
    d["press_slope_w"] = 100 * (d["tyre_pressure"] - old_p.fillna(first_p)) / dt   # psi per 100 s
    d["pad_mean_w"] = roll("pad_wear", "mean")
    d["pad_std_w"] = roll("pad_wear", "std").fillna(0)
    return d


def models():
    return {
        "rf_single": (FEATURES, RandomForestClassifier(
            n_estimators=200, max_depth=14, class_weight="balanced", n_jobs=-1, random_state=42)),
        "rf_window": (FEATURES + WINDOW_FEATURES, RandomForestClassifier(
            n_estimators=200, max_depth=14, class_weight="balanced", n_jobs=-1, random_state=42)),
        "hgb_window": (FEATURES + WINDOW_FEATURES, HistGradientBoostingClassifier(
            max_iter=300, learning_rate=0.08, class_weight="balanced", random_state=42)),
    }


def score(test, pred):
    votes = pd.DataFrame({"car": test["car"].values, "true": test["label"].values, "pred": pred})
    final = votes.groupby("car")["true"].transform("last")
    votes = votes[votes["true"] == final]
    car = votes.groupby("car").agg(true=("true", "last"),
                                   pred=("pred", lambda p: p.value_counts().index[0]))
    row = {"car_accuracy": round(float((car["true"] == car["pred"]).mean()), 3),
           "macro_f1": round(float(f1_score(test["label"], pred, average="macro")), 3)}
    per = f1_score(test["label"], pred, labels=LABELS, average=None, zero_division=0)
    for lab, v in zip(LABELS, per):
        row[f"f1_{lab}"] = round(float(v), 3)
    return row


def main():
    rows = []
    for cond in CONDITIONS:
        paths = [f"data_exp/{cond}/{s}.csv" for s in SCENARIOS]
        if not all(os.path.exists(p) for p in paths):
            print(f"skip {cond}: run experiments/robustness.py first")
            continue
        d = pd.concat([pd.read_csv(p) for p in paths], ignore_index=True)
        d["car"] = d["scenario"] + "_" + d["veh_id"].astype(str)
        d = add_window_features(add_features(d))
        d["label"] = d["fault_active"] if "fault_active" in d else d["fault"]
        tr, te = next(GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42)
                      .split(d, groups=d["car"]))
        train, test = d.iloc[tr], d.iloc[te]
        for name, (feats, m) in models().items():
            m.fit(train[feats], train["label"])
            r = {"condition": cond, "model": name, **score(test, m.predict(test[feats]))}
            rows.append(r)
            print(r)

    os.makedirs("results", exist_ok=True)
    r = pd.DataFrame(rows)
    r.to_csv("results/baselines.csv", index=False)
    print("\nVehicle accuracy by model:")
    print(r.pivot(index="condition", columns="model", values="car_accuracy")
          .reindex(CONDITIONS).to_string())
    print("\nMacro F1 by model:")
    print(r.pivot(index="condition", columns="model", values="macro_f1")
          .reindex(CONDITIONS).to_string())

    p = r.pivot(index="condition", columns="model", values="macro_f1").reindex(CONDITIONS)
    ax = p[["rf_single", "rf_window", "hgb_window"]].plot.bar(figsize=(10, 4.5), width=0.8)
    ax.set_ylabel("Macro F1 (test vehicles)")
    ax.set_ylim(0, 1.05)
    ax.set_xlabel("")
    ax.legend(["Random forest, single reading", "Random forest + 30 s window",
               "Gradient boosting + 30 s window"], ncol=3, loc="lower center",
              bbox_to_anchor=(0.5, 1.01), frameon=False)
    plt.xticks(rotation=30, ha="right")
    plt.tight_layout()
    plt.savefig("results/baselines.png", dpi=300)
    print("saved results/baselines.csv and results/baselines.png")


if __name__ == "__main__":
    main()
