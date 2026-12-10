# SpotM3U

A lightweight, self-hosted web app for searching public Spotify playlists and exporting them as **Extended M3U (`.m3u`)** files — with **no Spotify account, no OAuth setup, and no API key**.

Built for self-hosted music libraries where you want clean studio tracklists from Spotify's community playlist database (without pulling long YouTube DJ mixes or AI-generated uploads), ready to import into tools like [Aurral](https://github.com/lklynet/aurral), [Navidrome](https://github.com/navidrome/navidrome), [Jellyfin](https://github.com/jellyfin/jellyfin), or [Plex](https://www.plex.tv/).

![SpotM3U Screenshot](screenshot.png)

## Why Use SpotM3U?

- **Works with Aurral:** Export any public community playlist as an `.m3u` file and import it via **Library → Playlists → Import playlist → M3U file**. Aurral matches tracks you already own and queues missing tracks automatically.
- **Works with Navidrome, Jellyfin, Plex & Subsonic players:** Drop exported `.m3u` files directly onto your server/NAS folder or download them in your browser for playlist builders, import scripts, and media server tools.
- **Zero credentials:** Powered by [SpotifyScraper](https://github.com/AliAkhtari78/SpotifyScraper), which reads Spotify's public web metadata anonymously.
- **Tiny footprint:** Runs as a standalone FastAPI Docker container using ~50–70 MB RAM at idle and 0% CPU.

## Features

- **Two dedicated modes:**
  - **Search Spotify:** Search public community playlists with a customizable result count (10, 20, or 30 results).
  - **Paste URLs:** Paste one or more `open.spotify.com/playlist/...` links for single or batch export (`.zip` download or batch save to server).
- **M3U Track Cap slider:** Cap exports from `5` to `250` tracks (or toggle **All tracks**). If a playlist has fewer songs than your cap, all available tracks are exported.
- **In-card Track Preview:** Inspect the exact artist/title tracklist before downloading or importing.
- **Dual export actions:** Download `.m3u` files directly in your browser **or** save them straight to a mounted folder on your NAS/server.
- **Built-in update checker:** One-click check against PyPI to see if a newer version of `SpotifyScraper` is available.

## Quick Start (Docker Compose)

1. Clone this repository (or download and extract the ZIP):

   ```sh
   git clone [https://github.com/atesz03/spotm3u.git](https://github.com/atesz03/spotm3u.git)
   cd spotm3u
