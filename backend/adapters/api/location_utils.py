import requests
import time

# Global cache to prevent repeated API calls
_location_cache = None
_last_fetch = 0

def get_current_location():
    """
    Returns cached location or offline placeholder.
    Outbound IP geolocation HTTP requests are disabled by MAX's local-only policy.
    """
    if _location_cache:
        return _location_cache

    return {
        "city": "Unknown",
        "country": "Unknown",
        "display": "Location Offline"
    }
