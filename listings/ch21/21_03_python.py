# Before: three ways to be wrong, all discovered in the handler.
{"type": "object", "properties": {
    "order_id": {"type": "string"},
    "status":   {"type": "string"},
    "limit":    {"type": "integer"}}}

# After: none of these can be generated.
{"type": "object",
 "properties": {
    "order_id": {"type": "string", "pattern": "^ord_[a-z0-9]{12}$"},
    "status":   {"type": "string",
                 "enum": ["pending", "shipped", "delivered", "cancelled"]},
    "limit":    {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}},
 "required": ["order_id"],
 "additionalProperties": False}
