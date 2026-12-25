"""Accepted vulture findings (vulture reads this file; names used here count as used)."""

format  # Handler.log_message(format, *args): signature fixed by BaseHTTPRequestHandler, the override silences logs

# SPEC TypedDict keys: read from round.json by key (spec["blocks"], m.get("tag") …), never as attributes.
text, tag, auto, line  # Mark
img, src, file, label  # Visual
desc  # Option
question, recommend, why, options, pr, risk, visuals, details  # Block
blocks, minutes, urgent  # Round
link, minutes, urgent, thread, closed  # inbox.Entry, read by the page or by key

# BaseHTTPRequestHandler dispatches requests to these by name.
do_GET, do_POST, log_message
