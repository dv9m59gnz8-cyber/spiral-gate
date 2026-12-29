---
name: ledger
description: Show when the goals of one or more projects changed, whose idea each change was, and whether the user agreed. Use when the user asks for the goal ledger, an overview of goal changes, or changes that nobody agreed to.
---

# The goal ledger

1. Ask which project folders to include if the user has not said so. The default is the present project.
2. Run `python3 <plugin folder>/tools/ledger.py <output folder> <project folder> [<project folder> ...]`. The plugin folder is two levels above the folder of this file. Use an output folder outside the projects, so that the ledger is not committed by accident.
3. Tell the user where `ledger.html` is, and name the changes without a recorded agreement first.
4. Report only what the files say. Do not guess who made a change.
