---
name: delete-a-cell
description: "Delete one cell from the Colab notebook, so it is gone with its output. Use when they ask to delete or remove a cell."
metadata:
  batiyao-asks: Delete the last cell; remove that note; get rid of the empty cell
---
1. Call list_cells. It returns each cell with a cell_id and a title.
2. Call delete_cell with the cell_id of the one cell the person means.
If it fails, tell the person why in one sentence.
