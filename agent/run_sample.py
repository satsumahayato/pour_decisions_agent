"""Run the agent once on agent/sample_intake.json and save the plan to agent/sample_plan.json.

    uv run python -m agent.run_sample

If the agent asks follow-up questions, this script answers them with a canned
reply so the run finishes without a person.
"""

import json
import time
from pathlib import Path

from agent.server import run_agent

HERE = Path(__file__).parent
intake = json.loads((HERE / "sample_intake.json").read_text())
history: list[dict] = []

start = time.time()
for _ in range(3):
    result = run_agent(intake, history=history)
    if result.get("type") != "follow_up":
        break
    print("\nAgent asked:", *[q["question"] for q in result["questions"]], sep="\n  - ")
    for q in result["questions"]:
        history.append({"id": q["id"], "question": q["question"], "answer": (
            "Not sure; please make a reasonable assumption for a new full-service restaurant "
            "serving beer, wine and liquor, and say what you assumed.")})

(HERE / "sample_plan.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
print(f"\nSaved agent/sample_plan.json ({time.time() - start:.0f}s)")
print(json.dumps(result, indent=2, ensure_ascii=False))
