---
name: add-a-note
description: "Write a text note at the end of the Colab notebook. Use when they ask to add a note, a heading or an explanation to it."
metadata:
  batiyao-asks: Add a note to my notebook; write a heading in Colab; put an explanation at the end
---
1. Call add_text_cell with `text`: the note, in the person's words. It returns a cell_id.
If it fails, tell the person why in one sentence. Don't add it again unless they ask.
