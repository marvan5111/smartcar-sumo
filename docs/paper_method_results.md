# Draft: Method, Experiments, Results

(Numbers come from `results/*`. Items marked [TODO] need a decision or a missing number.)

## 3. Method

### 3.1 Simulation platform
Traffic is simulated in SUMO with TraCI. We use three scenarios: **city** (free-flowing urban network), **wet** (same network, planned braking 0.7x), and **heavy** (dense traffic). The data set holds 96,629 sensor readings from 4,361 cars (city 898, wet 898, heavy 2,565).

### 3.2 Simulated sensors
SUMO provides speed and acceleration only. `sensors.py` derives four signals per car: brake temperature, pad wear, tyre pressure and tyre wear.
- Brake heating is proportional to braking energy (m·|a|·v·dt) and cools towards 25 °C with a speed-dependent coefficient.
- Pad and tyre wear accumulate with braking energy and speed; wet roads add tyre wear.
- Readings are the true state plus Gaussian noise scaled by a noise multiplier (1.0 = typical cheap sensor: sd 3 °C, 0.3 psi, 0.03 pad wear, 0.01 tyre wear).

All constants are tunable assumptions, not calibrated against hardware (see Limitations).

### 3.3 Fault model
30% of cars receive one fault:

| Fault | Effect on sensors | Effect on braking in SUMO |
|---|---|---|
| brake_fade | heat input x(1+0.8·severity) while braking | max decel falls once temperature exceeds 60 °C (floor 40%) |
| worn_pads | initial pad wear 0.6–0.95 | max decel x0.7 |
| slow_leak | pressure falls 0.02 psi/s x severity | decel x0.85 below 26 psi |

Severity (0–1) and onset time are parameters for the robustness tests. Fault counts, heavy scenario: 255 brake fade, 267 worn pads, 257 slow leak, 1,786 healthy.

### 3.4 ML models
Features per reading: speed, acceleration, the four sensor values, wet-road flag, and engineered features (pressure drop since departure, pressure drop rate, running maximum brake temperature, heat per unit braking effort). The simulator's `decel_limit` is excluded because it is computed from the fault and would leak the label.
- **Fault classifier:** random forest (200 trees, depth 14, balanced class weights), four classes. Split by car (75/25, seed 42) so no car is in both sets: 3,270 train cars, 1,091 test cars.
- **Anomaly detector:** Isolation Forest trained on healthy cars only, as a fault-vs-normal baseline.
- A car-level verdict is the majority vote over its readings.

### 3.5 Gen AI report writer
Each car gets a facts record from the classifier output and sensor values. Two writers are compared:
- **Template baseline:** fixed sentences filled with the facts.
- **LLM writer:** Llama 3.2 3B served locally with Ollama, temperature 0.2. Output has two parts: DRIVER ALERT and MAINTENANCE REPORT.

Prompt v1 gave the facts and asked for a short alert plus a 3–4 sentence report. Prompt v2 adds three constraints: the alert starts with the severity word; the model sees only the sensor facts relevant to the predicted fault; and an explicit instruction not to link other sensors to the diagnosis. [TODO: state the v1 vs v2 outcome that motivated these changes; no v1 result file is in `results/`.]

Grounding check: share of numbers in a report that also appear in the facts record. Fault-mention check: the report names the predicted fault.

## 4. Experiments

### 4.1 Detection performance
Classifier and anomaly detector evaluated on held-out cars pooled over the three scenarios.

### 4.2 Robustness conditions
The classifier is trained on clean data and tested on data generated under:

| Condition | Change |
|---|---|
| noise 0.5 / 1.0 / 2.0 | sensor noise multiplier |
| mild 0.5 / 0.25 | fault severity halved / quartered |
| late onset 60 s | fault starts 60 s after departure (readings labelled from when the fault physically starts) |
| fleet variation | healthy cars vary: older pads, slightly low tyres |
| realistic mix | noise 1.0 + severity 0.5 + onset 30 s + fleet variation |

### 4.3 Safety experiment
Heavy traffic, identical traffic and faults for three policies:
- **no_ai:** the driver is unaware of the fault and plans braking as for a healthy car, but the car can only brake as hard as the fault allows.
- **ml_alert:** the classifier runs on each car every 5 s; after 2 consecutive fault verdicts the driver is alerted and drives cautiously (plans with the true braking limit, longer headway, 20% slower; "full" mode).
- **oracle:** faulty cars drive cautiously from departure (upper bound: perfect, instant detection).

Metrics per faulty car: seconds with time-to-collision below 1.5 s (near miss), seconds at saturated braking, trip time. Also detection rate, detection delay, false-alarm rate and SUMO collision counts. 782 faulty cars. Two cautious-driving variants were tested: "full" and "decel" (braking-limit change only).

Gen AI is not in the traffic simulation: it changes how an alert is worded, which needs a human study.

## 5. Results

### 5.1 Fault detection (clean data)
Per-reading accuracy 97.8%, macro-F1 0.970; per-car majority-vote accuracy 99.3%.

| Class | Precision | Recall | F1 |
|---|---|---|---|
| none | 0.984 | 0.986 | 0.985 |
| brake_fade | 0.921 | 0.898 | 0.909 |
| worn_pads | 1.000 | 1.000 | 1.000 |
| slow_leak | 0.977 | 0.994 | 0.985 |

Isolation Forest (fault vs normal): precision 0.701, recall 0.558, F1 0.621, well below the supervised classifier. Figures: `results/confusion_matrix.png`, `results/feature_importance.png`.

### 5.2 Robustness (`results/robustness.png`)

| Condition | Reading acc. | Car acc. | Macro-F1 | F1 brake_fade | F1 slow_leak |
|---|---|---|---|---|---|
| baseline | 0.973 | 0.991 | 0.963 | 0.888 | 0.984 |
| noise 0.5 | 0.895 | 0.960 | 0.857 | 0.678 | 0.824 |
| noise 1.0 | 0.871 | 0.951 | 0.817 | 0.688 | 0.672 |
| noise 2.0 | 0.816 | 0.904 | 0.745 | 0.643 | 0.471 |
| mild 0.5 | 0.922 | 0.962 | 0.887 | 0.687 | 0.916 |
| mild 0.25 | 0.827 | 0.911 | 0.763 | 0.432 | 0.744 |
| late onset 60 s | 0.923 | 0.958 | 0.791 | 0.421 | 0.788 |
| fleet variation | 0.926 | 0.960 | 0.900 | 0.707 | 0.946 |
| **realistic mix** | **0.687** | **0.737** | **0.489** | 0.353 | 0.289 |

Car-level accuracy falls from 99.1% to 73.7% under the realistic mix. The faults fail in different ways. Brake fade suffers most from milder severity and late onset. Slow leak suffers most from noise. Worn pads stay at F1 1.0 under every single stress but drop to 0.512 in the mix. [TODO: the mechanisms (fade's heat signature overlapping with hard braking; a 0.02 psi/s drift vs 0.3 psi noise; fleet variation giving healthy cars worn pads) are my reading of the simulator code, not tested. Verify before putting them in the Discussion.]

### 5.3 Safety (heavy traffic, full-response mode; `results/safety_final.png`)

| | no_ai | ml_alert | oracle |
|---|---|---|---|
| Near-miss s per faulty car | 4.69 | 2.22 (-53%) | 1.92 |
| Saturated-braking s per faulty car | 4.25 | 2.14 (-50%) | 2.03 |
| Faulty cars detected | – | 99.2% | 100% |
| Mean detection delay (s) | – | 8.1 | 0 |
| False alarms (healthy cars) | – | 2.6% | 0% |
| Mean trip time, faulty cars (s) | 125.1 | 141.8 | 139.2 |

ML-triggered alerts halve near-miss time and flat-out braking and recover most of the oracle's benefit. The cost is about 13% longer trips for faulty cars.

**Collisions.** SUMO logged 0 collisions for no_ai. Among faulty cars it logged 15 (ML) and 6 (oracle) in full mode, and 110 and 119 in decel mode. Because the oracle also collides, we treat collision counts as a simulator artifact of how SUMO handles braking-parameter changes during a trip, not as evidence that alerts are unsafe. We use near-miss and saturated-braking time as the safety metrics. Decel mode is also less effective (near miss -14%, saturated braking -8%), so full mode is the final policy.

### 5.4 Gen AI report quality (50 cars, `results/report_eval.csv`)

| Writer | Time (s) | Words | Numbers per report | Grounded | Names fault |
|---|---|---|---|---|---|
| template | 0.0 | 43 | 6.0 | 100% | 100% |
| LLM (Llama 3.2 3B) | 0.65 | 74 | 2.3 | 99.3% | 100% |

The LLM text is about 1.7x longer, with 99.3% of its numbers traceable to the facts. All 50 evaluated cars were correctly diagnosed, so this measures wording, not the effect of a misdiagnosis. [TODO: add reasoning-error examples that the grounding check misses (correct numbers, wrong explanation) and one template vs LLM report side by side from `results/reports.md`.]

## Open items before submission
1. v1 vs v2 prompt results.
2. Safety result is from one run; repeat with several seeds.
3. Confusion matrix counts for the text (currently only the figure).
4. Verify the failure mechanisms in 5.2 with a targeted test.
