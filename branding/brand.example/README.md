# Brand: the single source of the product's name and look

Everything that shows the product name or logo reads ONE `brand.json`: the console (page title, sidebar,
sign-in page), the API (`/api/brand`) and the build output name.

- `branding/brand.example/` (this folder, committed): the neutral public brand.
- `branding/brand.local/` (git-ignored): your organisation's brand. When it has a `brand.json`, it wins.

To brand a deployment: copy this folder to `branding/brand.local/` and edit it. No code changes, no rebuild:
the console and API read it when they start.

| Field | Meaning |
|---|---|
| `name`, `name_ar` | Product name (English, Arabic) |
| `short_name`, `slug` | Short label; file-name-safe name used for build output |
| `tagline`, `tagline_ar` | One line under the name on the sign-in page |
| `logo` | Logo file in this folder (SVG or PNG) |
| `logo_light` | Logo for the light theme (empty = the logo) |
| `lockup`, `lockup_light` | Full logo with both names, for the sign-in page (dark / light theme; empty = logo and names as text) |
| `favicon` | Browser-tab icon file in this folder (empty = the logo) |
| `theme` | Optional CSS file overriding the colour variables (empty = built-in look), for example `:root, [data-theme="dark"] { --accent: #20d6c5; }` |
| `theme_color` | Browser UI colour on mobile |
