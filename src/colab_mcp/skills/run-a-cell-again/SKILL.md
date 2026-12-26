---
name: run-a-cell-again
description: "Run a code cell that is already in the Colab notebook and show its new result. Use when they ask to run or rerun a cell they already have."
metadata:
  batiyao-asks: Run the last cell again; rerun my training cell; run the second cell
  batiyao-takes: from a few seconds to several minutes
---
1. Call list_cells. It returns each cell with a cell_id, a title and a type.
2. Call run_cell with the cell_id of the code cell the person means. It returns a run_id.
3. Call get_run_status with that run_id until status is succeeded or failed. The result is in output.
If it fails, tell the person the message in one sentence. Don't run it again unless they ask.
