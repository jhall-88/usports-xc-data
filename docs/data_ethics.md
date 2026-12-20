# How the results were collected

## The rule

- Fetch from a local cache first, about one request per second per site, with an honest User-Agent naming the
  project.
- On a block (401, 403, 406, 429 or 465, a captcha, a login wall or a JavaScript-only page), log it and move on.
  Never retry it, change headers or use a site's internal API to get around it.
- Blocked pages were then saved by hand in a browser and registered with `obtained = manual_save`. Every host's
  policy is in `sources/hosts.csv`.
- No fetcher or crawler is in this repo. The parsers read local files only.

## The one exception, and its effect

Early in collection, one request to SportStats was retried with a browser-style header after a 403, and a
RunSignup request was sent with one after an error. Both were caught and the rule above was written into the
code. The files obtained that way were deleted, and those races now come from official PDFs or hand-saved pages.
**No row in the dataset depends on a request made after a refusal.**

## Names

These are public race results, and the same names are on public university rosters. Anyone who would like their
name removed or changed can ask (see the README).
