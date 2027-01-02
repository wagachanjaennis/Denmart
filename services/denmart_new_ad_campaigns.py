"""Legacy entry point retained for compatibility; public campaigns are text-only."""

def seed_new_denmart_ad_campaigns():
    from services.denmart_text_ads import publish_text_ads
    return publish_text_ads()
