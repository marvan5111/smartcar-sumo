# Simulation-Based Fault Detection and Generative AI Health Reporting for Vehicle Brakes and Tyres Using SUMO

Code for the paper of the same title. SUMO traffic is combined with a simulated brake and
tyre health model, ML fault diagnosis, and local LLM reports (Llama 3.2 3B, Qwen 2.5 3B).

All sensor values are **simulated** from SUMO speed and acceleration, with time and
temperature scaled so faults develop within short city trips (see paper, Section 3.2).

## Requirements

- Ubuntu with SUMO 1.25 (`sudo apt install sumo sumo-tools`) and `export SUMO_HOME=/usr/share/sumo`
- Python 3.10+ and the packages in `requirements.txt` (`pip install -r requirements.txt`)
- Ollama with the two models, for the Gen AI steps:
  `ollama pull llama3.2:3b` and `ollama pull qwen2.5:3b`

Tested on Intel Core i7-14700, NVIDIA RTX 4070, 14 GiB RAM, Ubuntu 26.04 LTS.

## Folder layout

| Path | Contents |
| --- | --- |
| `sensors.py` | Simulated brake/tyre health model and fault injection |
| `collect_data.py` | Runs SUMO through TraCI and logs sensor readings to CSV |
| `setup_sumo.sh` | Builds the 6 x 6 grid network and the traffic routes |
| `ml/train.py` | Random-forest fault classifier and Isolation Forest |
| `experiments/robustness.py` | Nine harder sensing conditions |
| `experiments/baselines.py` | 30 s window features and gradient boosting |
| `experiments/safety.py` | No AI vs ML alert vs oracle in heavy traffic |
| `genai/report.py` | Report writer, prompt v2 (fault-relevant facts only) |
| `genai/report_v1.py` | Report writer, prompt v1 (all sensor facts) |
| `genai/evaluate_llm.py` | 400 reports: two models x two prompts, rubric scores |
| `genai/rescore.py` | Re-scores saved reports and compares with human ratings |
| `genai/rate.py` | Terminal tool for human rating of reports |
| `results/` | Tables, figures and reports produced by the steps below |

## Reproduce the paper, in order

```bash
bash setup_sumo.sh                                   # network and routes
for s in city wet heavy; do python3 collect_data.py --scenario $s; done
python3 ml/train.py                                  # Section 5.1, Tables 3, Figs 2-4
python3 experiments/robustness.py                    # Section 5.2, Table 4, Fig 5
python3 experiments/baselines.py                     # Section 5.3, Table 5, Fig 6
python3 genai/report.py --cars 100                   # Section 5.4, Table 6 (prompt v2)
python3 genai/report_v1.py --cars 100                #                       (prompt v1)
python3 genai/evaluate_llm.py                        # Section 5.4, Table 7
python3 genai/rate.py                                # human rating of 40 reports
python3 genai/rescore.py                             # human vs automatic agreement
python3 experiments/safety.py --cautious full        # Section 5.5, Table 8
```

All runs use fixed random seeds (42 for SUMO and the data split).

## Notes

- The late-onset condition uses a 60 s onset and the realistic mix a 30 s onset, because
  trips last about 125 s; longer onsets produce no active faults.
- Collision counts from `safety.py` are recorded but not used as a safety metric: SUMO
  reports artificial collisions when braking parameters change mid-trip (paper, Section 7).
- An early version of the rubric scored every alert as actionable because the label
  "DRIVER ALERT" contains "drive". `evaluate_llm.py` and `rescore.py` include the fix.
