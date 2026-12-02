# vo1dLee3

## Fonts

The webfonts in `public/fonts/` and the `@font-face` rules in `src/styles/fonts.css` are generated. The Astro build does not subset fonts.

```bash
python3 -m pip install 'fonttools==4.60.1' 'brotli==1.1.0'
python3 scripts/subset-fonts.py
```

Run that again and commit `public/fonts/` plus `src/styles/fonts.css` when:

- New characters land in `src/content/blog` (the vault syncs markdown there), in a template string, or in CSS `content`.
- `src/utils/date.ts` changes the zh-CN date shape. The script adds `年月日` because `Intl` emits them.
- Charter, JetBrains Mono, VT323, or `fonts/TsangerJinKai02-W04.ttf` is replaced.
- CSS starts using another weight, a variable axis, or an OpenType feature. Today the files are static weight 400; bold in `.prose` is synthesized.

`font-display` stays `swap`. The CSS family names stay Charter, JetBrains Mono, VT323, and TsangerJinKai02.
