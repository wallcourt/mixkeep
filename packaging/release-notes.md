## What's new

- **Album covers.** Every MP3 now has its album cover, album name and year, so it looks right in Apple Music, Finder, phones and car stereos. Songs you already have get theirs the next time you sync, without downloading them again.
- **Explicit or clean versions.** A new **Versions** menu next to the bitrate chooses which version of a song you get: the same as the original on Spotify or Apple Music (default), explicit when available, or clean when available. If the wrong version is the only match, the song is flagged for review so you can pick another.
- **YouTube Mix links work.** A song opened from a YouTube Mix (a link with `&list=RD…`) used to fail with "This playlist type is unviewable". Now Mixkeep downloads the song.

## Download

| Your computer | File |
|---|---|
| Mac with Apple silicon (M1 or newer) | `Mixkeep-…-macOS-AppleSilicon.dmg` |
| Mac with an Intel processor | `Mixkeep-…-macOS-Intel.dmg` |
| Windows 10 or 11 (64-bit) | `Mixkeep-…-Windows.zip` |

Not sure which Mac you have? Apple menu → About This Mac: "Chip: Apple M…" means Apple silicon.

## First launch

Mixkeep isn't signed with a paid Apple or Microsoft developer certificate yet, so your computer will warn you the first time:

- **Mac:** open the `.dmg` and drag Mixkeep to Applications. Open it once; macOS says it can't verify the app. Click **Done**, then go to **System Settings → Privacy & Security**, scroll down and click **Open Anyway** next to the Mixkeep message. You only need to do this once.
- **Windows:** unzip the folder anywhere (for example, into Documents) and double-click `Mixkeep.exe` inside it. If SmartScreen says "Windows protected your PC", click **More info → Run anyway**.

Music is saved to `Music/Mixkeep` in your home folder. Click **Change…** in the app to pick a different folder.

Mixkeep keeps its YouTube downloader (yt-dlp) up to date by itself, so there's no need to download a new version every time YouTube changes something.

## Good to know

- For personal use with music you have the right to copy. Downloading from YouTube may break YouTube's Terms of Service.
- Mixkeep is not affiliated with Spotify, Apple or YouTube.
- The app bundles FFmpeg and other open-source components. See `THIRD-PARTY-NOTICES.txt` inside the app for their licenses and source code links.
