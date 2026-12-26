---
name: run-some-code
description: "Write new Python code, run it in the person's Colab notebook and show the result. Use when they ask to run code, calculate something, or draw a chart in Colab."
metadata:
  batiyao-asks: Run this code in Colab; plot a sine wave in my notebook; work this out with Python
  batiyao-takes: from a few seconds to several minutes
---
1. Call run_code with `code`: complete Python that does what the person asked and prints the result. If they gave code, send it unchanged. It returns a run_id.
2. Call get_run_status with that run_id until status is succeeded or failed. The result is in output, and charts come as pictures.
If it fails, tell the person the message in one sentence. Don't run it again unless they ask. If no notebook is connected, say that a notebook must be opened first.
