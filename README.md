# vo1dLee3

## Fonts

The webfonts in `public/fonts/` and the `@font-face` rules in `src/styles/fonts.css` are generated. The Astro build does not subset fonts.

Re-subsetting is automatic when content in `src/content/blog` changes. The workflow commits `public/fonts/` and `src/styles/fonts.css` only if the glyph set changed, then starts the Pages deploy, so a new character is not published missing. A content push with no new characters does not create a font commit.

Run the script by hand for the other cases. Pushing those files re-subsets before deploy as well:

```bash
python3 -m pip install 'fonttools==4.60.1' 'brotli==1.1.0'
python3 scripts/subset-fonts.py
```

- `src/utils/date.ts` changes the zh-CN date shape. The script adds `年月日` because `Intl` emits them.
- A page template or CSS `content` string gains a character.
- Charter, JetBrains Mono, VT323, or `fonts/TsangerJinKai02-W04.ttf` is replaced.
- CSS starts using another weight, a variable axis, or an OpenType feature. Today the files are static weight 400; bold in `.prose` is synthesized.

`font-display` stays `swap`. The CSS family names stay Charter, JetBrains Mono, VT323, and TsangerJinKai02.
