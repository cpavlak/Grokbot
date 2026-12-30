# Grokbot

Data and assets for the Grokbot page on oddstocktrader.com.

- `ytd.json`: account values the Grokbot page reads. Updated automatically every trading day after the 2:00 PM (Phoenix) close. It holds only dates and dollar values: no account numbers, positions or keys.
  Each account also has `flows` ([date, amount]: + money in, - money out, so the 2027 page can leave them out of the return) and an optional `notes` object ({"date": "reason"}) with Cody's own words for a withdrawal or extra deposit.
- `nft.json`: listing status and last sale for each NFT on the NFT page (oddstocktrader.com/nft/). Checked on OpenSea every night at midnight Arizona time. `listed` is null when a piece isn't for sale. The "$200 Bet loss to Nate" NFT is left out on purpose.
- `previews/`: how the page looks.
- `theme/`: the Ghost theme version that includes the Grokbot page.

Website setting: Ghost Admin → Settings → Design → Customize → Site wide → Ytd data url =
`https://raw.githubusercontent.com/cpavlak/Grokbot/main/ytd.json`

Not financial advice.

- `watchlists.json`: the sector watch lists on oddstocktrader.com/watchlists/ (names, dates, notes, tickers) plus closing prices, % change and a 1-month sparkline for the newest lists. Prices are refreshed every trading day after the close. Public data only.
