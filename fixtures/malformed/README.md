# Responses that are not completions

Each file is one body an endpoint has been known to return in place of a
well-formed completion. `tests/test_ch44.py` reads every file here and
requires `model.parse_model_output` to turn it into a `ParseFailed` (or,
for the few that are usable after all, a `Completion`) without raising.

These were written by hand, from the shapes section 44.4 lists. In a
deployed system this directory is fed by production: every response the
parser rejects is saved, de-duplicated by shape, and promoted here.
