"""Re-score all 400 saved reports with the fixed rubric, then compare with the human sheet."""
import re, pandas as pd
from sklearn.metrics import cohen_kappa_score
SEVERITY = {"none": "OK", "brake_fade": "URGENT", "worn_pads": "HIGH", "slow_leak": "HIGH"}
FAULT_WORDS = {"brake_fade": ["fade", "overheat", "hot brake", "brake temperature"],
               "worn_pads": ["pad"],
               "slow_leak": ["leak", "losing air", "pressure drop", "pressure loss", "deflat"],
               "none": ["normal", "no fault", "no issue", "good condition", "healthy", "no action"]}
UNRELATED = {"brake_fade": [r"pad wear", r"tyre pressure", r"tire pressure", r"psi"],
             "worn_pads": [r"brake temperature", r"\u00b0c", r"\bc\b", r"psi", r"pressure"],
             "slow_leak": [r"pad wear", r"brake temperature", r"\u00b0c"],
             "none": [r"\bfade\b", r"\bleak", r"worn pad"]}
ACTION = ["avoid", "check", "replace", "inspect", "reduce", "stop", "refill", "inflate",
          "pull over", "drive", "driving", "service", "visit", "continue", "slow", "repair", "have "]

def parts(t):
    t = t.replace("*", "")
    m = re.search(r"maintenance report", t, re.I)
    alert, body = (t[:m.start()], t[m.end():]) if m else (t, "")
    alert = re.sub(r"driver alert\s*:?", "", alert, flags=re.I)      # FIX: drop the label
    return alert, body

def rubric(text, fault):
    alert, body = parts(text)
    names = any(w in text.lower() for w in FAULT_WORDS[fault])
    wrong = any(re.search(p, body.lower()) for p in UNRELATED[fault])
    return {"correct_cause": int(names and not wrong), "unrelated_evidence": int(wrong),
            "correct_severity": int(re.search(r"\b" + SEVERITY[fault] + r"\b", alert) is not None),
            "actionable": int(any(w in alert.lower() for w in ACTION))}

md = open("results/llm_reports_all.md").read().splitlines()
rows, car, pf, mod, pr, buf = [], None, None, None, None, []
def flush():
    if mod: rows.append({"car": car, "predicted_fault": pf, "model": mod, "prompt": pr, "text": "\n".join(buf).strip()})
for line in md:
    h = re.match(r"^## (\S+): true (\S+), ML says (\S+)$", line)
    w = re.match(r"^\*\*(\S+) / (v1|v2)\*\*$", line)
    if h: flush(); car, pf, mod, buf = h.group(1), h.group(3), None, []
    elif w: flush(); mod, pr, buf = w.group(1), w.group(2), []
    else: buf.append(line)
flush()
r = pd.DataFrame(rows)
r = pd.concat([r, pd.DataFrame([rubric(t, f) for t, f in zip(r.text, r.predicted_fault)])], axis=1)
r.drop(columns="text").to_csv("results/llm_rubric_fixed.csv", index=False)
print("re-scored", len(r), "reports\n")
s = r.groupby(["model", "prompt"])[["correct_cause", "unrelated_evidence", "correct_severity", "actionable"]].mean()
print((100 * s).round(1).to_string(), "\n")

h = pd.read_csv("results/llm_rating_sheet.csv")
m = h.merge(r, on=["car", "model", "prompt"], suffixes=("", "_a"))
out = ["# Human vs automatic disagreements\n"]
for hc, ac in [("human_correct_cause", "correct_cause"), ("human_correct_severity", "correct_severity"), ("human_actionable", "actionable")]:
    x, y = m[hc].astype(int), m[ac].astype(int)
    k = cohen_kappa_score(x, y) if x.nunique() > 1 and y.nunique() > 1 else float("nan")
    print(f"{ac:17s} human {x.sum()}/40  auto {y.sum()}/40  agreement {100*(x==y).mean():.1f}%  kappa {k:.2f}")
    for _, row in m[x != y].iterrows():
        out.append(f"## {ac}: human {row[hc]}, auto {row[ac]} | {row['car']} {row['model']} {row['prompt']} ({row['predicted_fault']})\n\n{row['text']}\n")
open("results/disagreements.md", "w").write("\n".join(out))
print("\nsaved results/llm_rubric_fixed.csv and results/disagreements.md")
