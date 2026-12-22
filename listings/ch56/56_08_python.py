@dataclass
class SessionScope:
    name: str
    domains: frozenset[str]            # the ONLY domains this profile carries
                                       # cookies and storage for
    credentials: frozenset[str]        # names the runtime may fetch, not values
    read_only: bool                    # blocks every effectful action
    max_lifetime_s: int

SHOPPING_RESEARCH = SessionScope(
    name="shopping_research",
    domains=frozenset(),               # no session at all: signed out
    credentials=frozenset(),
    read_only=True,                    # section 56.4's strongest defence
    max_lifetime_s=1800)

SHOPPING_PURCHASE = SessionScope(
    name="shopping_purchase",
    domains=frozenset({"shop.example"}),   # NOT the user's email, bank, or anything else
    credentials=frozenset({"shop_login"}),
    read_only=False,
    max_lifetime_s=600)
