"""Simulated brake and tyre sensors for one vehicle.

SUMO gives speed and acceleration only. This module turns them into
brake temperature, pad wear, tyre pressure and tyre wear so the ML part
has realistic data. All values are SIMULATED (state this in your paper).

Options for the Step 4 robustness tests (defaults = original Step 1 data):
  severity   1.0 = full fault, 0.5 = half-strength (milder, harder to detect)
  onset      seconds after departure before brake fade / leak starts (0 = at once)
  noise      sensor noise multiplier (0 = clean, 1 = typical cheap sensor)
  fleet_var  True = normal cars also vary (older pads, slightly low tyres)
"""
import random

FAULTS = ["none", "brake_fade", "worn_pads", "slow_leak"]

AMBIENT_C = 25.0
MASS_KG = 1500.0
NOMINAL_DECEL = 4.5


class VehicleHealth:
    def __init__(self, fault="none", wet_road=False, seed=None,
                 severity=1.0, onset=0, noise=0.0, fleet_var=False):
        self.rng = random.Random(seed)
        self.fault = fault
        self.wet_road = wet_road
        self.severity = severity
        self.onset = onset
        self.noise = noise
        self.age = 0.0                    # seconds since departure
        self.brake_temp = AMBIENT_C       # deg C
        self.pad_wear = 0.0               # 0 (new) .. 1 (worn out)
        self.tyre_pressure = 32.0         # psi
        self.tyre_wear = 0.0              # 0 (new) .. 1 (worn out)
        if fleet_var:
            self.pad_wear = self.rng.uniform(0.0, 0.5)
            self.tyre_pressure = self.rng.uniform(30.5, 33.0)
            self.tyre_wear = self.rng.uniform(0.0, 0.4)
        if fault == "worn_pads":
            base = self.pad_wear
            self.pad_wear = base + (self.rng.uniform(0.6, 0.95) - base) * severity

    def active(self):
        return self.age >= self.onset

    def step(self, speed, accel, dt=1.0):
        """Update health from SUMO speed (m/s) and accel (m/s^2)."""
        self.age += dt
        # Brake heating: only when decelerating
        if accel < -0.3:
            energy = MASS_KG * abs(accel) * speed * dt   # joules
            heat = 1.0
            if self.fault == "brake_fade" and self.active():
                heat = 1.0 + 0.8 * self.severity
            self.brake_temp += heat * energy / 3500.0
            self.pad_wear += energy / 4.0e8
        # Cooling (more airflow at speed)
        cool = 0.01 + 0.002 * speed
        self.brake_temp -= cool * (self.brake_temp - AMBIENT_C) * dt
        self.brake_temp += self.rng.gauss(0, 0.3)

        # Tyres
        grip_load = abs(accel) * speed
        self.tyre_wear += (grip_load * 2e-6 + speed * 1e-7) * dt
        if self.wet_road:
            self.tyre_wear += 5e-7 * dt
        if self.fault == "slow_leak" and self.active():
            self.tyre_pressure -= 0.02 * self.severity * dt
        self.tyre_pressure += (self.brake_temp - AMBIENT_C) * 1e-5 * dt
        self.tyre_pressure += self.rng.gauss(0, 0.01)

        self.pad_wear = min(self.pad_wear, 1.0)
        self.tyre_wear = min(self.tyre_wear, 1.0)

    def effective_decel(self, nominal=NOMINAL_DECEL):
        """Max braking (m/s^2) the car can really achieve after faults."""
        d = nominal
        if self.wet_road:
            d *= 0.7
        if self.fault == "brake_fade" and self.brake_temp > 60:
            d *= max(0.4, 1.0 - (self.brake_temp - 60) / 100.0)
        if self.fault == "worn_pads" or self.pad_wear > 0.8:
            d *= 0.7
        if self.tyre_pressure < 26:
            d *= 0.85
        return max(d, 1.0)

    def reading(self):
        """What the sensors report: true value plus sensor noise."""
        n = self.noise
        g = self.rng.gauss
        return {
            "brake_temp": round(self.brake_temp + g(0, 3.0 * n), 2),
            "pad_wear": round(min(max(self.pad_wear + g(0, 0.03 * n), 0), 1), 4),
            "tyre_pressure": round(self.tyre_pressure + g(0, 0.3 * n), 3),
            "tyre_wear": round(min(max(self.tyre_wear + g(0, 0.01 * n), 0), 1), 5),
        }


if __name__ == "__main__":
    # quick self-test without SUMO: repeated hard stops from 14 m/s
    for f in FAULTS:
        h = VehicleHealth(fault=f, seed=1)
        for t in range(600):
            phase = t % 20
            if phase < 4:
                h.step(14 - 3.5 * phase, -3.5)   # hard braking
            else:
                h.step(12, 0.0)
        print(f"{f:11s}", h.reading(), "decel", round(h.effective_decel(), 2))
