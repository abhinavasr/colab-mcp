---
name: add-code-only
description: "Put Python code in the Colab notebook and leave it there without running it. Use when they ask to add or save code but not run it."
metadata:
  batiyao-asks: Add this code but don't run it; put this function in my notebook; save this code for later
---
1. Call add_code_cell with `code`: the complete Python the person gave or asked for. It returns a cell_id.
2. Tell the person that the code was added and has not been run.
If it fails, tell the person why in one sentence. Don't add it again unless they ask.
