# tiny-tiktok-downloader

Keep a local copy of the **videos and photo posts** you **liked** and **saved** (TikTok's
"Favorites") on TikTok. It runs once a day (or whenever you press a button), downloads only what is new,
and never downloads the same file into the same folder twice.

- **Set it and forget it:** a Docker container or a systemd timer syncs every night.
- **Or click a button:** a small desktop app (AppImage) with live progress.
- **Your files, your rules:** move, rename or delete downloads freely; the tool remembers
  what it already got.
- Built on [gallery-dl](https://github.com/mikf/gallery-dl). The list of saved videos is read with
  a headless Chromium, because TikTok no longer answers gallery-dl's request for it. With Docker,
  Chromium runs in its own container.

> **Heads-up:** TikTok has no free API for liked and saved videos, so this uses your logged-in
> browser session (a `cookies.txt` export). Automated access may conflict with TikTok's terms.
> Use your own account, at your own risk. TikTok changes its site often; if downloads break,
> update to the newest release (or, with a pip install, `pip install -U gallery-dl`).

## Quick start

1. **Export your cookies** (once, see [Getting your cookies](#getting-your-cookies)).
2. **Pick how you want to run it:**

| I want to… | Use |
|---|---|
| run it on a server or NAS, hands-off | [Docker](#docker) (likes and saved videos) |
| click a button on my Linux desktop | [AppImage](#desktop-app-appimage) (likes only) |
| use the command line / a systemd timer | [pip install](#command-line) (likes and saved videos) |

## Getting your cookies

1. Log in to [tiktok.com](https://www.tiktok.com) in your browser.
2. Install a "Get cookies.txt" extension and export the cookies for `tiktok.com` as a Netscape-format
   `cookies.txt`.
3. Keep that file private: `chmod 600 cookies.txt`.

Export while you are logged in, and **do not log out of that session afterwards**; logging out can end
the session the file belongs to. TikTok can also end a session before the cookie's expiry date. If a
run reports login errors, or suddenly finds no posts, export a fresh file and replace the old one;
the next run picks it up.

## Docker

```bash
git clone https://github.com/ScriptKnight-de/tiny-tiktok-downloader.git
cd tiny-tiktok-downloader

cp .env.example .env                     # set TIKTOK_USERNAME, PUID/PGID (`id -u`, `id -g`), TZ, TIKTOK_SYNC_TIME
mkdir -p config data downloads           # create these as your user, not as root
cp /path/to/cookies.txt config/cookies.txt && chmod 600 config/cookies.txt

docker compose pull && docker compose up -d     # use the published image
# docker compose up -d --build           # ...or build it yourself
docker compose logs -f
```

`docker-compose.yml` starts two containers:

| Service | What it does |
|---|---|
| `tiny-tiktok-downloader` | the app: schedules, downloads and keeps the archive |
| `browser` | headless Chromium ([chromedp/headless-shell](https://hub.docker.com/r/chromedp/headless-shell)), used only to read the list of saved videos |

The app controls the browser over the Chrome DevTools protocol on a network of their own. The browser
has none of your folders, but it does receive your TikTok cookies while it reads the list.
**Never publish port 9222**: anyone who can reach it controls the browser.

To update, run `docker compose pull && docker compose up -d`; a restart alone does not fetch new
images.

**Updating from 0.3.1 or older:** the app image no longer contains a browser. Take over the new
`docker-compose.yml` (the `browser` service, the `networks` section and, in the app service,
`depends_on`, `networks` and `TIKTOK_BROWSER_URL`), then recreate the stack. In Dockhand, Portainer
or similar, edit the stack and redeploy it; pulling a new image is not enough. Without the browser
container, likes still work and bookmarks fail with `cannot reach the browser`.

The container syncs once per day at `TIKTOK_SYNC_TIME` (local time, per `TZ`) and keeps running even if
a sync fails. Set `TIKTOK_RUN_ON_START=true` to also sync right after it starts. `docker stop` also
stops a running sync cleanly.

| Host folder | In the container | What it is |
|---|---|---|
| `./config` | `/config` (read-only) | folder holding your TikTok session `cookies.txt` |
| `./data` | `/data` | the archive database, **keep this** |
| `./downloads` | `/downloads` | your media in `likes/` and `bookmarks/` (your saved videos) |

Try it without downloading anything:

```bash
docker compose run --rm tiny-tiktok-downloader sync --dry-run
```

## Desktop app (AppImage)

Download `tiny-tiktok-downloader-<version>-x86_64.AppImage` from the
[Releases](https://github.com/ScriptKnight-de/tiny-tiktok-downloader/releases) page, then:

```bash
chmod +x tiny-tiktok-downloader-*.AppImage
./tiny-tiktok-downloader-*.AppImage            # opens the window
```

Enter your TikTok username, choose your cookies file and download folder, then press **Sync now** (or **Dry run** to preview).
You can watch the current file, counters and log. **Stop**, or closing the window, ends a running sync. Settings are saved to
`~/.config/tiny-tiktok-downloader/env`, and an optional daily sync runs while the window is open.
**Saved videos do not work in the AppImage:** it does not include the browser they need. A sync from
the window always tries both, so likes are downloaded and the run then ends with an error for
bookmarks. On the command line you can skip them with `sync --source likes`. For saved videos use
Docker or the pip install.
The AppImage bundles Python and Tk (Linux, x86_64) and also works as a CLI:
`./tiny-tiktok-downloader-*.AppImage sync --dry-run`.

## Command line

Needs Python 3.10 or newer.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install ".[browser]"
playwright install --with-deps chromium    # needed for saved videos; --with-deps asks for sudo
mkdir -p ~/.config/tiny-tiktok-downloader
cp .env.example ~/.config/tiny-tiktok-downloader/env     # then edit the paths (TIKTOK_COOKIES, ...)

tiny-tiktok-downloader sync --dry-run                    # list what would be downloaded
tiny-tiktok-downloader sync                              # likes, then bookmarks
tiny-tiktok-downloader sync --source bookmarks           # only one source
tiny-tiktok-downloader sync --full                       # rescan the whole timeline
tiny-tiktok-downloader install-timer --time 04:00        # daily systemd user timer
```

`Ctrl+C` stops a running sync cleanly.

Files end up in `<output dir>/likes/` and `<output dir>/bookmarks/`, named
`<author>_<video-id>_<n>.<ext>` (`n` is 0 for videos, 1, 2, ... for photo slideshows).

## How saved videos are read

TikTok answers gallery-dl's request for the list of saved videos with an empty reply. For this one
step the app therefore opens your profile's **Favorites** tab in a headless Chromium, scrolls to the
end and reads the replies TikTok's own page receives. gallery-dl then downloads the posts as usual.

- The whole list is read on every run, also when there is nothing new. In one test, about 250 posts
  took half a minute; downloading and checking the files comes on top.
- The browser gets your TikTok cookies in a temporary session that is discarded afterwards. It
  identifies itself as a regular Chrome instead of a headless one.
- Captchas are not solved. If TikTok shows one, or changes its page, this step fails.
- The count on your profile can be higher than what you get. TikTok's own page does not list every
  saved post either.
- With Docker the browser is the `browser` container; a pip install starts Chromium on your machine.
  In both setups Chromium runs **without its sandbox**.

In the log a working run shows `reading the saved list with a headless browser`, followed by
`saved list page ...`.

## Settings

Set these as environment variables, in `./.env`, or in `~/.config/tiny-tiktok-downloader/env`
(see [`.env.example`](.env.example) for a commented template).

| Variable | Default | Meaning |
|---|---|---|
| `TIKTOK_USERNAME` | none, required | your TikTok username, without `@` |
| `TIKTOK_COOKIES` | none, required | path to your `cookies.txt` |
| `TINY_TIKTOK_DOWNLOADER_OUTPUT_DIR` | `downloads` | where media is saved |
| `TINY_TIKTOK_DOWNLOADER_ARCHIVE` | `~/.local/share/tiny-tiktok-downloader/archive.sqlite3` | the "already downloaded" database |
| `TIKTOK_BROWSER_URL` | Docker: `http://browser:9222`, otherwise none | DevTools address of a Chromium running elsewhere; unset: start one locally. It receives your cookies |
| `TIKTOK_SYNC_TIME` | `04:00` | daily sync time for the Docker daemon (`HH:MM`) |
| `TIKTOK_RUN_ON_START` | `false` | also sync when the daemon starts |
| `TIKTOK_GOTIFY_URL`, `TIKTOK_GOTIFY_TOKEN` | none | send alerts to [Gotify](https://gotify.net) |
| `TIKTOK_NTFY_URL`, `TIKTOK_NTFY_TOKEN` | none | send alerts to [ntfy](https://ntfy.sh) (token optional) |
| `TIKTOK_WEBHOOK_URL` | none | POST alerts as JSON (`app`, `version`, `title`, `message`, `priority`) |
| `TIKTOK_COOKIE_WARN_DAYS` | `7` | warn this many days before the login cookie expires |

Two more settings are only used by `docker-compose.yml`:

| Variable | Default | Meaning |
|---|---|---|
| `TINY_TIKTOK_DOWNLOADER_IMAGE` | `ghcr.io/scriptknight-de/tiny-tiktok-downloader:latest` | app image, for example to pin a version |
| `TINY_TIKTOK_DOWNLOADER_BROWSER_IMAGE` | `chromedp/headless-shell:latest` | browser image, for example to go back to an older version if a new one breaks bookmarks |

### Alerts

Use `https://` alert URLs. Plain `http://` works, for example on a home network, but alerts and tokens
then travel unencrypted and the app warns about it.

Set any of the notification variables above to get a message when a sync fails, when the
login cookie is rejected or about to expire (so you can export a fresh `cookies.txt`),
and when a failing setup recovers. A login warning needs gallery-dl to report an error, or the cookie's
expiry date to come close: see [Troubleshooting](#troubleshooting) for an expired session that goes
unnoticed. Without these variables nothing is sent. Check your setup with
`tiny-tiktok-downloader notify-test` (in Docker: `docker compose run --rm tiny-tiktok-downloader notify-test`).
Dry runs never send alerts.

The desktop app has a single **Alert webhook** field (with a **Test** button) in its settings;
it takes any URL that accepts a JSON POST, and is saved as `TIKTOK_WEBHOOK_URL`. For Gotify use
`https://your-gotify/message?token=APP_TOKEN`.

## How "already downloaded" works

Likes are synced first, then bookmarks. Only one sync per archive can run at a time; dry runs are
always allowed.

Every file is recorded (source, video id + media index) in an SQLite archive that lives **outside** the
download folder. Because the memory is independent of your files, you can move, rename or delete
downloads and they will not come back. Just don't delete the archive.

Likes and bookmarks are tracked separately, so a video you both liked and saved is downloaded
into both folders. (Up to version 0.2.0 it only landed in `likes/`. The first sync after an
update rescans all bookmarks to fetch the missing ones. A bookmark that was already downloaded
and then moved or deleted is downloaded once more.)

- **First run** per source (likes / bookmarks): full backfill of the whole timeline.
- **Later runs:** scan newest first and stop after 30 consecutive already-known files.

## Troubleshooting

| Problem | Fix |
|---|---|
| `failed to retrieve ... page` (bookmarks: `user/collect/item_list`) | TikTok did not return the whole list, so the sync counts as failed and the next run rescans it. For saved videos the rest of the line says why. If it gives no reason, the browser support is not installed (AppImage, or pip without `[browser]`, see [Command line](#command-line)) |
| `no Favorites tab on the profile page` | the tab only shows on your own profile: check `TIKTOK_USERNAME`, export fresh cookies; TikTok may also be showing a captcha |
| `could not extract any liked posts` but the sync says it succeeded, although you have likes | **known limitation:** an expired session can look like an empty list, with exit code 0 and no alert. Export a fresh `cookies.txt` |
| `cannot reach the browser set in TIKTOK_BROWSER_URL` | the `browser` service is missing or not running; compare your compose file with `docker-compose.yml` and check `docker compose logs browser` |
| fewer saved videos than the profile shows | TikTok's own web page does not list every saved post either (probably ones that are no longer available) |
| `another sync is already running` | only one sync per archive can run at a time, for example the Docker daemon and a manual `docker compose run`; wait for it to finish |
| login or `You may need cookies` errors | your cookies expired; export a new `cookies.txt` |
| `unable to extract secondary user ID` | check `TIKTOK_USERNAME`; if it is right, update gallery-dl |
| `TIKTOK_USERNAME is not set`, `TIKTOK_COOKIES is not set` | set them in `.env` or `~/.config/tiny-tiktok-downloader/env` |
| Files owned by root (Docker) | create `config`, `data`, `downloads` as your user and set `PUID`/`PGID` |
| It stops early and misses old posts | run once with `sync --full` |

## Questions and bug reports

Please [open an issue](https://github.com/ScriptKnight-de/tiny-tiktok-downloader/issues). Include the command you ran, the output and your
version (`tiny-tiktok-downloader --version`). Never post your `cookies.txt`.

## Development

```bash
pip install -e ".[dev]" && pytest
./packaging/update-lock.sh         # newest dependency versions into the *.lock files (needs uv)
./packaging/build-appimage.sh      # builds dist/tiny-tiktok-downloader-<version>-x86_64.AppImage
```

The Docker image and AppImage contain exactly the versions in `requirements-browser.lock` and
`requirements.lock`; a newer gallery-dl or Playwright reaches users only after the lock files are
updated and a release is made. The weekly image rebuild still picks up base image and Debian updates.
The browser image is not pinned: `docker-compose.yml` uses `chromedp/headless-shell:latest`, so
`docker compose pull && docker compose up -d` brings browser updates. CI actions and build tool images
are pinned and have to be updated by hand.

CI (`.forgejo/workflows/build.yml`):

- On every push to `main` and on `v*` tags it runs the tests, starts the app image together with the
  browser container (on `amd64`, without contacting TikTok) and only then publishes the multi-arch
  image (`linux/amd64`, `linux/arm64`) to `ghcr.io/scriptknight-de/tiny-tiktok-downloader` and the
  Forgejo registry. A push to `main` therefore updates `latest`.
- A build cache that cannot be stored does not fail the job.
- Tags also create a release with the AppImage and its checksum on Forgejo and GitHub.
- Every week it rebuilds the newest release and scans it and the browser image with Trivy. The job
  fails on critical vulnerabilities that have a fix. The scan does not cover Chromium itself.

## License

[MIT](LICENSE)

---

<p align="center">
  <sub>Free and open source. If it saves you time, you can say thanks on Ko-fi.</sub><br>
  <a href="https://ko-fi.com/scriptknight"><img src="docs/kofi_logo.png" alt="Support me on Ko-fi" height="36"></a>
</p>
