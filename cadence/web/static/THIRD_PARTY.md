# Third-party assets served by LP-Workflow

Everything is vendored here and served from our own origin. Nothing is loaded from a CDN, so the
Content-Security-Policy stays `'self'` only and no visitor data leaves the network.

| Asset | Version | Licence | Source | File |
|---|---|---|---|---|
| IBM Plex Sans (variable, Latin) | 5.3.1 (`@fontsource-variable/ibm-plex-sans`) | SIL Open Font License 1.1 | https://github.com/IBM/plex | `fonts/ibm-plex-sans-latin-wght-normal.woff2`, `licenses/ibm-plex-sans-OFL.txt` |
| Atkinson Hyperlegible Next (variable, Latin) | 5.3.0 (`@fontsource-variable/atkinson-hyperlegible-next`) | SIL Open Font License 1.1 | https://github.com/googlefonts/atkinson-hyperlegible-next | `fonts/atkinson-hyperlegible-next-latin-wght.woff2`, `licenses/atkinson-hyperlegible-next-OFL.txt` |
| Lucide icons (29 of them, as one sprite) | 1.72.0 (`lucide-static`) | ISC | https://lucide.dev | `icons.svg`, `licenses/lucide-ISC.txt` |

To update: `npm pack <package>@<version>` (choose a release at least two weeks old, like every
dependency), copy the Latin variable `.woff2` and the chosen icons' SVG bodies into `<symbol id="i-NAME">`
elements, update this table, and run `make check` and `make ui-audit`.

axe-core (accessibility checks, development only, not served) is fetched on demand by `scripts/ui_audit.py`.
