"""Step 2: train and evaluate the ML models on the SUMO sensor data.
Run from the project folder:  python3 ml/train.py
"""
import os
import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import (ConfusionMatrixDisplay, classification_report,
                             f1_score, precision_score, recall_score)
from sklearn.model_selection import GroupShuffleSplit

SCENARIOS = ["city", "wet", "heavy"]
LABELS = ["none", "brake_fade", "worn_pads", "slow_leak"]
# decel_limit is NOT used: it is computed from the fault, so it would leak the answer.
FEATURES = ["speed", "accel", "brake_temp", "pad_wear", "tyre_pressure", "tyre_wear",
            "wet_road", "pressure_drop", "pressure_rate", "brake_temp_max", "heat_per_brake"]


def load():
    frames = [pd.read_csv(f"data/{s}.csv") for s in SCENARIOS if os.path.exists(f"data/{s}.csv")]
    d = pd.concat(frames, ignore_index=True)
    d["car"] = d["scenario"] + "_" + d["veh_id"].astype(str)
    return d


def add_features(d):
    d = d.sort_values(["car", "time"]).copy()
    g = d.groupby("car")
    d["wet_road"] = (d["scenario"] == "wet").astype(int)
    d["pressure_drop"] = g["tyre_pressure"].transform("first") - d["tyre_pressure"]
    elapsed = (d["time"] - g["time"].transform("first")).clip(lower=1)
    d["pressure_rate"] = 100 * d["pressure_drop"] / elapsed
    d["brake_temp_max"] = g["brake_temp"].cummax()
    braking = d["accel"].clip(upper=0).abs() * d["speed"]
    d["braking_done"] = braking.groupby(d["car"]).cumsum() + 1
    d["heat_per_brake"] = (d["brake_temp"] - 25) / d["braking_done"]
    return d


def main():
    os.makedirs("models", exist_ok=True)
    os.makedirs("results", exist_ok=True)
    d = add_features(load())
    print(f"{len(d)} readings from {d['car'].nunique()} cars")

    split = GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42)
    tr, te = next(split.split(d, groups=d["car"]))
    train, test = d.iloc[tr], d.iloc[te]
    Xtr, ytr, Xte, yte = train[FEATURES], train["fault"], test[FEATURES], test["fault"]

    clf = RandomForestClassifier(n_estimators=200, max_depth=14, class_weight="balanced",
                                 n_jobs=-1, random_state=42)
    clf.fit(Xtr, ytr)
    pred = clf.predict(Xte)
    report = classification_report(yte, pred, labels=LABELS, digits=3)
    votes = pd.DataFrame({"car": test["car"].values, "true": yte.values, "pred": pred})
    car = votes.groupby("car").agg(true=("true", "first"),
                                   pred=("pred", lambda p: p.value_counts().index[0]))
    car_acc = (car["true"] == car["pred"]).mean()

    iso = IsolationForest(n_estimators=200, contamination=0.1, random_state=42)
    iso.fit(Xtr[ytr == "none"])
    flagged = iso.predict(Xte) == -1
    is_fault = (yte != "none").values
    iso_p, iso_r, iso_f1 = (precision_score(is_fault, flagged),
                            recall_score(is_fault, flagged), f1_score(is_fault, flagged))

    joblib.dump({"model": clf, "features": FEATURES}, "models/fault_classifier.joblib")
    joblib.dump({"model": iso, "features": FEATURES}, "models/anomaly_detector.joblib")

    text = (f"Data: {len(d)} readings, {d['car'].nunique()} cars, "
            f"train cars {train['car'].nunique()}, test cars {test['car'].nunique()}\n\n"
            f"1. Fault classifier (random forest), per reading\n{report}\n"
            f"Per car (majority vote) accuracy: {car_acc:.3f}\n\n"
            "2. Anomaly detector (Isolation Forest, trained on normal cars only)\n"
            f"   fault vs normal  precision {iso_p:.3f}  recall {iso_r:.3f}  F1 {iso_f1:.3f}\n")
    open("results/metrics.txt", "w").write(text)
    print(text)

    fig, ax = plt.subplots(figsize=(6, 5))
    ConfusionMatrixDisplay.from_predictions(yte, pred, labels=LABELS, normalize="true",
                                            values_format=".2f", cmap="Blues", ax=ax)
    ax.set_title("Fault classifier: confusion matrix (test cars)")
    plt.xticks(rotation=30); plt.tight_layout()
    plt.savefig("results/confusion_matrix.png", dpi=150); plt.close()

    imp = pd.Series(clf.feature_importances_, index=FEATURES).sort_values()
    imp.plot.barh(figsize=(6, 4), color="#3b6ea8")
    plt.title("Which sensors the model relies on"); plt.xlabel("importance")
    plt.tight_layout(); plt.savefig("results/feature_importance.png", dpi=150); plt.close()

    fig, axes = plt.subplots(1, 3, figsize=(12, 4))
    for ax, col in zip(axes, ["brake_temp", "pad_wear", "tyre_pressure"]):
        d.boxplot(column=col, by="fault", ax=ax, showfliers=False)
        ax.set_title(col); ax.set_xlabel(""); ax.tick_params(axis="x", rotation=30)
    plt.suptitle("Simulated sensor values by fault"); plt.tight_layout()
    plt.savefig("results/sensor_by_fault.png", dpi=150); plt.close()
    print("saved models/ and results/")


if __name__ == "__main__":
    main()
