# AnkiSeal Configuration

- `default_deck_filter`: Optional deck name prefix to count progress from (e.g. `"AnKing"` counts `"AnKing"` and any `"AnKing::*"` subdecks). Leave `""` to count all decks.
- `show_on_deck_browser`: Show the quiet framed artwork below your deck list.
- `show_gallery_on_deck_browser`: Show the full customizable Gallery Wall directly below the active artwork on the Deck Browser.
- `show_stats_tooltip`: Show the subtle museum plaque caption (progress, accuracy, gold-repaired lapses) beneath the artwork.
- `min_review_ms`: Minimum answer time (in milliseconds) required for a review to count toward a challenge (`0` counts every review).
- `max_image_dim`: Maximum width/height when sealing a new challenge image.
- `jpeg_quality`: JPEG quality (1-100) when sealing non-transparent images.
- `canvas_max_width`: Maximum display width (px) of the artwork on the Deck Browser.
- `share_worker_url`: Cloudflare Worker URL used by **Seal & Copy Link** (defaults to the built-in AnkiSeal share Worker so link sharing works out of the box; leave blank or change it to use your own).
- `share_upload_key`: Optional shared secret matching `UPLOAD_KEY` on your Cloudflare Worker.
