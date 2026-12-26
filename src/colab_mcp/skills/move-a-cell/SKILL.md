---
name: move-a-cell
description: "Move one Colab cell to another place, so the notebook is in the order they want. Use when they ask to move or reorder a cell."
metadata:
  batiyao-asks: Move this cell to the top; put the imports first; reorder my cells
---
1. Call list_cells. It returns each cell with a cell_id, a title and a position.
2. Call move_cell with the cell_id of the cell the person means and `position`: its new place, where 1 is the top.
If it fails, tell the person why in one sentence.
