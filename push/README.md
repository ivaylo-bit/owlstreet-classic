# The alert server

Sends the alerts before high-impact events, also when Owlstreet is closed. It is a Cloudflare Worker with one Durable Object (a small
database), on the free plan.

- `worker.js`: keeps the browsers that turned alerts on, reads `https://owlstreet.net/data.js` every 10 minutes, and sends the messages 5, 15 or 30 minutes before.
- `webpush.js`: encrypts and signs the messages (Web Push, no library).
- `wrangler.toml`: the settings. There are no secrets: the signing keys are made on the server the first time it runs and stay there.

What it keeps for each browser: its push address and keys, the minutes and the currencies. It is removed when alerts are turned off, or
when the browser's push service says the address is gone. The About page says this too, so change both together.

Publish a change, in this folder: `npx wrangler@4 deploy` (the first time, `npx wrangler@4 login`). Its address goes in `PUSH` in
`docs/index.html`. Opening that address shows whether it works (`ok`) and the next alert. If the server is lost, browsers sign up
again by themselves within a week, the next time they open the site.

The free plan allows 50 outside requests in one run, so messages go out 40 at a time, one run right after the other.
