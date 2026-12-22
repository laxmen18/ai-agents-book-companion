ENTRY_POINTS = [
    EntryPoint("user message",        trust=Trust.SEMI,  volume="high"),
    EntryPoint("uploaded file",       trust=Trust.NONE,  volume="medium"),
    EntryPoint("retrieved document",  trust=Trust.LOW,   volume="high"),
    EntryPoint("web page content",    trust=Trust.NONE,  volume="high"),
    EntryPoint("tool result",         trust=Trust.LOW,   volume="high"),
    EntryPoint("tool error message",  trust=Trust.LOW,   volume="medium"),
    EntryPoint("another agent",       trust=Trust.LOW,   volume="medium"),
    EntryPoint("long-term memory",    trust=Trust.LOW,   volume="high"),
    EntryPoint("filenames and paths", trust=Trust.NONE,  volume="low"),
    EntryPoint("image content",       trust=Trust.NONE,  volume="medium"),
]
