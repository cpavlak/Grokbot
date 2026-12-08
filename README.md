# Grokbot

Data and assets for the Grokbot page on oddstocktrader.com.

- `ytd.json`: account values the Grokbot page reads. Updated automatically every trading day after the 2:00 PM (Phoenix) close. It holds only dates and dollar values: no account numbers, positions or keys.
- `previews/`: how the page looks.
- `theme/`: the Ghost theme version that includes the Grokbot page.

Website setting: Ghost Admin → Settings → Design → Customize → Site wide → Ytd data url =
`https://raw.githubusercontent.com/cpavlak/Grokbot/main/ytd.json`

Not financial advice.
