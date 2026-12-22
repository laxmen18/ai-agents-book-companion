class Tier(IntEnum):
    PRIMARY      = 0   # the organization itself, official filings, the spec
    ESTABLISHED  = 1   # known publications with editorial process
    COMMUNITY    = 2   # forums, Q&A sites, blogs with an identifiable author
    UNKNOWN      = 3   # everything else
    AGGREGATOR   = 4   # content farms, scrapers, listicles

def tier_of(url: str, deps) -> Tier:
    host = registrable_domain(url)
    if host in deps.tiers.primary_for(deps.current_topic): return Tier.PRIMARY
    if host in deps.tiers.established:                     return Tier.ESTABLISHED
    if deps.tiers.is_known_aggregator(host):               return Tier.AGGREGATOR
    if deps.tiers.has_identifiable_author(url):            return Tier.COMMUNITY
    return Tier.UNKNOWN
