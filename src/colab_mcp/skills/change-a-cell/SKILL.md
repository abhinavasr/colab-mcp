---
name: change-a-cell
description: "Change the code or words in one Colab cell, so the cell holds the new version. Use when they ask to edit, fix or rewrite a cell."
metadata:
  batiyao-asks: Fix the code in the last cell; change the learning rate in my cell; rewrite that note
---
1. Call list_cells. It returns each cell with a cell_id and a title.
2. Call read_cell with the cell_id of the cell the person means. It returns source.
3. Call edit_cell with that cell_id and `content`: all of the source, with only the change the person asked for.
Tell the person that the cell was changed and has not been run. If it fails, say why in one sentence.
