"""Step 4b: does the AI make faulty cars safer in traffic?

Same traffic, same faults, three policies:
  no_ai    driver does not know about the fault: plans braking as if the car
           were healthy, but the car can only brake as hard as the fault allows
  ml_alert the trained classifier runs on each car every 5 s; after 2 fault
           verdicts in a row the driver is alerted and drives cautiously
           (plans with the real braking limit, longer headway, 20% slower)
  oracle   faulty cars drive cautiously from departure (upper bound: perfect,
           instant detection)

Gen AI does not appear here: it changes how an alert is worded, which needs a
human study, not a traffic simulator. SUMO measures the effect of detection.

Run from the project folder (after ml/train.py):
    python3 experiments/safety.py               # heavy traffic, ~5-10 min
    python3 experiments/safety.py --scenario city
Outputs: results/safety.csv, results/safety.png
"""
import argparse
import os
import random
import sys

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
if "SUMO_HOME" in os.environ:
    sys.path.append(os.path.join(os.environ["SUMO_HOME"], "tools"))
import traci  # noqa: E402

from sensors import FAULTS, NOMINAL_DECEL, VehicleHealth  # noqa: E402

ROUTES = {"city": ("sumo/city.rou.xml", False), "wet": ("sumo/city.rou.xml", True),
          "heavy": ("sumo/heavy.rou.xml", False)}
POLICIES = ["no_ai", "ml_alert", "oracle"]
TTC_LIMIT = 1.5     # seconds: time-to-collision below this counts as a near miss
CONFIRM = 2         # fault verdicts in a row before alerting


class Tracker:
    """Builds the same features as ml/train.py add_features, one reading at a time."""

    def __init__(self, wet):
        self.wet = int(wet)
        self.first_p = self.first_t = None
        self.t_max = -1e9
        self.braking = 0.0

    def features(self, t, speed, accel, r):
        if self.first_p is None:
            self.first_p, self.first_t = r["tyre_pressure"], t
        self.t_max = max(self.t_max, r["brake_temp"])
        self.braking += abs(min(accel, 0.0)) * speed
        drop = self.first_p - r["tyre_pressure"]
        elapsed = max(t - self.first_t, 1)
        return {"speed": speed, "accel": accel, **r, "wet_road": self.wet,
                "pressure_drop": drop, "pressure_rate": 100 * drop / elapsed,
                "brake_temp_max": self.t_max,
                "heat_per_brake": (r["brake_temp"] - 25) / (self.braking + 1)}


CAUTIOUS = "full"   # full | decel | tau | speed  (set by --cautious)


def cautious(vid, limit):
    if CAUTIOUS in ("full", "decel"):
        traci.vehicle.setDecel(vid, limit)
    if CAUTIOUS in ("full", "tau"):
        traci.vehicle.setTau(vid, 2.0)
    if CAUTIOUS in ("full", "speed"):
        traci.vehicle.setSpeedFactor(vid, 0.8)


def run(policy, scenario, steps, seed, fault_rate, clf, gui=False):
    routes, wet = ROUTES[scenario]
    plan_decel = NOMINAL_DECEL * (0.7 if wet else 1.0)   # driver knows it is raining
    traci.start(["sumo-gui" if gui else "sumo", "-n", "sumo/grid.net.xml", "-r", routes,
                 "--seed", str(seed), "--no-warnings", "true", "--no-step-log", "true",
                 "--collision.action", "warn", "--collision.check-junctions", "true",
                 "--collision-output", f"results/collisions_{scenario}_{policy}_{CAUTIOUS}.xml"])
    rng = random.Random(seed)
    cars, stats = {}, {}
    collisions = set()

    for step in range(steps):
        traci.simulationStep()
        for vid in traci.simulation.getDepartedIDList():
            fault = rng.choice(FAULTS[1:]) if rng.random() < fault_rate else "none"
            h = VehicleHealth(fault, wet, seed=hash(vid) % 10**6)
            cars[vid] = {"h": h, "trk": Tracker(wet), "streak": 0,
                         "alerted": policy == "oracle" and fault != "none"}
            stats[vid] = {"fault": fault, "depart": step, "arrive": None, "alert_at": None,
                          "sat_brake_s": 0, "near_miss_s": 0, "dist": 0.0}
            if cars[vid]["alerted"]:
                stats[vid]["alert_at"] = step
        for vid in traci.simulation.getArrivedIDList():
            if vid in stats:
                stats[vid]["arrive"] = step
            cars.pop(vid, None)
        collisions.update(traci.simulation.getCollidingVehiclesIDList())

        batch = []
        for vid, c in cars.items():
            h, s = c["h"], stats[vid]
            speed = traci.vehicle.getSpeed(vid)
            accel = traci.vehicle.getAcceleration(vid)
            h.step(speed, accel)
            limit = h.effective_decel()
            s["dist"] += speed
            # physics: the car can never brake harder than its real limit
            traci.vehicle.setEmergencyDecel(vid, max(limit, 1.0))
            if c["alerted"]:
                cautious(vid, limit)
            else:
                traci.vehicle.setDecel(vid, plan_decel)   # unaware driver
            # safety measurements
            if accel <= -(limit - 0.05) and limit < plan_decel - 0.1:
                s["sat_brake_s"] += 1              # braking flat out at the fault limit
            leader = traci.vehicle.getLeader(vid, 100)
            if leader:
                closing = speed - traci.vehicle.getSpeed(leader[0])
                if closing > 0.1 and leader[1] / closing < TTC_LIMIT:
                    s["near_miss_s"] += 1
            # online ML check every 5 s
            if policy == "ml_alert" and step % 5 == 0 and not c["alerted"]:
                batch.append((vid, c["trk"].features(step, speed, accel, h.reading())))

        if batch:
            X = pd.DataFrame([f for _, f in batch])[clf["features"]]
            for (vid, _), p in zip(batch, clf["model"].predict(X)):
                c = cars[vid]
                c["streak"] = c["streak"] + 1 if p != "none" else 0
                if c["streak"] >= CONFIRM:
                    c["alerted"] = True
                    stats[vid]["alert_at"] = step
    traci.close()

    df = pd.DataFrame.from_dict(stats, orient="index")
    df["collided"] = df.index.isin(collisions)
    df["trip_s"] = df["arrive"] - df["depart"]
    return df


def collision_types(path):
    """Count collisions at junctions vs on normal road, and by SUMO collision type."""
    import xml.etree.ElementTree as ET
    out = {"coll_events": 0, "coll_junction": 0, "coll_road": 0}
    if not os.path.exists(path):
        return out
    for c in ET.parse(path).getroot().iter("collision"):
        out["coll_events"] += 1
        if c.get("lane", "").startswith(":"):
            out["coll_junction"] += 1
        else:
            out["coll_road"] += 1
        t = "type_" + c.get("type", "unknown")
        out[t] = out.get(t, 0) + 1
    return out


def summarise(policy, df):
    faulty, normal = df[df["fault"] != "none"], df[df["fault"] == "none"]
    done = faulty.dropna(subset=["trip_s"])
    alerted = faulty.dropna(subset=["alert_at"])
    return {
        "policy": policy,
        "faulty_cars": len(faulty),
        "collisions_faulty": int(faulty["collided"].sum()),
        "collisions_all": int(df["collided"].sum()),
        "near_miss_s_per_faulty_car": round(faulty["near_miss_s"].mean(), 2),
        "saturated_brake_s_per_faulty_car": round(faulty["sat_brake_s"].mean(), 2),
        "faulty_detected_pct": round(100 * len(alerted) / max(len(faulty), 1), 1),
        "mean_detect_delay_s": round((alerted["alert_at"] - alerted["depart"]).mean(), 1)
        if len(alerted) else None,
        "false_alarm_pct": round(100 * normal["alert_at"].notna().mean(), 1),
        "mean_trip_faulty_s": round(done["trip_s"].mean(), 1),
        "mean_trip_all_s": round(df["trip_s"].dropna().mean(), 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="heavy", choices=ROUTES)
    ap.add_argument("--steps", type=int, default=1800)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--fault-rate", type=float, default=0.3)
    ap.add_argument("--gui", action="store_true")
    ap.add_argument("--cautious", default="full", choices=["full", "decel", "tau", "speed"],
                    help="which cautious-driving action an alert triggers")
    args = ap.parse_args()
    global CAUTIOUS
    CAUTIOUS = args.cautious
    os.makedirs("results", exist_ok=True)

    clf = joblib.load("models/fault_classifier.joblib")
    rows = []
    for pol in POLICIES:
        print(f"running {pol} ...")
        df = run(pol, args.scenario, args.steps, args.seed, args.fault_rate, clf, args.gui)
        df.to_csv(f"results/safety_{args.scenario}_{pol}_cars.csv")
        rows.append(summarise(pol, df))
        rows[-1]["cautious"] = CAUTIOUS
        rows[-1].update(collision_types(f"results/collisions_{args.scenario}_{pol}_{CAUTIOUS}.xml"))
        print({k: (float(v) if hasattr(v, "item") else v) for k, v in rows[-1].items()})

    r = pd.DataFrame(rows)
    os.makedirs("results", exist_ok=True)
    r.to_csv(f"results/safety_{args.scenario}_{CAUTIOUS}.csv", index=False)
    print("\n", r.T.to_string(header=False))

    fig, axes = plt.subplots(1, 3, figsize=(12, 3.8))
    for ax, col, title in zip(axes,
                              ["collisions_faulty", "near_miss_s_per_faulty_car",
                               "saturated_brake_s_per_faulty_car"],
                              ["Collisions (faulty cars)", "Near-miss seconds per faulty car",
                               "Flat-out braking seconds per faulty car"]):
        ax.bar(r["policy"], r[col], color=["#b04a3b", "#3b6ea8", "#6a9a4b"])
        ax.set_title(title, fontsize=10)
    plt.suptitle(f"Safety effect of fault detection ({args.scenario} traffic)")
    plt.tight_layout()
    plt.savefig(f"results/safety_{args.scenario}_{CAUTIOUS}.png", dpi=150)
    print(f"saved results/safety_{args.scenario}_{CAUTIOUS}.csv and .png")


if __name__ == "__main__":
    main()
