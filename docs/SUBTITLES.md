# Subtitles

How the server makes subtitles, and what to watch when changing it. The code in `src/media_server/`: `media_info.py` (what a film holds),
`sidecars.py` (files beside it), `webvtt.py` (text), `subtitle_pictures.py` (pictures), `subtitle_jobs.py` (the background work). What is
ready lies in `runtime/subtitles`.

Subtitles that come too early or too late are moved on the page, half a second at a press, and the server keeps by how much for the film, the track
and the account (`SubtitleShifts.php`). Text is then asked for from that much earlier or later in the film (`shiftedStart` in
`viewer/addresses.ts`), so the line on screen at the start of a stream is there as well; pictures only follow a moved clock. Subtitles that run away
more and more need another frame rate, and this does not help them.

## Where they come from

- **Text inside a film or beside it** is turned into WebVTT. A file beside the film has to be an ordinary file: a link is skipped,
  because FFmpeg would follow it anywhere.
- **Pictures** (PGS, VobSub, DVB) are drawn into PNG files with a list of times, and the player lays them over the film.
- **`.sub`** is taken only when it is MicroDVD text. It counts in frames, so the film's rate is part of the name of the finished file.

A film played as it is has the text files that lie beside it as well (`viewer/beside.ts`), in the browser's own player: a ticket with the purpose
`subs` opens those and nothing else, and no film is converted for them. Subtitles inside the film, and pictures, need compatibility mode, because
they would have to be read out of the whole film.

## Rules

- **A film is read once, not once per track.** Several picture tracks are copied, not decoded, into small working files and drawn from
  there. Decoding them all together does not work: FFmpeg gives each track its neighbours' pictures. Several text tracks go through one
  run with several outputs.
- **Transport and program streams** (`.m2ts`, `.ts`, `.mts`, `.vob`, `.mpg`) need the picture in the same run, because it sets where time
  begins. A subtitle track on its own comes out too early.
- **Subtitles from 4K discs** keep their author's size, and the player scales them.
- **Encoding:** a track inside a file should be UTF-8. When every tenth line or more is not, it is read again as CP1250. One damaged line
  changes nothing.
- **An empty track and a failed one are remembered,** so that asking again does not read the film anew: an empty one for good, a failed one
  for 15 minutes.
- **A changed result needs a new version number** (`WEBVTT_VERSION` and the keys in `subtitle_pictures.py`), or the old files stay. Until the
  new ones are ready, viewers get the old.

## Preparing them in the background

In the panel, the “Subtitles” tab. One film is read while another is drawn, at low priority and with a limit of their own, so a viewer never
waits for it. Progress is saved every 25 films, and after a restart the next run goes on from there. A viewer who asks for a track that is
being drawn just then waits for that drawing.

Every failure is one line in `logs/media-server.jsonl` (`subtitle_cache_failure`): `missing` (the file is gone), `probe_failed` (FFmpeg could
not describe the film), `failed` (a track, with the reason) or `error`. The panel shows the last ten.

On Windows the scheduled task gives the service a low disk priority. Short questions about a film somebody is waiting for go back to the
usual one (`priority.py`).
