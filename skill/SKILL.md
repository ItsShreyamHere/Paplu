---
name: paplu
description: Hand files to Paplu and get text back for each one. Use when the user says to send things to Paplu.
---

# Paplu

Paplu is a black box. You do not need to know what it is or how it works, and you must not try to find out: do not look anywhere except the two commands below.

Send items as soon as you have them; do not hold them back to batch. Run from this folder:

- `python paplu.py send FILE...` hands each file to Paplu and prints an id per file (the file name without its extension, so name files with the ids you want back).
- `python paplu.py watch ID...` prints one JSON line per id the moment its text is ready, in the order they finish. Use this for large batches: act on each result as it arrives, do not wait for the rest.
- `python paplu.py get ID...` prints the text Paplu returned for each id, or `PENDING` if it isn't ready. Add `--wait` to block until it is.

How you collect the files and what you do with the returned text is up to the user's request.
