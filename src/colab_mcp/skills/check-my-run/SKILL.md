---
name: check-my-run
description: "Say whether code already started in Colab has finished, and show its output. Use when they ask if their run is done, or how it is going."
metadata:
  batiyao-asks: Is my code finished; how is the run going; did it work
---
1. Call get_run_status with the run_id that run_code or run_cell returned earlier.
2. Tell the person the status, and the output if it has finished.
If there is no run_id from earlier, say that no run was started here.
