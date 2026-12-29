# CRT Sunshower

Listening page for songs in progress by Wrenasmir.

https://craigwrenasmir.github.io/summer-noise/

## How songs get here

`publish.py` looks through the music folder for any folder with "Final" in its name, for example `Study 01 - Final`. Each WAV or MP3 sitting directly in that folder becomes a song on the page. Take a file out of the Final folder and it leaves the page.

Once a song has a master (a file named like `Study 02 - Master.wav`), only the master is shown. Earlier mixes of that song come off the page, even if they are still in a Final folder.

A background job on the studio Mac runs the script every two minutes, so a new Final folder shows up on the page a few minutes later. To publish straight away, double-click `Publish now.command`.

The page checks for new songs each time it is opened and every few minutes while it stays open.

## Files

- `index.html` is the whole page.
- `tracks.json`, `audio/` and `art/` are written by `publish.py`. Don't edit them by hand.
- `covers/` holds finished artwork. A picture named after a song, such as `covers/movement-i.jpg`, is shown for that song in place of its drawn tile.
- `fonts/` holds Pixelify Sans, used under the SIL Open Font License (see `fonts/OFL.txt`).
