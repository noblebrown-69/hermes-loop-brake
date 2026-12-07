# Artwork

| File | Size | Ratio | Used by |
|---|---|---|---|
| `card.png` | 1200 × 600 px | 2:1 | README header, catalog `image:` |
| `banner.png` | 1920 × 600 px | 16:5 | Dashboard hero (`GET /api/plugins/loop-brake/banner`) |
| `screenshot-dashboard.png` | 1280 × 1450 px | — | README Dashboard section, catalog `screenshots:` |

The dashboard screenshot is rendered headless from the real `dashboard/dist/index.js`
and `style.css` with synthetic sample data (generic profile names). The hero is
`banner.png`; `card.png` is the 2:1 catalog card.

Catalog URLs pin these files to the release commit, e.g.
`https://raw.githubusercontent.com/noblebrown-69/hermes-loop-brake/<sha>/assets/card.png`.
