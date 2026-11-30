# Cool

A standalone, searchable viewer for Chrome and YouTube archives exported through Google Takeout. Open `index.html` to browse the included archive without a server, account sign-in, or package installation.

## Browse the archive

Open the [live viewer on GitHub Pages](https://solk3lly.github.io/google-chrome-library/), or download or clone this repository and open [index.html](index.html) locally. Use a recent browser with JavaScript enabled. The viewer requires the browser's `DecompressionStream` API to unpack the embedded archive.

Choose **Chrome** or **YouTube**, then select a collection:

| Source | Collections |
| --- | --- |
| Chrome | Browsing history and bookmarks with folder paths |
| YouTube | Watch later, subscriptions, search history, and watch history |

Search the selected collection, filter dated entries or bookmark folders, and sort by newest, oldest, or title where available. Results show 60 records per page. Use the pagination arrows or enter a page number to navigate.

Press `/` or `Ctrl+K` on Windows and Linux, or `Cmd+K` on macOS, to focus search. Press `Escape` while the search field is focused to clear it. Record links open in a new tab.

The archive, styles, scripts, icons, and fetched video metadata are embedded in the page and work offline. YouTube thumbnails load from `i.ytimg.com` when online. Missing images show a placeholder.

## Build a page from your exports

The builder requires Python 3.10 or later and uses only the standard library. Run commands from the repository root. Source exports are read from the paths you provide.

### Import Chrome records

Provide the bookmark HTML file and browser history JSON file together:

```bash
python3 build_viewer.py \
	"/path/to/Bookmarks.html" \
	"/path/to/History.json"
```

The command replaces `index.html` in the repository root. To write a separate page, add `--output "/path/to/archive.html"`.

The bookmark parser retains folder paths and added dates. The history parser reads the JSON file's `Browser History` list and converts microsecond timestamps to milliseconds.

### Import Chrome and YouTube records together

Pass all four YouTube exports to `--youtube` in this order:

```bash
python3 build_viewer.py \
	"/path/to/Bookmarks.html" \
	"/path/to/History.json" \
	--youtube \
	"/path/to/Watch later-videos.csv" \
	"/path/to/subscriptions.csv" \
	"/path/to/search-history.html" \
	"/path/to/watch-history.html"
```

To replace the YouTube collections in an existing page while preserving its Chrome records, omit the two Chrome paths. The existing page must be at the default output path or the path supplied to `--output`. Each import replaces the supplied collections rather than appending records.

Rebuilding from Chrome paths creates a new archive. Include `--youtube` in that command to retain YouTube collections in the new page. Run enrichment again if the new archive needs video metadata.

### Refresh the page after editing the template

Edit [src/viewer.html](src/viewer.html), then run:

```bash
python3 build_viewer.py --refresh
```

This updates the interface and icons while preserving the existing compressed archive payload, including fetched video metadata. For a different page, add `--output "/path/to/archive.html"`. Use `--refresh` on its own, without import paths or enrichment.

## Fetch YouTube video details

Enrichment is optional. It needs an API key for YouTube Data API v3 and an internet connection. Import YouTube records before running it.

In Bash, read the key without displaying it or placing its value in shell history:

```bash
read -r -s -p "YouTube API key: " YOUTUBE_API_KEY
printf '\n'
export YOUTUBE_API_KEY
python3 build_viewer.py --enrich-youtube
unset YOUTUBE_API_KEY
```

For a custom page, add `--output "/path/to/archive.html"`. You can also add `--enrich-youtube` to an import command.

The builder deduplicates video IDs across the YouTube video collections and requests details in batches of up to 50 IDs. It sends the key in an HTTPS request header and does not embed it in the generated page. No API key is needed to open the viewer.

Video rows show the fetched title, channel, publication date, and thumbnail. Saved and watched timestamps retain their original meaning. Unavailable videos keep their archive records and any known titles. Search includes original titles, fetched titles, channel names, publication dates, and video IDs.

Run enrichment again to refresh titles and availability. Opening the page and running `--refresh` reuse embedded metadata without making API requests. Failed enrichment leaves the existing output page unchanged.

## Repository contents

| Path | Purpose |
| --- | --- |
| `index.html` | Ready-to-open viewer with the embedded archive and video metadata |
| `src/viewer.html` | Editable HTML, CSS, and JavaScript template |
| `build_viewer.py` | Takeout parsers, archive compression, icon embedding, and command-line entry point |
| `youtube_metadata.py` | Video ID parsing and build-time metadata requests |
| `assets/heroicons/` | Original SVG icons, attribution, and their MIT license |
| `.gitignore` | Exclusions for tests, screenshots, agent files, caches, and temporary files |

## Data handling and format limits

`index.html` contains the archive itself, including browsing and YouTube activity. The included redacted archive is public through this repository and its GitHub Pages site. Compression is not encryption. Keep additional private exports outside public repositories and sites. YouTube thumbnail requests disclose the requested image URL to the image host.

Credential values in archived URLs and token-like strings have been redacted from the included page. Record counts and timestamps are preserved. The local original is stored in `.private-backups/`, which Git excludes. New imports are not automatically redacted. Review rebuilt pages before committing or sharing them.

The builder accepts Netscape-format bookmark HTML and the Takeout formats described above. Watch later CSV files need `Video ID` and `Playlist Video Creation Timestamp` columns. Subscription CSV files need `Channel Title`, `Channel Url`, and `Channel Id` columns.

YouTube activity parsing recognizes English action labels and timestamps with `UTC`, `GMT`, `WIB`, `WITA`, or `WIT` zones. Other timestamp formats appear as unknown dates. Search and watch exports can contain other activity types, which remain in their original collections.

Original Takeout exports are not required to open the included page or refresh its interface. Keep your own copies to rebuild the archive from source.

## Troubleshooting

- If the page reports an unsupported browser, open it in a recent browser that supports `DecompressionStream`.
- If the archive cannot be read, rebuild the page from the source exports. `--refresh` requires a valid existing archive.
- If YouTube details have not been fetched, import YouTube records and run enrichment with `YOUTUBE_API_KEY` set.
- If a thumbnail is missing, check the network connection. Deleted or inaccessible videos can remain unavailable after enrichment.
- If an import fails, check the CSV headers, the order of the four YouTube paths, and the supported activity timestamp formats.

## Attribution and license

The viewer embeds Heroicons v2.2.0 outline SVGs. Their MIT license and attribution are in [assets/heroicons/LICENSE](assets/heroicons/LICENSE) and [assets/heroicons/README.md](assets/heroicons/README.md).

No project-wide license is included. The Heroicons license applies to the bundled icons and does not license the application code or archive data.
