---
name: open-my-notebook
description: "Open a Colab notebook on the person's computer and connect to it, ready for code. Use when they ask to open Colab, start a notebook or connect to it."
metadata:
  batiyao-asks: Open Colab; start a new notebook; connect to my notebook
  batiyao-takes: under a minute
---
1. Call open_notebook.
2. Call get_connection_status until status is connected.
If it is still waiting after a minute, tell the person to look at the browser on their computer and allow the connection there.
