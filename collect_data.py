"""Run SUMO through TraCI, attach simulated sensors to each vehicle and log a CSV.

Usage:
    python3 collect_data.py --scenario city
    python3 collect_data.py --scenario wet --gui
    # Step 4 test conditions:
    python3 collect_data.py --scenario city --noise 1 --out data_exp/noise1
Output: <out>/<scenario>.csv  (one row per vehicle every --log-every steps)
"""
import argparse
import csv
import os
import random
import sys

if "SUMO_HOME" in os.environ:
    sys.path.append(os.path.join(os.environ["SUMO_HOME"], "tools"))
import traci  # noqa: E402

from sensors import FAULTS, VehicleHealth  # noqa: E402

SCENARIOS = {
    # name: (wet_road, route file)
    "city": (False, "sumo/city.rou.xml"),
    "wet": (True, "sumo/city.rou.xml"),
    "heavy": (False, "sumo/heavy.rou.xml"),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="city", choices=SCENARIOS)
    ap.add_argument("--steps", type=int, default=1800)
    ap.add_argument("--fault-rate", type=float, default=0.3,
                    help="share of vehicles that get a random fault")
    ap.add_argument("--log-every", type=int, default=5)
    ap.add_argument("--gui", action="store_true")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="data", help="output folder")
    ap.add_argument("--severity", type=float, default=1.0)
    ap.add_argument("--onset", type=float, default=0)
    ap.add_argument("--noise", type=float, default=0.0)
    ap.add_argument("--fleet-var", action="store_true")
    args = ap.parse_args()

    random.seed(args.seed)
    wet, routes = SCENARIOS[args.scenario]
    binary = "sumo-gui" if args.gui else "sumo"
    traci.start([binary, "-n", "sumo/grid.net.xml", "-r", routes,
                 "--seed", str(args.seed), "--no-warnings", "true",
                 "--no-step-log", "true"])

    os.makedirs(args.out, exist_ok=True)
    out_path = os.path.join(args.out, f"{args.scenario}.csv")
    fields = ["time", "veh_id", "scenario", "speed", "accel", "brake_temp",
              "pad_wear", "tyre_pressure", "tyre_wear", "decel_limit",
              "fault", "fault_active", "min_gap"]
    health = {}

    with open(out_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for step in range(args.steps):
            traci.simulationStep()
            for vid in traci.simulation.getDepartedIDList():
                fault = (random.choice(FAULTS[1:])
                         if random.random() < args.fault_rate else "none")
                health[vid] = VehicleHealth(fault, wet, seed=hash(vid) % 10**6,
                                            severity=args.severity, onset=args.onset,
                                            noise=args.noise, fleet_var=args.fleet_var)
            for vid in traci.simulation.getArrivedIDList():
                health.pop(vid, None)

            for vid, h in health.items():
                speed = traci.vehicle.getSpeed(vid)
                accel = traci.vehicle.getAcceleration(vid)
                h.step(speed, accel)
                limit = h.effective_decel()
                traci.vehicle.setDecel(vid, limit)   # fault changes real behaviour
                if step % args.log_every == 0:
                    leader = traci.vehicle.getLeader(vid)
                    row = {"time": step, "veh_id": vid, "scenario": args.scenario,
                           "speed": round(speed, 2), "accel": round(accel, 2),
                           "decel_limit": round(limit, 2), "fault": h.fault,
                           "fault_active": h.fault if (h.fault == "worn_pads" or h.active())
                           else "none",
                           "min_gap": round(leader[1], 2) if leader else ""}
                    row.update(h.reading())
                    w.writerow(row)
    traci.close()
    print(f"saved {out_path}")


if __name__ == "__main__":
    main()
