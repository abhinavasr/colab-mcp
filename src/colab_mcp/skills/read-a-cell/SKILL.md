---
name: read-a-cell
description: "Show everything in one Colab cell: its code or words, and its last output. Use when they ask to read or open a cell or see what it printed."
metadata:
  batiyao-asks: Show me the code in the first cell; what did that cell print; read the last cell
---
1. Call list_cells. It returns each cell with a cell_id and a title.
2. Call read_cell with the cell_id of the cell the person means. It returns source and output.
If it fails, tell the person why in one sentence.
