# Mixkeep

[![tests](https://github.com/wallcourt/mixkeep/actions/workflows/tests.yml/badge.svg)](https://github.com/wallcourt/mixkeep/actions/workflows/tests.yml)

**Keep your playlists as MP3s you own.** Paste a public Spotify, Apple Music or YouTube playlist link and Mixkeep turns it into tagged MP3 files (with album cover art) plus an `.m3u8` playlist that any player can open: VLC, foobar2000, Rockbox, an iPod, a car USB stick, Plex, Jellyfin, your phone. When the playlist changes, run it again and only the new songs are downloaded.

- **No accounts or API keys.** Paste a link and go.
- **Check the matches.** Songs from Spotify and Apple Music are matched to YouTube uploads. Doubtful matches are flagged with the reason. You can preview the alternatives, pick another, or paste your own link, and Mixkeep remembers your fixes.
- **Stays in sync.** New songs are added, removed ones are set aside, and files are renumbered when the playlist is reordered. Nothing you already have is downloaded again.
- **Runs on your computer.** It's a small app with a web page that only your own machine can reach. Nothing is uploaded anywhere.

> Mixkeep is an independent project. It is not affiliated with, endorsed by, or sponsored by Spotify, Apple or YouTube.

## Download the app

Get the latest version for Mac or Windows from **[Releases](https://github.com/wallcourt/mixkeep/releases/latest)**. Mac: open the `.dmg` and drag Mixkeep to Applications. Windows: unzip it and run `Mixkeep.exe`. The release page explains the one-time security prompt, which appears because the app isn't signed with a paid developer certificate yet.

The app needs nothing else installed, and it keeps its YouTube downloader up to date by itself.

## Install with Python

For Linux, or if you'd rather use the terminal. You need Python 3.10 or newer. ffmpeg is included; if you already have ffmpeg installed, Mixkeep uses yours instead.

Until Mixkeep is on PyPI, install it from a copy of this repository:

```bash
python3 -m venv .venv
.venv/bin/pip install .
```

## Use it

```bash
mixkeep
```

This opens Mixkeep in your browser. Paste a link and click **Convert**. Your music is saved to `~/Music/Mixkeep/<playlist name>/` as `01 - Artist - Title.mp3`, `02 - …`, next to a `<playlist name>.m3u8` file.

Prefer the terminal?

```bash
mixkeep "https://open.spotify.com/playlist/…"      # convert, or update if converted before
mixkeep --all                                       # update every playlist you've converted
pbpaste | mixkeep --songs - --name "Road Trip"      # Spotify playlist over 100 songs (see below)
mixkeep --help                                      # options: output folder, bitrate, parallel downloads…
```

Set `MIXKEEP_OUTPUT` (or pass `-o`) to save somewhere other than `~/Music/Mixkeep`.

## Supported links

| Service | Playlists | Albums | Songs |
|---|---|---|---|
| Spotify | ✓ (links: first 100 songs; [paste the songs](#spotify-playlists-over-100-songs) for more) | ✓ | ✓ |
| Apple Music | ✓ | ✓ | ✓ (`/song/…` or `album/…?i=…`) |
| YouTube / YouTube Music | ✓ (no limit) | ✓ (YouTube Music albums) | ✓ (single video) |

Playlists must be public (shared by link). For YouTube links, the videos are used exactly as listed. Artist and title tags are worked out from the video titles, which handles common formats like "Artist - Song (Official Video)" and "Song - Artist". Unusual titles can come out wrong. Private and deleted videos are skipped, with a note.

## Spotify playlists over 100 songs

A Spotify playlist link only gives Mixkeep the first 100 songs. To get them all, copy the songs themselves:

1. Open the playlist in the **Spotify desktop app**, click any song, and press <kbd>Ctrl</kbd>+<kbd>A</kbd> (<kbd>⌘</kbd><kbd>A</kbd> on a Mac) to select every song.
2. Press <kbd>Ctrl</kbd>+<kbd>C</kbd> (<kbd>⌘</kbd><kbd>C</kbd>). This copies a link to each song.
3. In Mixkeep, click **Spotify playlist over 100 songs? Paste its songs instead**, give the playlist a name, paste, and convert. In the terminal: save the links to a file and run `mixkeep --songs songs.txt --name "Road Trip"`, or on a Mac `pbpaste | mixkeep --songs - --name "Road Trip"`.

Each song is read from its own public Spotify page (about 500 songs in half a minute), so no account or API keys are needed. To update the playlist, paste its songs again under the same name: only new songs are downloaded. **Sync** re-checks the last pasted list without asking Spotify again. If you first converted the playlist from its link, paste under the same name and the songs you already have are reused.

## Explicit and clean versions

Many songs have both an explicit and a clean upload on YouTube. The **Versions** menu next to the bitrate chooses which one you get (`--versions` in the terminal):

- **Same as original** (default): explicit songs on Spotify or Apple Music avoid uploads labelled *Clean*, *Edited*, *Censored* or *Radio Edit*, and clean songs avoid ones labelled *Explicit*, *Uncensored* or *Dirty*.
- **Explicit when available** avoids clean-labelled uploads for every song.
- **Clean when available** searches for clean uploads first. When the original is explicit and the chosen video doesn't say it's clean, the song is flagged for review.

If the wrong version is the only good match, Mixkeep still downloads it and flags it ("Looks like the clean version") so you can pick another. This works from YouTube's video titles: an upload that doesn't say which version it is can't be told apart. The menu applies to songs downloaded from now on; fix ones you already have from the review screen. YouTube links are used exactly as given.

## Reviewing matches

When a conversion finishes, Mixkeep opens on **Needs review** if anything looks off: songs it couldn't find, or matches whose length differs from the original by more than 15 seconds or whose title or channel only loosely fits. Open a song to:

- see the video that's in your MP3 now, and up to four alternatives with their length compared to the original;
- **Preview** any of them right in the page;
- **Use this** to re-download from a different video (your current MP3 is kept if that fails);
- **Looks right** to dismiss the flag;
- search YouTube yourself, or paste any YouTube or YouTube Music link.

Fixes are saved in the playlist folder (`.mixkeep.json`), so later syncs reuse them, even if you delete the MP3s. Any song can be changed from **All tracks**, flagged or not.

## Keeping playlists in sync

Converting a playlist you've converted before updates it:

- **New songs** are downloaded and marked *New*.
- **Removed songs** are moved to a `Removed from playlist/` subfolder, or deleted if you tick that option (`--delete-removed` in the terminal).
- **Reordered playlists** keep their files: MP3s are renamed so the numbers and track-number tags match the new order.
- **Songs added back** are restored from `Removed from playlist/` instead of downloaded again.
- **Renamed playlists** keep their folder, which is renamed to match.
- **Songs that failed** last time are retried.
- **Songs downloaded before covers were added** (before 0.3.0) get their album, year and cover added, without downloading them again.

The web page lists everything you've converted under **Your playlists**, with **Sync** and **Sync all** buttons. To sync automatically, schedule `mixkeep --all`, for example every morning at 8 with `crontab -e` (adjust the path to where `mixkeep` is installed):

```
0 8 * * * /path/to/mixkeep --all >> ~/Music/Mixkeep/sync.log 2>&1
```

## Limitations

- **Spotify playlist links stop at 100 songs.** That's all Spotify shares publicly. Mixkeep warns when a playlist hits the limit and you can [paste the songs](#spotify-playlists-over-100-songs) instead, but a pasted playlist only updates when you paste it again. Apple Music may cut off very long playlists too; Mixkeep checks the song count Apple reports and warns if any are missing.
- **Private playlists can't be read.**
- **Matching is good but not perfect.** In testing it matched 50 of 50 songs on a current Top Hits playlist (both Spotify and Apple Music) and 13 of 13 on a full album. Obscure songs can still pick the wrong upload, and not every wrong pick gets flagged. Every song links to its video so you can spot-check.
- **Sound quality is capped by YouTube** (roughly 128–160 kbps). Choosing 320 kbps makes bigger files, not better-sounding ones.
- **YouTube changes often.** Mixkeep keeps yt-dlp, the library that does the downloading, up to date by itself: once a day at most, it checks for a new release when you start it. Turn this off with `--no-update` or `MIXKEEP_NO_UPDATE=1`. If downloads still fail, update Mixkeep itself.

## Legal

Mixkeep is meant for personal use with music you have the right to copy. Downloading from YouTube may break YouTube's Terms of Service, and copyright law differs between countries. You're responsible for how you use it. Please don't run Mixkeep as a public website or service.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m unittest discover tests      # offline: the music services are faked
```

| Step | Module | Notes |
|---|---|---|
| Read the track list | `mixkeep/sources.py` → `spotify.py`, `applemusic.py`, `ytplaylist.py`, `tracklist.py` (pasted Spotify songs) | Recognises the link and reads it without API keys. Spotify: the public embed page (its official API only returns playlists the signed-in user owns). Apple Music: JSON embedded in the public page. YouTube: yt-dlp. |
| Find the song on YouTube | `mixkeep/youtube.py` | Scores up to 8 search results on duration (the strongest signal), channel, title and artist words, with penalties for live, cover, remix, sped-up and alternate-edition uploads. Tries other search wordings when YouTube returns nothing. |
| Download and convert | `mixkeep/youtube.py` | yt-dlp best audio → ffmpeg → MP3, then ID3 tags with mutagen. |
| Album, year and cover | `mixkeep/spotify.py`, `mixkeep/artwork.py` | Spotify playlist songs: one paced lookup of each song's public page (its link-preview tags name the album). Albums, Apple Music and YouTube already include them; YouTube thumbnails are cropped square with ffmpeg. A missing cover never fails a song. |
| Sync | `mixkeep/converter.py` | Compares the playlist with the folder's `.mixkeep.json` (songs are tracked by the service's ID, not the file name), renames and moves files, then downloads what's missing, 3 at a time. Shared by the terminal and web versions. |
| Web UI | `mixkeep/web.py`, `mixkeep/templates/index.html` | Flask, bound to 127.0.0.1 only. |
| Startup | `mixkeep/launcher.py`, `mixkeep/updater.py` | Updates yt-dlp (daily at most) before it's imported, then runs the CLI. pip installs upgrade with pip; the desktop app downloads the new yt-dlp from PyPI, checks its SHA-256 and loads it in place of the bundled copy, falling back to the bundled one if it fails. |
| Helper programs | `mixkeep/tools.py` | Finds ffmpeg and Deno (the JavaScript runtime YouTube's challenges need) for pip installs and the desktop app. |
| Desktop app | `mixkeep/desktop.py`, `packaging/` | The web UI in a native window (pywebview), built with PyInstaller by `.github/workflows/release.yml`. `--selftest` checks a build. Pushing a `v*` tag publishes a release. |

To build the desktop app locally: `pip install -e ".[build]" && python packaging/notices.py && pyinstaller packaging/mixkeep.spec`.

Tests run on Linux, macOS and Windows with Python 3.10 and 3.14 on every push, plus weekly against the newest yt-dlp.

## License

Mixkeep's code is [MIT](LICENSE) licensed. The ffmpeg binary installed alongside it (through the `imageio-ffmpeg` package) is a separate program under the GPL. The desktop app bundles FFmpeg and mutagen, both GPL, so the app as a whole is distributed under the GNU GPL v2 or later. Its `THIRD-PARTY-NOTICES.txt` lists every bundled component, with source links.
