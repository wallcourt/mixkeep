## What's new

- **Spotify playlists over 100 songs.** A Spotify playlist link only gives Mixkeep the first 100 songs. Now you can copy every song from the Spotify desktop app instead: open the playlist, click any song, press ⌘A then ⌘C (Ctrl+A, Ctrl+C on Windows), and paste them into Mixkeep under **"Spotify playlist over 100 songs? Paste its songs instead"**. Mixkeep remembers the list, so **Sync** works later; paste again under the same name to pick up changes.
- **Long runs survive YouTube's "confirm you're not a bot".** After a few hundred downloads YouTube can block your network for a while. Mixkeep now pauses and tries again instead of failing every remaining song. If the block lasts half an hour, it stops, keeps everything downloaded so far, and asks you to sync again later.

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
