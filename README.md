# Ned's Morning Dispatch

Daily e-ink news digest for a jailbroken Kindle running KOReader.

- `digest.epub` — today's edition, served at https://nsab46.github.io/morning-dispatch/digest.epub
- `template/build.py` — builds the EPUB from `template/content.json` (`python3 template/build.py template/content.json out`)
- `template/fonts/` — Source Serif 4 and Source Sans 3 (SIL OFL 1.1, `template/OFL.txt`); Libre Caslon Display for the cover masthead image (SIL OFL 1.1, `template/OFL-caslon.txt`)
- `kindle/2-morning-dispatch.lua` — the KOReader patch on the Kindle (4:55 AM wake, download, open)

Each day the repo is replaced by a single fresh commit, so old editions are not kept.
