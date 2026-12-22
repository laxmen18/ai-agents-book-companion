REWRITE = """Rewrite the user's latest message as a standalone search query.
Resolve pronouns and references from the conversation. Keep identifiers
and proper nouns exactly. If the message is already standalone, return it
unchanged.

Conversation:
{recent_turns}

Latest: {message}
Standalone query:"""
