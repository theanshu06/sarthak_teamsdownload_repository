# Teams recording downloader

Two scripts for pulling Microsoft Teams meeting recordings out of OneDrive and
filing them as numbered lecture videos.

Teams stores a meeting recording in the organiser's OneDrive, under
`Recordings`. `download_teams_recording.py` signs in with Microsoft Graph and
downloads them; `organize_recordings.py` sorts what you downloaded into one
folder per daily session and renames each file `Video Lecture N - YYYY-MM-DD`.

## Setup

```
pip install msal requests
```

`organize_recordings.py` also needs **ffprobe** (part of
[ffmpeg](https://ffmpeg.org/download.html)) on your PATH to read video
lengths. Without it the length check is skipped and everything is kept.

On Windows, run the downloader with UTF-8 output or its progress characters
crash a cp1252 console:

```
set PYTHONIOENCODING=utf-8
```

## Downloading

```
python download_teams_recording.py --list
python download_teams_recording.py --latest --out "C:\path\to\recordings"
python download_teams_recording.py --name "WMS"  --out "C:\path\to\recordings"
python download_teams_recording.py --all         --out "C:\path\to\recordings"
python download_teams_recording.py --url "https://....sharepoint.com/:v:/g/personal/..."
```

Sign-in is by **device code**: the script prints a short code, you open
<https://login.microsoft.com/device>, enter it, and approve the app. There is
no way to pass a username and password — Entra ID blocks that for this client.

The sign-in is then cached in `~/.teams_recording_token_cache.json` and reused
for roughly 90 days. `--logout` deletes it. **That file holds a refresh token
for the account — delete it when working on a shared machine.**

Interrupted downloads resume: a partial file is kept as `.part` and continues
where it stopped when you run the script again.

### Permissions

By default the script asks for `Files.Read`, which a user can usually consent
to themselves and which covers your own OneDrive. `Files.Read.All` — needed to
open a sharing link to **someone else's** recording — requires an administrator
to approve it in most tenants. If your organisation allows it:

```
python download_teams_recording.py --scope Files.Read.All --url "https://..."
```

If sign-in says *"Need admin approval"*, your tenant has blocked the app. Ask
IT to approve **Microsoft Graph Command Line Tools**
(`14d82eec-204b-4c2f-b7e8-296a70dab67e`), or register your own app in Entra ID
as a public client and pass it with `--client-id`.

## Organising

```
python organize_recordings.py "C:\path\to\recordings"
python organize_recordings.py "C:\path\to\recordings" --dry-run
```

Recordings are placed by their start time, which is read from the UTC stamp in
the Teams filename and converted to IST:

| Start (IST) | Folder |
|---|---|
| before 2 PM | `Session 1 - 12 PM` |
| 2 PM or later | `Session 2 - 3 PM` |

Within each folder, files are sorted oldest-first and renamed
`Video Lecture 1 - 2026-11-18.mp4`, `Video Lecture 2 - ...` and so on. Keeping
the date in the name means Explorer sorts them correctly and the numbering can
be rebuilt later.

Anything shorter than five minutes is treated as a class that never took place
and moved to `Not held`, out of the numbering. **Nothing is ever deleted.**

```
--min-minutes 10   raise the cutoff
--keep-short       keep every recording, however short
```

Re-running is safe and is the intended workflow: download new recordings into
the same root folder, run the script, and it renumbers everything by date, so a
lecture that arrives late still lands in the right place.

### Adjusting it for other schedules

Both session times live at the top of `organize_recordings.py`:

- `SPLIT_HOUR` — the IST hour dividing the two sessions (default `14`)
- `SESSIONS` — the folder names
- `IST` — the offset applied to the UTC timestamp in the filename

For a single daily session, set `SPLIT_HOUR` to `24` so everything lands in
session 1.

## Limitations

The length check tells you a recording is empty. It cannot tell you **who
attended** — that lives in the Teams attendance report
(`/me/onlineMeetings/{id}/attendanceReports`), which needs the admin-consented
`OnlineMeetingArtifact.Read.All` permission and a way to map each OneDrive file
back to its meeting. Neither script attempts it.

A recording whose download is blocked by organisation policy has no download
URL; the script reports that file and carries on with the rest.
