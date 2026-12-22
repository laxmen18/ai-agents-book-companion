EXTRACT_PROMPT = """From this conversation, extract only durable facts about
the user or their world that would change how you help them in a FUTURE,
UNRELATED conversation.

Extract:
  - stated preferences ("I always want X")
  - stable facts about them, their role, their systems
  - explicit prohibitions ("never do X")

Do NOT extract:
  - anything specific to this task
  - anything you inferred rather than were told; if unsure, do not
  - anything that will plausibly be false in a month, unless you can
    give it an expiry date
  - restatements of things you told them

For each, output: subject, kind (fact|preference|state), text (one short
self-contained sentence, NO pronouns), source (user_stated if they said it
directly, extracted otherwise), and the message ids it came from.

Extracting nothing is the correct answer for most conversations."""
