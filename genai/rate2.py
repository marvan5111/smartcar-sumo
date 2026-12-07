"""Rate LLM reports in the terminal. Saves after every report, so you can stop and resume."""
import pandas as pd, textwrap, os
P = "results/llm_rating_sheet_rater2.csv"
s = pd.read_csv(P, dtype=str).fillna("")
SEV = {"brake_fade": "URGENT", "worn_pads": "HIGH", "slow_leak": "HIGH", "none": "OK"}
Q = [("human_correct_cause", "Names the right fault AND blames no unrelated sensor?"),
     ("human_correct_severity", "Driver alert uses the right severity word?"),
     ("human_actionable", "Driver alert tells the driver what to do?")]
todo = [i for i in s.index if any(s.at[i, c] == "" for c, _ in Q)]
for n, i in enumerate(todo, 1):
    os.system("clear")
    f = s.at[i, "predicted_fault"]
    print(f"Report {len(s) - len(todo) + n} of {len(s)}   diagnosed fault: {f}   expected severity: {SEV[f]}\n")
    for line in s.at[i, "text"].splitlines():
        print(textwrap.fill(line, 100) if line.strip() else "")
    print()
    for c, q in Q:
        a = ""
        while a not in ("1", "0"):
            a = input(f"{q}  [1 = yes, 0 = no]: ").strip()
        s.at[i, c] = a
    s.to_csv(P, index=False)
print("All", len(s), "reports rated and saved.")
